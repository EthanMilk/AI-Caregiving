import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.utils.audio_input import AudioInputUtterance, begin_capture
from core.utils.asr_preview import PreviewState, probe_asr_preview, ready_preview
from core.utils.fast_stop import capture_epoch
from core.utils.recognition_dispatcher import RecognitionDispatcher, current_recognition
from core.utils.recognized_turns import RecognizedTurnDispatcher, submit_recognized_turn
from core.utils.recognized_turns import priority_control
from core.utils.speech_input import capture_playback, playback_echo, playback_backchannel, remember_playback
from core.utils.device_diagnostics import ConnectionDiagnostics
from core.utils.connection_cleanup import close_connection


def connection(**kwargs):
    return SimpleNamespace(**dict(dict(stop_event=threading.Event(), logger=MagicMock(),
        audio_input_generation=0, asr_utterance_generation=0, reset_audio_states=MagicMock()), **kwargs))


@pytest.mark.parametrize('text', ['小兔子沿着森林的小路回家。', '嗯'])
def test_tail_echo_uses_recording_clock_even_after_slow_recognition(text):
    conn = connection(interruption_mode='asr', client_is_speaking=False,
        sentence_id='story', playback_stopped_at=100)
    remember_playback(conn, '小兔子沿着森林的小路回家。', at=99.8)
    tail = capture_playback(conn, at=100.2)
    later_user = capture_playback(conn, at=102)
    check = playback_backchannel if text == '嗯' else playback_echo
    with patch('core.utils.speech_input.time.monotonic', return_value=1000):
        assert check(tail, text)
        assert not check(later_user, text)


def test_new_pcm_invalidates_preview_even_when_vad_missed_a_quiet_suffix():
    conn = connection(asr_audio=[b'\1\0' * 3200])
    conn.asr_preview = PreviewState(epoch=capture_epoch(conn), revision=1, result_revision=1,
        result={'content': '打开摄像头'}, result_audio_bytes=6400)
    assert ready_preview(conn)
    conn.asr_audio.append(b'\2\0' * 3200)
    assert ready_preview(conn) is None


def test_quiet_conversation_does_not_decode_each_pause_twice():
    asr = SimpleNamespace(recognize_preview=AsyncMock())
    conn = connection(asr=asr, client_is_speaking=False, client_listen_mode='realtime',
        interruption_mode='asr', asr_audio=[b'\1\0' * 8000])
    probe_asr_preview(conn, False)
    asr.recognize_preview.assert_not_called()


@pytest.mark.parametrize('text,priority', [('停一下，现在音量是多少？', True), ('请待机吧', True),
    ('他说停一下，我就停下了', False), ('不要停下来，继续讲', False)])
def test_only_direct_controls_can_preempt_business_work(text, priority):
    assert priority_control(text) is priority


def test_parallel_acoustic_work_and_noise_do_not_overwrite_audible_turn_timing():
    now = [1.0]
    diag = ConnectionDiagnostics('30:ed:a0:2b:76:d0', 'session', clock=lambda: now[0], wall=lambda: 100)
    diag.begin('TEXT')
    diag.mark('llm_start', 'story')
    original = diag.turn['id']
    diag.voice()
    now[0] = 2.0
    timing = diag.capture_asr()
    now[0] = 3.0
    diag.asr_mark(timing, 'asr_start')
    now[0] = 3.5
    diag.asr_mark(timing, 'asr_done')
    diag.asr_fault('ASR_EMPTY')
    assert diag.turn['id'] == original and diag.turn['sentence'] == 'story'
    assert all(event['kind'] == 'FAULT' for event in diag.events)
    now[0] = 4.0
    diag.accept_asr(timing)
    assert diag.turn['source'] == 'AUDIO'
    assert diag.turn['durations'] == {'vadMs': 1000, 'asrQueueMs': 1000, 'asrMs': 500, 'routingQueueMs': 500}
    assert diag.events[-1]['id'] == original and diag.events[-1]['outcome'] == 'INTERRUPTED'


@pytest.mark.asyncio
async def test_later_noise_candidate_cannot_invalidate_first_complete_sentence():
    conn = connection()
    entered, release = asyncio.Event(), asyncio.Event()
    delivered = []
    async def recognize(c, utterance):
        if utterance[0] == b'valid command':
            entered.set()
            await release.wait()
        if current_recognition(c, utterance) and utterance[0] != b'noise':
            delivered.append(utterance[0])
    worker = RecognitionDispatcher(conn, recognize)
    worker.submit(AudioInputUtterance([b'valid command']))
    await entered.wait()
    worker.submit(AudioInputUtterance([b'noise']))
    release.set()
    await worker.task
    assert delivered == [b'valid command']


@pytest.mark.asyncio
async def test_business_http_wait_does_not_stall_next_acoustic_recognition():
    conn = connection(recognized_turn_dispatcher=None)
    entered, release = asyncio.Event(), asyncio.Event()
    routed, decoded = [], []
    async def router(c, text):
        routed.append(text)
        if text == 'first':
            entered.set()
            await release.wait()
    async def recognize(c, utterance):
        decoded.append(utterance[0])
        await submit_recognized_turn(c, utterance[0].decode(), router)
    worker = RecognitionDispatcher(conn, recognize)
    worker.submit(AudioInputUtterance([b'first']))
    await entered.wait()
    worker.submit(AudioInputUtterance([b'second']))
    await worker.task
    assert decoded == [b'first', b'second'] and routed == ['first']
    release.set()
    await conn.recognized_turn_dispatcher.task
    assert routed == ['first', 'second']


@pytest.mark.asyncio
async def test_explicit_stop_cancels_waiting_business_work_before_its_action():
    conn = connection()
    entered = asyncio.Event()
    actions = []
    async def router(c, text):
        if text == '查一个词':
            entered.set()
            await asyncio.Event().wait()
            actions.append('stale card')
        else:
            actions.append(text)
    worker = RecognizedTurnDispatcher(conn)
    worker.submit('查一个词', router)
    await entered.wait()
    worker.submit('停一下', router)
    await worker.task
    assert actions == ['停一下']


@pytest.mark.asyncio
async def test_abort_inside_new_route_preserves_the_accepted_turn_and_next_sentence():
    conn = connection()
    results = []
    worker = conn.recognized_turn_dispatcher = RecognizedTurnDispatcher(conn)
    async def router(c, text):
        worker.discard(external=True)
        results.append(text)
    worker.submit('第一句', router)
    worker.submit('第二句', router)
    await worker.task
    assert results == ['第一句', '第二句']


@pytest.mark.asyncio
async def test_capture_reset_cancels_routing_and_drops_pending_old_requests():
    conn = connection()
    entered = asyncio.Event()
    results = []
    async def router(c, text):
        entered.set()
        await asyncio.Event().wait()
        results.append(text)
    worker = conn.recognized_turn_dispatcher = RecognizedTurnDispatcher(conn)
    worker.submit('old', router)
    await entered.wait()
    worker.submit('pending', router)
    begin_capture(conn)
    await worker.task
    assert not results and not worker.pending and worker.active is None


@pytest.mark.asyncio
async def test_route_can_close_its_own_connection_without_cancelling_its_caller_or_deadlocking():
    conn = connection(websocket=SimpleNamespace(close=AsyncMock()), clear_queues=MagicMock())
    closed = asyncio.Event()
    async def router(c, text):
        await close_connection(c)
        closed.set()
    worker = conn.recognized_turn_dispatcher = RecognizedTurnDispatcher(conn)
    worker.submit('结束聊天', router)
    await asyncio.wait_for(worker.task, 2)
    assert closed.is_set() and conn.stop_event.is_set() and worker.active is None
    conn.websocket.close.assert_awaited_once()
