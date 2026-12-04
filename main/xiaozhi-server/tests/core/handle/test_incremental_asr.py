import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.providers.asr.fun_local import ASRProvider
from tests.core.handle.test_barge_in_priority import setup as setup_barge_in
from core.utils.stop_recognizer import IncrementalStopSession
from core.utils.incremental_asr import (
    feed_incremental_control, prepare_audio_while_speaking,
    prepared_endpoint, reuse_prepared_audio, CONTROL_QUIET_SAMPLES)
from core.utils.speech_input import capture_playback, remember_playback


def decoded(text, confidence=1):
    return {'text': text, 'result': [{'word': w, 'conf': confidence} for w in text.split()]}


def connection():
    c = SimpleNamespace(client_is_speaking=True, client_abort=False,
        interruption_mode='asr', client_listen_mode='realtime', client_have_voice=True,
        client_voice_stop=False, last_is_voice=False, vad_silence_samples=0,
        asr_audio=[b'\x01\0' * 12000], audio_input_generation=1,
        asr_utterance_generation=2, sentence_id='original', session_id='private-session',
        stop_event=threading.Event(), logger=MagicMock())
    remember_playback(c, '旧故事正在播放。')
    c.asr_playback_snapshot = capture_playback(c)
    return c


@pytest.mark.parametrize('prefix,tail,expected', [
    ('', '停止 播报', True), ('不要', '停止 播报', False),
    ('他说', '停止 播报', False), ('', '听 一下', False),
    ('', '停止 播报 是 什么 意思', False), ('', '待机', False)])
def test_native_stream_feeds_each_byte_once_and_preserves_segment_prefix(prefix, tail, expected):
    pieces = []
    decoder = SimpleNamespace(SetWords=MagicMock(),
        AcceptWaveform=MagicMock(side_effect=lambda pcm: pieces.append(pcm) or bool(prefix)),
        Result=lambda: json.dumps(decoded(prefix)),
        FinalResult=lambda: json.dumps(decoded(tail)))
    create = MagicMock(return_value=decoder)
    session = IncrementalStopSession(object(), create, '[]')
    assert session.feed(b'\1\0' * 3000) is None
    decoder.FinalResult = MagicMock(wraps=decoder.FinalResult)
    assert session.feed(b'\2\0' * 3000) is None
    decoder.FinalResult.assert_not_called()  # Partial hypotheses never act.
    result = session.feed(b'\0' * 4096, True)
    assert bool(result) == expected
    assert pieces == [b'\1\0' * 3000, b'\2\0' * 3000, b'\0' * 4096]
    create.assert_called_once()
    assert session.closed and session.decoder is None


@pytest.mark.asyncio
async def test_incremental_stop_finalizes_before_old_352ms_probe_without_dropping_pcm():
    c = connection(); chunks = []
    async def feed(reader, chunk, final):
        chunks.append((chunk, final))
        return {'content': '停止播报', 'event': 'Speech'} if final else None
    c.asr = SimpleNamespace(new_incremental_control=lambda: object(), feed_incremental_control=feed)
    with patch('core.utils.incremental_asr.pause_captured_playback', new_callable=AsyncMock, return_value=True) as pause:
        feed_incremental_control(c, True)
        await c.incremental_control.task
        c.asr_audio.append(b'\0' * (CONTROL_QUIET_SAMPLES * 2))
        c.vad_silence_samples = CONTROL_QUIET_SAMPLES
        assert c.vad_silence_samples < 5632
        feed_incremental_control(c, False)
        await c.incremental_control.task
        pause.assert_awaited_once_with(c, c.asr_playback_snapshot)
    assert b''.join(chunk for chunk, _ in chunks) == b''.join(c.asr_audio)
    assert [final for _, final in chunks] == [False, True]
    assert not c.client_voice_stop  # Only playback suspension, not turn publication.


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['new_voice', 'capture', 'utterance', 'closed'])
async def test_late_native_control_cannot_pause_a_newer_boundary(change):
    c = connection(); entered, release = asyncio.Event(), asyncio.Event()
    async def feed(*_):
        entered.set(); await release.wait()
        return {'content': '停止播报', 'event': 'Speech'}
    c.asr = SimpleNamespace(new_incremental_control=lambda: object(), feed_incremental_control=feed)
    c.vad_silence_samples = CONTROL_QUIET_SAMPLES
    with patch('core.utils.incremental_asr.pause_captured_playback', new_callable=AsyncMock) as pause:
        feed_incremental_control(c, False); await entered.wait()
        if change == 'new_voice':
            c.asr_audio.append(b'\3\0' * 960)
            feed_incremental_control(c, True)
        elif change == 'capture': c.audio_input_generation += 1
        elif change == 'utterance': c.asr_utterance_generation += 1
        else: c.stop_event.set()
        release.set(); await c.incremental_control.task
        pause.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_timeout_or_unavailable_never_forces_pause_or_erases_audio():
    c = connection(); original = list(c.asr_audio)
    c.asr = SimpleNamespace(new_incremental_control=lambda: object(),
        feed_incremental_control=AsyncMock(side_effect=asyncio.TimeoutError))
    c.vad_silence_samples = CONTROL_QUIET_SAMPLES
    with patch('core.utils.incremental_asr.pause_captured_playback', new_callable=AsyncMock) as pause:
        feed_incremental_control(c, False); await c.incremental_control.task
        pause.assert_not_awaited()
    assert c.asr_audio == original and c.incremental_control.disabled


def supported(text='吃一个苹果', **flags):
    return {'content': text, 'event': 'Speech',
            '_playbackAcousticDiagnostic': {'status': 'AGREEMENT'}, **flags}


@pytest.mark.asyncio
@pytest.mark.parametrize('result,pauses', [
    (supported(), True), (supported('给我讲个新故事'), True),
    (supported(_playbackUncertain=True), False),
    (supported(_playbackEchoConfirmed=True), False),
    (supported('不要停止播报'), False),
    ({'content':'吃一个苹果','event':'Speech'}, False)])
async def test_prepared_new_topic_requires_independent_non_echo_evidence(result, pauses):
    c = connection()
    c.asr = SimpleNamespace(recognize_prepared_audio=AsyncMock(return_value=result))
    with patch('core.utils.incremental_asr.pause_captured_playback', new_callable=AsyncMock, return_value=True) as pause:
        prepare_audio_while_speaking(c, b'\1\0' * 12800, True)
        await c.asr_preparation.span.task
        assert pause.await_count == int(pauses)
    c.asr.recognize_prepared_audio.assert_awaited_once_with(
        b''.join(c.asr_audio), c.session_id, c.asr_playback_snapshot)


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['byte_tail', 'capture', 'playback'])
async def test_endpoint_reuse_requires_identical_complete_pcm_capture_and_playback(change):
    c = connection(); c.client_is_speaking = False
    c.asr_playback_snapshot = capture_playback(c)
    c.asr = SimpleNamespace(recognize_prepared_audio=AsyncMock(return_value=supported()))
    prepare_audio_while_speaking(c, b'\1\0' * 12800, True)
    span = c.asr_preparation.span
    await span.task
    pcm = b''.join(c.asr_audio)
    utterance = SimpleNamespace(prepared_audio=prepared_endpoint(c, pcm), generation=1)
    assert await reuse_prepared_audio(c, utterance, pcm, c.asr_playback_snapshot) == supported()
    playback = c.asr_playback_snapshot
    if change == 'byte_tail': pcm += b'\3\0'  # Includes low-voice suffixes called "silence" by VAD.
    elif change == 'capture': c.audio_input_generation += 1
    else: c.client_is_speaking = True; playback = capture_playback(c)
    assert await reuse_prepared_audio(c, utterance, pcm, playback) is None


@pytest.mark.asyncio
async def test_endpoint_can_reuse_pending_complete_preparation_without_duplicate_decode():
    c = connection(); c.client_voice_stop = True
    entered, release = asyncio.Event(), asyncio.Event()
    async def recognize(*_): entered.set(); await release.wait(); return supported()
    c.asr = SimpleNamespace(recognize_prepared_audio=AsyncMock(side_effect=recognize))
    prepare_audio_while_speaking(c, b'\0'*1920, False)
    await entered.wait()
    pcm = b''.join(c.asr_audio)
    span = prepared_endpoint(c, pcm)
    utterance = SimpleNamespace(prepared_audio=span, generation=1)
    c.asr_utterance_generation += 1  # Normal detach does not invalidate owned final PCM.
    c.client_voice_stop = False
    prepare_audio_while_speaking(c, b'\1\0'*960, True)
    assert not span.task.cancelled()  # A later utterance cannot steal this completed span.
    with patch('core.utils.incremental_asr.pause_captured_playback', new_callable=AsyncMock) as pause:
        task = asyncio.create_task(reuse_prepared_audio(c, utterance, pcm, span.playback))
        release.set()
        assert await task == supported()
        pause.assert_not_awaited()  # Final dispatch owns any subsequent preemption.
    assert c.asr.recognize_prepared_audio.await_count == 1


@pytest.mark.asyncio
async def test_preparations_are_bounded_and_plain_logs_never_contain_content_or_ids():
    c = connection(); c.asr = SimpleNamespace(recognize_prepared_audio=AsyncMock(return_value=supported()))
    with patch('core.utils.incremental_asr.pause_captured_playback', new_callable=AsyncMock, return_value=True):
        for _ in range(8):
            prepare_audio_while_speaking(c, b'\1\0'*12800, True)
            await c.asr_preparation.span.task
    assert c.asr.recognize_prepared_audio.await_count == 1  # Same exact audio is not decoded again.
    logged = repr(c.logger.mock_calls)
    assert '吃一个苹果' not in logged and 'private-session' not in logged and 'original' not in logged


@pytest.mark.asyncio
async def test_final_cancellation_propagates_without_cancelling_shared_preparation():
    c = connection(); entered, release = asyncio.Event(), asyncio.Event()
    async def recognize(*_): entered.set(); await release.wait(); return supported()
    c.asr = SimpleNamespace(recognize_prepared_audio=recognize)
    prepare_audio_while_speaking(c, b'\1\0'*12800, True)
    await entered.wait(); span = c.asr_preparation.span
    utterance = SimpleNamespace(prepared_audio=span, generation=1)
    task = asyncio.create_task(reuse_prepared_audio(c, utterance, span.pcm, span.playback))
    await asyncio.sleep(0); task.cancel()
    with pytest.raises(asyncio.CancelledError): await task
    assert not span.task.cancelled()
    c.audio_input_generation += 1
    release.set(); await span.task


@pytest.mark.asyncio
async def test_prepared_provider_uses_full_final_context_and_acoustic_route_not_text_only_preview():
    provider = object.__new__(ASRProvider); provider.recognition_timeout = 12
    provider._recognize_complete = AsyncMock(return_value=supported())
    pcm, playback = bytes(6400), capture_playback(connection())
    assert await provider.recognize_prepared_audio(pcm, 'private-session', playback) == supported()
    provider._recognize_complete.assert_awaited_once_with(
        pcm, probe=True, playback=playback, complete_preview=True)


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['吃一个苹果', '换个故事讲吧'])
async def test_base_reuses_exact_endpoint_preparation_and_stops_native_spelling_before_business(text):
    from core.utils.incremental_asr import PreparedSpan
    conn, asr, utterance, result, events = setup_barge_in(text)
    conn.asr = asr
    completed = asyncio.create_task(asyncio.sleep(0, result=result))
    utterance.prepared_audio = PreparedSpan((1, 2), b''.join(utterance), utterance.playback,
                                           task=completed)
    async def submit(*args, **kwargs):
        events.append('BUSINESS')
        assert events[0] == 'STOP_SENT'
        assert json.loads(args[1])['content'] == text
        return True
    with patch('core.providers.asr.base.learning_trace.record', new_callable=AsyncMock), \
         patch('core.providers.asr.base.submit_recognized_turn', side_effect=submit), \
         patch('core.providers.asr.base.enqueue_asr_report'):
        await asr.handle_voice_stop(conn, utterance)
    assert events == ['STOP_SENT', 'BUSINESS']
    asr.speech_to_text_wrapper.assert_not_awaited()
