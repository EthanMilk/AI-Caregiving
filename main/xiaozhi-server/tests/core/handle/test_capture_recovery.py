import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.handle.receiveAudioHandle import handleAudioMessage, suspend_unrecoverable_capture
from core.utils.audio_input import (AudioInputFrame, AudioInputQueue, begin_capture,
                                   consume_resync, resync_capture, RESYNC_WAIT_SAMPLES)


def connection():
    mode={'kind':'lesson','runId':'saved-course','stepIndex':1}
    conn=SimpleNamespace(audio_input_generation=1,asr_audio=[],asr_audio_queue=AudioInputQueue(),
        client_listen_mode='realtime',client_is_speaking=False,education_mode=mode,
        sentence_id='old-reply',stop_event=threading.Event(),close=AsyncMock(),
        vad=SimpleNamespace(is_vad=MagicMock(return_value=True)),
        asr=SimpleNamespace(receive_audio=AsyncMock()))
    conn.reset_audio_states=MagicMock(side_effect=conn.asr_audio.clear)
    return conn


def test_continuous_voice_times_out_without_releasing_a_truncated_command():
    conn=connection();resync_capture(conn)
    for _ in range(199):
        assert consume_resync(conn,b'\0'*1600,True)
    assert not conn.audio_input_resync_timed_out
    assert consume_resync(conn,b'\0'*1600,True)
    assert conn.audio_input_resync_timed_out and conn.audio_input_resyncing
    assert conn.audio_input_resync_samples==RESYNC_WAIT_SAMPLES
    for _ in range(100):consume_resync(conn,b'\0'*1600,True)
    assert conn.audio_input_resync_samples==RESYNC_WAIT_SAMPLES and not conn.asr_audio


def test_a_quiet_boundary_at_the_deadline_recovers_without_suspending_capture():
    conn=connection();resync_capture(conn)
    consume_resync(conn,b'\0'*288000,True)  # Nine seconds of continuous speech.
    assert consume_resync(conn,b'\0'*32000,False)
    assert not conn.audio_input_resyncing and not conn.audio_input_resync_timed_out
    assert conn.audio_input_retry_notice and conn.audio_input_resync_samples==0


@pytest.mark.asyncio
async def test_stuck_capture_shows_a_hint_and_closes_once_without_asr_or_grading():
    conn=connection();mode=conn.education_mode
    resync_capture(conn);conn.audio_input_resync_samples=RESYNC_WAIT_SAMPLES
    with patch('core.handle.recognitionHint.show_learning_hint',new_callable=AsyncMock) as hint:
        frame=AudioInputFrame(b'\0'*1920,conn.audio_input_generation)
        await handleAudioMessage(conn,frame)
        await handleAudioMessage(conn,frame)
    hint.assert_awaited_once();conn.close.assert_awaited_once()
    conn.asr.receive_audio.assert_not_awaited()
    assert conn.diagnostic_close_reason=='CAPTURE_RECOVERY_TIMEOUT'
    assert conn.education_mode is mode and mode['stepIndex']==1


@pytest.mark.asyncio
async def test_a_long_reply_is_never_stopped_by_background_voice_recovery():
    conn=connection();resync_capture(conn)
    conn.audio_input_resync_timed_out=True;conn.client_is_speaking=True
    with patch('core.handle.recognitionHint.show_learning_hint',new_callable=AsyncMock) as hint:
        await suspend_unrecoverable_capture(conn)
        hint.assert_not_awaited();conn.close.assert_not_awaited()
        conn.client_is_speaking=False
        await suspend_unrecoverable_capture(conn)
    conn.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('replacement',['capture','reply','speaking','queued','closed'])
async def test_notification_cannot_close_a_new_capture_or_reply(replacement):
    conn=connection();resync_capture(conn);conn.audio_input_resync_timed_out=True
    async def notify(*args):
        if replacement=='capture':begin_capture(conn)
        elif replacement=='reply':conn.sentence_id='new-reply'
        elif replacement=='speaking':conn.client_is_speaking=True
        elif replacement=='queued':conn.playback_echo_current_sentence=conn.sentence_id
        else:conn.stop_event.set()
    with patch('core.handle.recognitionHint.show_learning_hint',side_effect=notify):
        await suspend_unrecoverable_capture(conn)
    conn.close.assert_not_awaited()
    if replacement=='reply':
        assert not conn.audio_input_resync_timed_out
        await handleAudioMessage(conn,AudioInputFrame(b'\0'*1920,conn.audio_input_generation))
        conn.close.assert_not_awaited()


@pytest.mark.asyncio
async def test_a_reply_created_during_recovery_wait_receives_a_fresh_deadline():
    conn=connection();resync_capture(conn);conn.audio_input_resync_timed_out=True
    conn.sentence_id='new-reply'
    with patch('core.handle.recognitionHint.show_learning_hint',new_callable=AsyncMock) as hint:
        await suspend_unrecoverable_capture(conn)
        hint.assert_not_awaited();conn.close.assert_not_awaited()
    assert conn.audio_input_resync_samples==0 and not conn.audio_input_resync_timed_out
    assert conn.audio_input_resyncing


@pytest.mark.asyncio
async def test_sent_audio_is_protected_until_the_device_actually_acknowledges_listening():
    conn=connection();resync_capture(conn);conn.audio_input_resync_timed_out=True
    conn.playback_echo_current_sentence=conn.sentence_id
    conn.device_listening_after_sentence='earlier-reply'
    with patch('core.handle.recognitionHint.show_learning_hint',new_callable=AsyncMock) as hint:
        await suspend_unrecoverable_capture(conn)
        conn.close.assert_not_awaited();hint.assert_not_awaited()
        conn.device_listening_after_sentence=conn.sentence_id
        await suspend_unrecoverable_capture(conn)
    conn.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_screen_failure_still_releases_the_unrecoverable_audio_session():
    conn=connection();resync_capture(conn);conn.audio_input_resync_timed_out=True
    with patch('core.handle.recognitionHint.show_learning_hint',side_effect=TimeoutError):
        await suspend_unrecoverable_capture(conn)
    conn.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_cancelled_hint_does_not_leave_recovery_permanently_marked_as_closing():
    conn=connection();resync_capture(conn);conn.audio_input_resync_timed_out=True
    with patch('core.handle.recognitionHint.show_learning_hint',side_effect=asyncio.CancelledError):
        with pytest.raises(asyncio.CancelledError):await suspend_unrecoverable_capture(conn)
    assert not conn.audio_input_recovery_closing
    conn.close.assert_not_awaited()


def test_new_listen_boundary_clears_all_old_recovery_authority():
    conn=connection();resync_capture(conn);consume_resync(conn,b'\0'*320000,True)
    conn.audio_input_recovery_closing=True
    begin_capture(conn)
    assert not conn.audio_input_resyncing and not conn.audio_input_resync_timed_out
    assert not conn.audio_input_recovery_closing and conn.audio_input_resync_samples==0


@pytest.mark.asyncio
@pytest.mark.parametrize('ready',[False,True])
async def test_operator_trace_only_confirms_the_matching_presented_lcd_card(ready):
    conn=connection();resync_capture(conn);conn.audio_input_resync_timed_out=True
    conn.education_rpc_status='CONFIRMED'
    conn.education_display_receipt={'cardId':'recovery-card','lcdReady':ready}
    with patch('core.handle.recognitionHint.show_learning_hint',new_callable=AsyncMock,
               return_value={'id':'recovery-card','title':'请再说一次'}), \
         patch('core.utils.learning_trace.learning_trace.record',new_callable=AsyncMock) as record:
        await suspend_unrecoverable_capture(conn)
    assert record.await_args.args[4]=='CAPTURE_RECOVERY_NOTICE'
    assert record.await_args.kwargs['displayed'] is ready
    conn.close.assert_awaited_once()
