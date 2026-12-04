import asyncio
import json
import threading
import queue
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import openai
import pytest

from core import connection as connection_module
from tests.conftest import CONFIG


@pytest.fixture
async def conn(monkeypatch):
    monkeypatch.setattr(connection_module, "setup_logging", lambda: Mock())
    handler = connection_module.ConnectionHandler(CONFIG, None, None, None, None, None)
    handler.loop = asyncio.get_running_loop()
    yield handler
    await handler.close()


@pytest.mark.parametrize('needs_binding', [False, True])
async def test_hello_negotiates_before_slow_configuration_without_opening_application_gate(
        conn, monkeypatch, needs_binding):
    route = AsyncMock()
    monkeypatch.setattr(connection_module, "handleTextMessage", route)
    conn.need_bind = needs_binding
    conn._discard_message_with_bind_prompt = AsyncMock()
    assert not conn.bind_completed_event.is_set()
    await asyncio.wait_for(conn._route_message('{"type":"hello"}'), .1)
    route.assert_awaited_once_with(conn, '{"type":"hello"}')
    assert not conn.bind_completed_event.is_set() and conn.need_bind == needs_binding
    conn._discard_message_with_bind_prompt.assert_not_awaited()


async def test_application_message_waits_for_configuration_longer_than_one_second(conn, monkeypatch):
    route = AsyncMock()
    monkeypatch.setattr(connection_module, "handleTextMessage", route)
    conn._discard_message_with_bind_prompt = AsyncMock()
    ready = conn.loop.call_later(1.1, conn.bind_completed_event.set)
    try:
        await conn._route_message('{"type":"listen","state":"start"}')
    finally:
        ready.cancel()
    route.assert_awaited_once_with(conn, '{"type":"listen","state":"start"}')
    conn._discard_message_with_bind_prompt.assert_not_awaited()


@pytest.mark.parametrize('initialized', [False, True])
async def test_unbound_abort_uses_registered_control_after_initialization(
        conn, monkeypatch, initialized):
    from core.handle.textHandle import message_registry
    from core.handle.textHandler.abortMessageHandler import AbortTextMessageHandler

    registered = message_registry.get_handler('abort')
    assert isinstance(registered, AbortTextMessageHandler)
    control = AsyncMock(wraps=registered.handle)
    monkeypatch.setattr(registered, 'handle', control)
    conn.websocket = SimpleNamespace(send=AsyncMock(), close=AsyncMock())
    conn.tts = SimpleNamespace(close=AsyncMock(), tts_text_queue=queue.Queue(),
                               tts_audio_queue=queue.Queue())
    conn.tts.tts_text_queue.put('old text')
    conn.tts.tts_audio_queue.put(b'old audio')
    conn.need_bind = True
    conn.client_is_speaking = True
    conn.sentence_id = 'old-unbound-playback'
    conn.monitor_generation = 7
    conn.education_generation = 4
    conn._discard_message_with_bind_prompt = AsyncMock()
    if initialized:
        conn.bind_completed_event.set()

    pending = asyncio.create_task(conn._route_message('{"type":"abort"}'))
    try:
        if not initialized:
            await asyncio.sleep(0)
            assert not pending.done()
            control.assert_not_awaited()
            conn.websocket.send.assert_not_awaited()
            assert conn.client_is_speaking and not conn.client_abort
            conn.bind_completed_event.set()
        await asyncio.wait_for(pending, 1)
    finally:
        if not pending.done():
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    control.assert_awaited_once_with(conn, {'type': 'abort'})
    conn._discard_message_with_bind_prompt.assert_not_awaited()
    conn.websocket.send.assert_awaited_once()
    assert json.loads(conn.websocket.send.call_args.args[0]) == {
        'type': 'tts', 'state': 'stop', 'reason': 'interrupted',
        'session_id': conn.session_id,
    }
    assert conn.client_abort and not conn.client_is_speaking
    assert conn.monitor_generation == 8 and conn.education_generation == 5
    assert conn.sentence_id != 'old-unbound-playback'
    assert conn.playback_abort_boundary == ('old-unbound-playback', conn.sentence_id)
    assert conn.tts.tts_text_queue.empty() and conn.tts.tts_audio_queue.empty()
    assert conn.need_bind and not conn.stop_event.is_set()
    conn.websocket.close.assert_not_awaited()


async def test_closed_unbound_connection_cannot_dispatch_registered_abort(conn, monkeypatch):
    from core.handle.textHandle import message_registry

    registered = message_registry.get_handler('abort')
    control = AsyncMock(wraps=registered.handle)
    monkeypatch.setattr(registered, 'handle', control)
    conn.websocket = SimpleNamespace(send=AsyncMock(), close=AsyncMock())
    conn.need_bind = True
    conn.bind_completed_event.set()
    conn.stop_event.set()
    conn._discard_message_with_bind_prompt = AsyncMock()

    await conn._route_message('{"type":"abort"}')

    control.assert_not_awaited()
    conn.websocket.send.assert_not_awaited()
    conn._discard_message_with_bind_prompt.assert_not_awaited()
    assert not conn.client_abort and conn.need_bind


@pytest.mark.parametrize('message', [b'encoded audio', '{"type":"mcp"}', '{"type":"listen"}',
                                  '{"type":"hello"', '[{"type":"hello"}]'])
async def test_non_hello_cannot_bypass_initialization_or_binding(conn, monkeypatch, message):
    route = AsyncMock()
    monkeypatch.setattr(connection_module, "handleTextMessage", route)
    conn.need_bind = True
    conn._discard_message_with_bind_prompt = AsyncMock()
    pending = asyncio.create_task(conn._route_message(message))
    await asyncio.sleep(0)
    assert not pending.done()
    route.assert_not_awaited()
    conn._discard_message_with_bind_prompt.assert_not_awaited()
    conn.bind_completed_event.set()
    await pending
    route.assert_not_awaited()
    conn._discard_message_with_bind_prompt.assert_awaited_once()


async def test_closed_connection_cannot_restart_hello(conn, monkeypatch):
    route = AsyncMock()
    monkeypatch.setattr(connection_module, "handleTextMessage", route)
    conn.stop_event.set()
    await conn._route_message('{"type":"hello"}')
    route.assert_not_awaited()


async def test_ready_is_published_after_components_finish(conn):
    started = asyncio.Event()
    release = threading.Event()

    def initialize_components():
        conn.loop.call_soon_threadsafe(started.set)
        assert release.wait(2)

    conn._initialize_components = initialize_components
    conn.initialization_task = asyncio.create_task(conn._background_initialize())
    try:
        await asyncio.wait_for(started.wait(), 2)
        assert not conn.bind_completed_event.is_set()
    finally:
        release.set()
        await conn.initialization_task
    assert conn.bind_completed_event.is_set()


async def test_disconnect_cancels_pending_configuration_before_executor_shutdown(conn):
    started = asyncio.Event()

    async def pending_configuration():
        started.set()
        await asyncio.Event().wait()

    conn._initialize_private_config_async = pending_configuration
    conn._initialize_components = Mock()
    conn.initialization_task = asyncio.create_task(conn._background_initialize())
    await started.wait()
    await conn.close()
    assert conn.initialization_task.cancelled()
    assert conn.executor is None
    conn._initialize_components.assert_not_called()


async def test_timeout_task_can_close_itself_and_still_release_all_resources(conn):
    conn.websocket=SimpleNamespace(close=AsyncMock())
    conn.tts=SimpleNamespace(close=AsyncMock(),tts_text_queue=queue.Queue(),tts_audio_queue=queue.Queue())
    conn.asr=SimpleNamespace(close=AsyncMock())
    async def timeout_owner():
        conn.timeout_task=asyncio.current_task()
        await conn.close()
    outcome=await asyncio.gather(asyncio.create_task(timeout_owner()),return_exceptions=True)
    assert outcome==[None]
    assert conn.executor is None
    conn.websocket.close.assert_awaited_once();conn.tts.close.assert_awaited_once();conn.asr.close.assert_awaited_once()


async def test_one_provider_cleanup_failure_cannot_skip_other_cleanup_or_executor(conn):
    conn.websocket=SimpleNamespace(close=AsyncMock())
    conn.tts=SimpleNamespace(close=AsyncMock(side_effect=OSError('broken provider')),tts_text_queue=queue.Queue(),tts_audio_queue=queue.Queue())
    conn.asr=SimpleNamespace(close=AsyncMock())
    await conn.close()
    conn.asr.close.assert_awaited_once()
    assert conn.executor is None and conn.stop_event.is_set()


async def test_concurrent_and_repeated_disconnects_only_close_resources_once(conn):
    entered,release=asyncio.Event(),asyncio.Event()
    async def closing():entered.set();await release.wait()
    conn.websocket=SimpleNamespace(close=AsyncMock())
    conn.tts=SimpleNamespace(close=AsyncMock(side_effect=closing),tts_text_queue=queue.Queue(),tts_audio_queue=queue.Queue())
    conn.asr=SimpleNamespace(close=AsyncMock())
    first=asyncio.create_task(conn.close());await entered.wait()
    second=asyncio.create_task(conn.close());await asyncio.sleep(0)
    release.set();await asyncio.gather(first,second);await conn.close()
    conn.websocket.close.assert_awaited_once();conn.tts.close.assert_awaited_once();conn.asr.close.assert_awaited_once()


async def test_canceling_a_close_caller_does_not_abandon_resource_cleanup(conn):
    entered,release=asyncio.Event(),asyncio.Event()
    async def closing():entered.set();await release.wait()
    conn.websocket=SimpleNamespace(close=AsyncMock(side_effect=closing))
    first=asyncio.create_task(conn.close());await entered.wait()
    first.cancel()
    await asyncio.gather(first,return_exceptions=True)
    assert not conn._connection_close_task.cancelled()
    release.set();await conn.close()
    assert conn.executor is None and conn._connection_close_task.done()


@pytest.mark.parametrize('reason',['disconnect','blocked_stop'])
async def test_recognition_child_can_finish_the_cleanup_it_initiated(conn,monkeypatch,reason):
    from core.utils.audio_input import AudioInputUtterance
    from core.utils.recognition_dispatcher import RecognitionDispatcher
    from core.handle.abortHandle import handleAbortMessage
    completed=asyncio.Event()
    async def blocked_send(_):await asyncio.Event().wait()
    conn.websocket=SimpleNamespace(close=AsyncMock(),send=blocked_send)
    monkeypatch.setattr('core.handle.abortHandle.ABORT_SEND_TIMEOUT',.01)
    async def recognize(connection,utterance):
        if reason=='blocked_stop':
            with pytest.raises(asyncio.TimeoutError):await handleAbortMessage(connection)
        else:
            await connection.close()
        completed.set()
    dispatcher=conn.recognition_dispatcher=RecognitionDispatcher(conn,recognize)
    dispatcher.submit(AudioInputUtterance([b'complete input']))
    await asyncio.wait_for(dispatcher.task,2)
    await asyncio.wait_for(conn.close(),2)
    assert completed.is_set(), 'Cleanup canceled its own recognition initiator'
    assert conn.stop_event.is_set() and conn.executor is None
    conn.websocket.close.assert_awaited_once()


async def test_disconnect_cancels_owned_audio_and_speculation_tasks(conn):
    tasks=[asyncio.create_task(asyncio.Event().wait()) for _ in range(7)]
    conn.audio_processing_task,conn.vad_resume_task=tasks[:2]
    conn.asr_preview=SimpleNamespace(task=tasks[2]);conn.short_stop_probe=SimpleNamespace(task=tasks[3])
    conn.recognition_hint_task=tasks[4]
    conn.monitor_wake_task=tasks[5]
    conn.pet_knowledge_task=tasks[6]
    await conn.close()
    assert all(task.cancelled() for task in tasks)


async def test_repeated_new_turns_do_not_fill_executor_with_obsolete_policies(conn, monkeypatch):
    from core.handle import receiveAudioHandle as receive
    release = threading.Event()
    entered = [threading.Event() for _ in range(5)]
    def occupied(index):
        entered[index].set()
        release.wait(5)
    for index in range(5):
        conn.executor.submit(occupied, index)
    for event in entered:
        assert event.wait(1)
    monkeypatch.setattr(receive, 'send_stt_message', AsyncMock())
    monkeypatch.setattr(receive, 'learning_acknowledgement', lambda *a: False)
    monkeypatch.setattr(receive, 'chat_with_monitor', lambda *a: None)
    try:
        for index in range(500):
            await receive.startToChat(conn, f'第{index}轮', monitor_policy={'record': True, 'inputText': str(index)})
        # Cancellation of a concurrent Future alone doesn't remove its executor
        # work item. Check the real queue, including cancelled work items.
        assert conn.executor._work_queue.qsize() <= 5
    finally:
        release.set()
        conn.executor.shutdown(wait=True, cancel_futures=True)


async def test_initialization_timeout_closes_without_a_false_binding_prompt(conn):
    conn.config["connection_init_timeout"] = 0.01
    conn._discard_message_with_bind_prompt = AsyncMock()
    conn.close = AsyncMock()
    await conn._route_message('{"type":"listen","state":"start"}')
    conn.close.assert_awaited_once()
    conn._discard_message_with_bind_prompt.assert_not_awaited()
    conn.executor.shutdown(wait=False)


async def test_component_initialization_error_closes_the_connection(conn):
    conn._initialize_components = Mock(side_effect=RuntimeError("initialization failed"))
    conn.close = AsyncMock()
    await conn._background_initialize()
    conn.close.assert_awaited_once()
    conn.executor.shutdown(wait=False)


@pytest.mark.parametrize("body,expected", [
    ({"error": {"code": "1113"}}, "模型服务提示额度不可用，请联系管理员检查账户。"),
    ({"code": 1113}, "模型服务提示额度不可用，请联系管理员检查账户。"),
    ({"error": {"code": "1305"}}, "通用服务错误"),
])
async def test_model_error_is_spoken_and_finishes_the_audio_turn(conn, body, expected):
    request = httpx.Request("POST", "https://open.bigmodel.cn/api/paas/v4/chat/completions")
    error = openai.APIStatusError("provider error", response=httpx.Response(429, request=request), body=body)

    def failed_stream(*args, **kwargs):
        raise error
        yield ""

    conn.intent_type = "nointent"
    conn.config["system_error_response"] = "通用服务错误"
    conn.tts = SimpleNamespace(tts_text_queue=queue.Queue())
    conn.llm = SimpleNamespace(response=failed_stream)
    conn.chat("你好")
    messages = [conn.tts.tts_text_queue.get_nowait() for _ in range(3)]
    assert messages[1].content_detail == expected
    assert messages[0].sentence_type == connection_module.SentenceType.FIRST
    assert messages[-1].sentence_type == connection_module.SentenceType.LAST
    assert len({message.sentence_id for message in messages}) == 1
