"""Wake opens listening without cached sharing subtitles or observation writes."""
import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from core.handle.monitorHandle import prepare_monitor_turn
from core.handle.monitorHandle import UNAVAILABLE


def connection():
    return SimpleNamespace(read_config_from_api=True, config={'manager-api': {'url': 'http://manager.invalid', 'secret': 'fixture'}},
        device_id='02:00:00:00:00:81', session_id='wake', pet_input_generation=1,
        websocket=SimpleNamespace(send=AsyncMock()), monitor_pending_notice=('child', 6, '旧的家长提示'))


def manager(data):
    response = MagicMock()
    response.json.return_value = {'code': 0, 'data': data}
    client = MagicMock()
    client.__aenter__.return_value.post = AsyncMock(return_value=response)
    return client


@pytest.mark.asyncio
@pytest.mark.parametrize('negotiated', [True, False])
async def test_detect_opens_post_wake_pcm_immediately_only_for_fenced_clients(negotiated):
    from core.handle.textHandler.listenMessageHandler import ListenTextMessageHandler
    from core.utils.audio_input import AudioInputFrame, AudioInputQueue
    c = connection()
    c.read_config_from_api = False
    c.audio_hello_received = True
    c.interruption_mode = 'asr' if negotiated else 'vad'
    c.client_listen_mode = 'realtime'
    c.reset_audio_states = MagicMock()
    c.asr_audio_queue = AudioInputQueue()
    c.asr_audio_queue.put_nowait(AudioInputFrame(bytes(640), 0))
    with patch('core.utils.wake_audio_probe.wake_audio_probe.boundary', new_callable=AsyncMock), \
         patch('core.utils.learning_trace.learning_trace.record', new_callable=AsyncMock):
        await ListenTextMessageHandler().handle(c, {'state':'detect','text':'你好，元仔在吗？'})
        await c.wake_trace_task
    assert c.asr_audio_queue.empty() and c.audio_input_generation == 1
    assert c.audio_capture_ready
    assert (c.wake_guard_until == 0) is negotiated
    assert c.direct_wake_phrase == '元仔在吗' and c.monitor_assistant_name == '元仔'


@pytest.mark.asyncio
async def test_wake_discards_old_and_new_notice_without_sending_subtitles():
    c = connection()
    client = manager({'protected': True, 'childId': 'child', 'version': 6, 'record': False,
        'silent': True, 'displayNotice': '聊天记录供家长查看'})
    with patch('httpx.AsyncClient', return_value=client):
        result = await prepare_monitor_turn(c, '元仔在吗', source='WAKE')
    assert result['silent'] and result['record'] is False
    assert 'displayNotice' not in result and c.monitor_pending_notice is None
    c.websocket.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_first_question_after_wake_is_preserved_and_not_replaced_by_cached_notice():
    c = connection()
    with patch('httpx.AsyncClient', return_value=manager({'protected': True, 'childId': 'child',
            'version': 6, 'record': False, 'silent': True, 'wakeListening': True})):
        await prepare_monitor_turn(c, '元仔在吗', source='WAKE')
    client = manager({'protected': True, 'childId': 'child', 'version': 6, 'record': True,
                      'eventId': 'first', 'prompt': 'child'})
    with patch('httpx.AsyncClient', return_value=client):
        result = await prepare_monitor_turn(c, '冰为什么会融化？')
    assert result['record'] is True and result['inputText'] == '冰为什么会融化？'
    assert client.__aenter__.return_value.post.call_args.kwargs['json']['content'] == '冰为什么会融化？'
    c.websocket.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_non_wake_sharing_notice_still_displays():
    c = connection()
    with patch('httpx.AsyncClient', return_value=manager({'protected': True, 'childId': 'child',
        'version': 7, 'record': False, 'silent': True, 'displayNotice': '分享范围有变化，请核对设置'})):
        result = await prepare_monitor_turn(c, '开始陪伴')
    assert result['record'] is False
    c.websocket.send.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('words, duplicate', [
    ('你好，元仔在吗？', True), ('元仔在吗，为什么树叶是绿的？', False),
    ('你好，袁仔在吗？', True), ('元仔在吗，帮帮我，有人打我。', False),
    ('乐乐在吗？', False)])
async def test_first_real_asr_turn_after_detect_only_deduplicates_the_same_wake(words, duplicate):
    from core.utils.speech_input import capture_playback
    from tests.core.handle.test_barge_in_priority import setup
    c, asr, audio, _, _ = setup(words, verified=False)
    c.client_is_speaking = False
    c.features = {'s31_dialogue_ui_v1': True}
    c.monitor_assistant_name = '元仔'
    c.direct_wake_phrase = '元仔在吗'
    audio.playback = capture_playback(c)
    with patch('core.providers.asr.base.learning_trace.record', new_callable=AsyncMock), \
         patch('core.providers.asr.base.submit_recognized_turn', new_callable=AsyncMock, return_value=True) as route, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(c, audio)
    assert c.direct_wake_phrase is None
    if duplicate:
        route.assert_not_awaited()
        report.assert_not_called()
    else:
        assert json.loads(route.await_args.args[1])['content'] == words
        report.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('words, caption', [
    ('袁仔在吗？', '元仔在吗？'), ('元崽在嗎？', '元仔在嗎？'),
    ('有人在单吗？', '有人在单吗？'), ('袁仔在吗？请帮我。', '袁仔在吗？请帮我。'),
    ('查一下袁仔这两个字。', '查一下袁仔这两个字。'),
])
async def test_s31_spoken_address_keeps_the_final_text_consistent(words, caption):
    from core.utils.speech_input import capture_playback
    from tests.core.handle.test_barge_in_priority import setup
    c, asr, audio, raw, _ = setup(words, verified=False)
    c.client_is_speaking = False
    c.features = {'s31_dialogue_ui_v1': True}
    c.monitor_assistant_name = '元仔'
    audio.playback = capture_playback(c)
    with patch('core.providers.asr.base.learning_trace.record', new_callable=AsyncMock), \
         patch('core.providers.asr.base.submit_recognized_turn', new_callable=AsyncMock, return_value=True) as route, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(c, audio)
    assert json.loads(route.await_args.args[1])['content'] == caption
    assert json.loads(report.call_args.args[1])['content'] == caption
    assert raw['content'] == words


@pytest.mark.asyncio
@pytest.mark.parametrize('words, confirmed, expected, reviewed', [
    ('有人在单吗？', True, '元仔在吗？', True),
    ('有人在單嗎？', True, '元仔在嗎？', True),
    ('有人在单吗？', False, '有人在单吗？', True),
    ('元带在吗？', True, '元仔在吗？', True),
    ('元带在吗？', False, '元带在吗？', True),
    ('人在在吗？', True, '元仔在吗？', True),
    ('人在在吗？', False, '人在在吗？', True),
    ('人仔在吗？', True, '元仔在吗？', True),
    ('人仔在吗？', False, '人仔在吗？', True),
    ('连在单吗？', True, '元仔在吗？', True),
    ('袁代在吗？', True, '元仔在吗？', True),
    ('袁大在吗？', False, '袁大在吗？', True),
    ('连载在吗？', True, '连载在吗？', False),
    ('有人在吗？', True, '有人在吗？', False),
    ('有人在单独上课吗？', True, '有人在单独上课吗？', False),
    ('你刚才说的是「有人在单吗」吗？', True, '你刚才说的是「有人在单吗」吗？', False),
])
async def test_s31_ambiguous_address_requires_complete_acoustic_confirmation(words, confirmed, expected, reviewed):
    from core.utils.speech_input import capture_playback
    from tests.core.handle.test_barge_in_priority import setup
    conn, asr, audio, raw, _ = setup(words, verified=False)
    conn.client_is_speaking = False
    conn.features = {'s31_dialogue_ui_v1': True}
    conn.monitor_assistant_name = '元仔'
    audio.playback = capture_playback(conn)
    asr.confirm_s31_address = AsyncMock(return_value=confirmed)
    with patch('core.providers.asr.base.learning_trace.record', new_callable=AsyncMock), \
         patch('core.providers.asr.base.submit_recognized_turn', new_callable=AsyncMock, return_value=True) as route, \
         patch('core.providers.asr.base.enqueue_asr_report'):
        await asr.handle_voice_stop(conn, audio)
    if reviewed:
        rival = words.rstrip('？').translate(str.maketrans("單嗎帶連", "单吗带连"))
        asr.confirm_s31_address.assert_awaited_once_with(b''.join(audio), rival)
    else:
        asr.confirm_s31_address.assert_not_awaited()
    assert json.loads(route.await_args.args[1])['content'] == expected
    assert raw['content'] == words


@pytest.mark.asyncio
async def test_s31_address_readback_does_not_route_an_old_capture():
    from core.utils.speech_input import capture_playback
    from tests.core.handle.test_barge_in_priority import setup
    conn, asr, audio, _, _ = setup('有人在单吗？', verified=False)
    conn.client_is_speaking = False
    conn.features = {'s31_dialogue_ui_v1': True}
    conn.monitor_assistant_name = '元仔'
    audio.playback = capture_playback(conn)

    async def read_address(_, __):
        conn.audio_input_generation += 1
        return True

    asr.confirm_s31_address = read_address
    with patch('core.providers.asr.base.submit_recognized_turn', new_callable=AsyncMock) as route:
        await asr.handle_voice_stop(conn, audio)
    route.assert_not_awaited()


def test_s31_address_leaves_lessons_playback_and_other_devices_alone():
    from core.utils.speech_input import correct_s31_address
    text = {'content': '袁仔在吗？', 'language': 'zh', 'event': 'Speech'}
    c = SimpleNamespace(config={}, monitor_assistant_name='元仔',
                        features={'s31_dialogue_ui_v1': True})
    playing = SimpleNamespace(client_is_speaking=True)
    quiet = SimpleNamespace(client_is_speaking=False)
    assert correct_s31_address(c, text, playing) is text
    c.education_mode = {'kind': 'lesson'}
    assert correct_s31_address(c, text, quiet) is text
    c.education_mode = None
    c.features = {}
    assert correct_s31_address(c, text, quiet) is text


def test_wake_only_defers_scheduled_reminders_while_listening_starts():
    import time
    from core.handle.petHandle import reminder_idle
    c = SimpleNamespace(tts=object(), direct_wake_quiet_until=time.monotonic()+5)
    assert not reminder_idle(c)
    c.direct_wake_quiet_until = time.monotonic()-1
    assert reminder_idle(c)


@pytest.mark.asyncio
@pytest.mark.parametrize('words', ['妈妈在吗？', '元仔在吗你知道妈妈在吗？'])
async def test_detect_routes_whole_question_without_changing_wake_name(words):
    from core.handle.textHandler.listenMessageHandler import ListenTextMessageHandler
    c=connection()
    c.reset_audio_states=MagicMock()
    c.monitor_assistant_name='元仔'
    handler=ListenTextMessageHandler()
    with patch.object(handler, '_enqueue_detected_text') as route:
        await handler.handle(c, {'state':'detect','text':words})
    route.assert_called_once_with(c, words)
    assert c.monitor_assistant_name == '元仔'


@pytest.mark.asyncio
async def test_cancelled_wake_fails_closed_on_deployed_python310():
    c = connection(); c.monitor_wake_task = asyncio.create_task(asyncio.sleep(100))
    c.monitor_wake_task.cancel()
    with patch('httpx.AsyncClient') as client:
        policy = await prepare_monitor_turn(c, '第一个问题')
    client.assert_not_called()
    assert policy['record'] is False and policy['forcedReply'] == UNAVAILABLE


@pytest.mark.asyncio
async def test_cancelled_first_question_does_not_turn_into_a_new_request():
    c = connection(); pending = c.monitor_wake_task = asyncio.create_task(asyncio.sleep(100))
    with patch('httpx.AsyncClient') as client:
        question = asyncio.create_task(prepare_monitor_turn(c, '第一个问题'))
        await asyncio.sleep(0)
        question.cancel()
        with pytest.raises(asyncio.CancelledError):
            await question
    client.assert_not_called()
    assert not pending.cancelled()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
