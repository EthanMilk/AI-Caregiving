import queue
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.providers.tts.dto.dto import ContentType, SentenceType
from core.utils.audio_input import AudioInputUtterance
from core.handle import sendAudioHandle
from core.providers.asr import base


class Recognizer(ASRProviderBase):
    interface_type = InterfaceType.LOCAL

    async def speech_to_text(self, *args, **kwargs):
        return '', None


def setup(monkeypatch):
    recognizer = Recognizer()
    recognizer.speech_to_text_wrapper = AsyncMock(return_value=({'content': '', '_asrStatus': 'BUSY'}, None))
    conn = SimpleNamespace(audio_input_generation=4, recognition_generation=0, voiceprint_provider=None,
        monitor_protected=False, session_id='synthetic', sentence_id='previous', client_is_speaking=False,
        client_abort=False, stop_event=threading.Event(), logger=MagicMock(), diagnostics=MagicMock(),
        tts=SimpleNamespace(tts_text_queue=queue.Queue()), interruption_mode='vad')
    utterance = AudioInputUtterance([b'\0' * 6400], generation=4)
    display, status, chat, report = AsyncMock(), AsyncMock(), AsyncMock(), MagicMock()
    monkeypatch.setattr(sendAudioHandle, 'send_display_message', display)
    monkeypatch.setattr(sendAudioHandle, 'send_tts_message', status)
    monkeypatch.setattr(base, 'startToChat', chat)
    monkeypatch.setattr(base, 'enqueue_asr_report', report)
    return recognizer, conn, utterance, display, status, chat, report


@pytest.mark.asyncio
async def test_busy_is_audible_fallback_without_model_call_or_fabricated_transcript(monkeypatch):
    recognizer, conn, utterance, display, status, chat, report = setup(monkeypatch)
    await recognizer.handle_voice_stop(conn, utterance)
    messages = list(conn.tts.tts_text_queue.queue)
    assert [m.sentence_type for m in messages] == [SentenceType.FIRST, SentenceType.MIDDLE, SentenceType.LAST]
    assert messages[1].content_type == ContentType.TEXT
    assert '再说一遍' in messages[1].content_detail
    assert all(m.sentence_id == conn.sentence_id for m in messages)
    assert conn.client_is_speaking
    status.assert_awaited_once()
    conn.diagnostics.asr_fault.assert_called_once_with('ASR_FAILED')
    conn.diagnostics.mark.assert_any_call('fallback_reply', conn.sentence_id)
    chat.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.asyncio
async def test_busy_during_existing_reply_never_interrupts_or_replaces_it(monkeypatch):
    recognizer, conn, utterance, display, status, chat, report = setup(monkeypatch)
    conn.client_is_speaking = True
    await recognizer.handle_voice_stop(conn, utterance)
    assert conn.sentence_id == 'previous'
    assert conn.tts.tts_text_queue.empty()
    status.assert_not_awaited()
    chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_capture_while_busy_notice_is_sent_cannot_receive_old_audio(monkeypatch):
    recognizer, conn, utterance, display, status, chat, report = setup(monkeypatch)
    async def supersede(*_):
        conn.audio_input_generation += 1
    display.side_effect = supersede
    await recognizer.handle_voice_stop(conn, utterance)
    assert conn.sentence_id == 'previous'
    assert conn.tts.tts_text_queue.empty()
    status.assert_not_awaited()


@pytest.mark.asyncio
async def test_busy_audio_notices_are_rate_limited(monkeypatch):
    recognizer, conn, utterance, display, status, chat, report = setup(monkeypatch)
    await recognizer.handle_voice_stop(conn, utterance)
    conn.client_is_speaking = False
    previous = conn.sentence_id
    await recognizer.handle_voice_stop(conn, utterance)
    assert conn.sentence_id == previous
    assert conn.tts.tts_text_queue.qsize() == 3
    assert status.await_count == 1


@pytest.mark.asyncio
async def test_new_capture_after_tts_start_cleans_up_unqueued_notice(monkeypatch):
    recognizer, conn, utterance, display, status, chat, report = setup(monkeypatch)

    async def supersede(_conn, state, **_):
        if state == 'start':
            conn.audio_input_generation += 1

    status.side_effect = supersede
    await recognizer.handle_voice_stop(conn, utterance)
    assert conn.tts.tts_text_queue.empty()
    assert not conn.client_is_speaking
    assert [call.args[1] for call in status.await_args_list] == ['start', 'stop']
    chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_new_reply_after_tts_start_keeps_its_speaking_state(monkeypatch):
    recognizer, conn, utterance, display, status, chat, report = setup(monkeypatch)

    async def supersede(_conn, state, **_):
        conn.sentence_id = 'new-reply'
        conn.client_is_speaking = True

    status.side_effect = supersede
    await recognizer.handle_voice_stop(conn, utterance)
    assert conn.sentence_id == 'new-reply'
    assert conn.client_is_speaking
    assert conn.tts.tts_text_queue.empty()
    status.assert_awaited_once()
