import asyncio
import json
import threading
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils.audio_input import AudioInputUtterance
from core.utils.playback_recognition import confirmed_playback_request, reviewed_playback
from core.utils.recognized_turns import RecognizedTurnDispatcher
from core.utils.speech_input import capture_playback, remember_playback


class StubASR(ASRProviderBase):
    interface_type = InterfaceType.LOCAL
    language = 'zh'

    async def speech_to_text(self, *args, **kwargs):
        return '', None


def setup(text='吃一个苹果', *, spoken='apple, A, P, P, L, E', verified=True):
    events = []
    conn = SimpleNamespace(audio_input_generation=1, voiceprint_provider=None, session_id='test',
        client_is_speaking=True, sentence_id='native-spelling', interruption_mode='asr',
        client_listen_mode='realtime', logger=MagicMock(), stop_event=threading.Event(),
        client_abort=False, monitor_generation=1, clear_queues=MagicMock())
    async def send(payload):
        if json.loads(payload).get('state') == 'stop':
            events.append('STOP_SENT')
    conn.websocket = SimpleNamespace(send=AsyncMock(side_effect=send))
    conn.clearSpeakStatus = lambda: setattr(conn, 'client_is_speaking', False)
    remember_playback(conn, spoken)
    captured = replace(capture_playback(conn), english_demo_word='apple', dictionary_query='apple')
    result = {'content': text, 'event': 'Speech', 'language': 'zh'}
    if verified:
        result = reviewed_playback(result, {'status': 'SPEECH', 'text': text}, captured)
    asr = StubASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=(result, None))
    utterance = AudioInputUtterance([b'\0' * 32000], playback=captured, generation=1)
    return conn, asr, utterance, result, events


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['停一下。', '吃一个苹果', '换个故事讲吧'])
async def test_stop_and_verified_new_request_preempt_before_trace_and_business(text):
    conn, asr, utterance, result, events = setup(text)
    async def trace(*args, **kwargs):
        events.append('TRACE')
        assert events[0] == 'STOP_SENT'
    async def submit(*args, **kwargs):
        events.append('BUSINESS')
        assert events[0] == 'STOP_SENT'
        assert json.loads(args[1])['content'] == text
        return True
    with patch('core.providers.asr.base.learning_trace.record', side_effect=trace), \
         patch('core.providers.asr.base.submit_recognized_turn', side_effect=submit) as route, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(conn, utterance)
    assert events[0] == 'STOP_SENT'
    assert events.count('STOP_SENT') == 1
    assert route.await_count == report.call_count == int(text != '停一下。')


@pytest.mark.asyncio
async def test_verified_feed_command_cancels_busy_business_before_its_queue():
    conn, asr, utterance, result, events = setup()
    entered, blocked = asyncio.Event(), asyncio.Event()
    async def previous_business(*args, **kwargs):
        entered.set()
        await blocked.wait()
    dispatcher = conn.recognized_turn_dispatcher = RecognizedTurnDispatcher(conn)
    dispatcher.submit('earlier slow policy request', previous_business)
    await entered.wait()
    async def new_business(c, text, **kwargs):
        events.append('NEW_BUSINESS')
        assert events[0] == 'STOP_SENT'
        assert json.loads(text)['content'] == '吃一个苹果'
    with patch('core.providers.asr.base.startToChat', side_effect=new_business), \
         patch('core.providers.asr.base.learning_trace.record', new_callable=AsyncMock), \
         patch('core.providers.asr.base.enqueue_asr_report'):
        await asr.handle_voice_stop(conn, utterance)
        await dispatcher.task
    assert not blocked.is_set()
    assert events == ['STOP_SENT', 'NEW_BUSINESS']
    assert not conn.client_is_speaking


@pytest.mark.asyncio
@pytest.mark.parametrize('reason', ['primary-only', 'echo', 'uncertain', 'newer-reply', 'old-capture'])
async def test_unsafe_unverified_or_stale_input_never_preempts_a_new_reply(reason):
    conn, asr, utterance, result, events = setup(verified=reason != 'primary-only',
        spoken='我们来吃一个苹果吧。' if reason == 'echo' else 'apple, A, P, P, L, E')
    if reason == 'uncertain':
        result['_playbackUncertain'] = True
        result['_playbackAcousticDiagnostic']['status'] = 'DISAGREEMENT'
    elif reason == 'newer-reply':
        conn.sentence_id = 'newer-reply'
    elif reason == 'old-capture':
        conn.audio_input_generation += 1
    with patch('core.providers.asr.base.learning_trace.record', new_callable=AsyncMock), \
         patch('core.providers.asr.base.submit_recognized_turn', new_callable=AsyncMock) as route, \
         patch('core.providers.asr.base.enqueue_asr_report'):
        await asr.handle_voice_stop(conn, utterance)
    assert 'STOP_SENT' not in events
    assert conn.client_is_speaking
    if reason != 'primary-only':
        route.assert_not_awaited()


@pytest.mark.asyncio
async def test_paused_old_input_cannot_reenter_after_diagnostics_yield_to_a_new_reply():
    conn, asr, utterance, result, events = setup()
    async def trace(*args, **kwargs):
        conn.sentence_id, conn.client_is_speaking, conn.client_abort = 'newer-reply', True, False
    with patch('core.providers.asr.base.learning_trace.record', side_effect=trace), \
         patch('core.providers.asr.base.submit_recognized_turn', new_callable=AsyncMock) as route, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(conn, utterance)
    assert events == ['STOP_SENT']
    assert conn.sentence_id == 'newer-reply' and conn.client_is_speaking
    route.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.parametrize('text', ['不要停止播报', '他说停一下', '嗯'])
def test_echo_backchannels_and_quoted_requests_are_not_early_barge_in_permissions(text):
    conn, asr, utterance, result, events = setup(text, spoken='他说停一下，然后继续故事。')
    assert confirmed_playback_request(result, utterance.playback) is False
