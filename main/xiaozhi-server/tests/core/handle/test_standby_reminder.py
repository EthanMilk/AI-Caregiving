import asyncio
import json
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from core.handle.textHandler import standbyReminderHandler as module
from core.handle import sendAudioHandle  # Load synchronous configuration before async tests.


def connection(**extra):
    values = dict(device_id='30:ed:a0:2b:76:d0', stop_event=asyncio.Event(),
                  tts=object(), websocket=SimpleNamespace(send=AsyncMock()),
                  client_is_speaking=False, monitor_generation=5,
                  session_id='session', sentence_id='previous')
    values.update(extra)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_reminder_releases_old_lcd_overlay_before_starting_tts(monkeypatch):
    from core.handle import petHandle, educationHandle
    c = connection(client_abort=False, education_mode={'kind': 'read', 'position': 2})
    order = []
    async def clear(conn, name, args):
        assert conn is c and name == 'self.education.clear_card' and args == {}
        order.append('clear')
        return True
    async def send(conn, state):
        assert conn is c and state == 'start'
        order.append('tts')
    monkeypatch.setattr(educationHandle, '_rpc', clear)
    monkeypatch.setattr(sendAudioHandle, 'send_tts_message', send)
    assert await petHandle.start_reminder_playback(c)
    assert order == ['clear', 'tts'] and c.client_is_speaking
    assert c.education_mode == {'kind': 'read', 'position': 2}


@pytest.mark.asyncio
async def test_user_activity_while_reminder_clears_screen_prevents_output(monkeypatch):
    from core.handle import petHandle, educationHandle
    c = connection(client_abort=False)
    entered, release = asyncio.Event(), asyncio.Event()
    async def clear(*args):
        entered.set()
        await release.wait()
        return True
    send = AsyncMock()
    monkeypatch.setattr(educationHandle, '_rpc', clear)
    monkeypatch.setattr(sendAudioHandle, 'send_tts_message', send)
    task = asyncio.create_task(petHandle.start_reminder_playback(c))
    await asyncio.wait_for(entered.wait(), 1)
    c.audio_input_generation = 1
    release.set()
    assert await task is False
    send.assert_not_awaited()
    assert c.client_is_speaking is False


@pytest.mark.asyncio
async def test_reminder_is_forced_system_speech_without_asr_or_child_record(monkeypatch):
    c = connection()
    status = {'allowed': True, 'standalone': True, 'childId': 'child', 'version': '1:2:3',
              'reminder': {'id': 'a'*32, 'reply': '学习时间到了。'}}
    request = AsyncMock(return_value=status)
    submit = Mock()
    monkeypatch.setattr(module, 'request', request)
    monkeypatch.setitem(sys.modules, 'core.handle.monitorHandle', SimpleNamespace(chat_with_monitor=object()))
    monkeypatch.setitem(sys.modules, 'core.utils.turn_dispatcher', SimpleNamespace(submit_monitor_turn=submit))
    await module.StandbyReminderHandler().handle(c, {'id': 'a'*32})
    await c.standby_reminder_task
    request.assert_awaited_once_with(c, 'reminder', {'mac': c.device_id, 'id': 'a'*32})
    policy = submit.call_args.args[2]
    assert policy['record'] is False and policy['preserveContext'] is True
    assert policy['forcedReply'] == '学习时间到了。' and 'inputText' not in policy
    assert c.monitor_generation == 6
    messages = [json.loads(call.args[0]) for call in c.websocket.send.await_args_list]
    assert messages == [{'type': 'tts', 'state': 'start', 'session_id': 'session'}]
    assert c.client_is_speaking is True


@pytest.mark.asyncio
async def test_connected_idle_reminder_also_starts_output_without_child_stt(monkeypatch):
    from core.handle import petHandle
    profile = {'bound': True, 'allowed': True, 'childId': 'child', 'version': '1:2:3',
               'monitorVersion': 1, 'reminder': {'reply': '休息一下。'}}
    c = connection(pet_settings=profile, last_voice_activity_time=0, client_abort=False)
    monkeypatch.setattr(petHandle.time, 'time', lambda: 10.0)
    monkeypatch.setattr(petHandle.asyncio, 'sleep', AsyncMock())
    monkeypatch.setattr(petHandle, 'request', AsyncMock(return_value=profile))
    def submit(*args):
        assert c.client_is_speaking
        assert json.loads(c.websocket.send.call_args.args[0])['state'] == 'start'
        assert args[2]['record'] is False and 'inputText' not in args[2]
        c.stop_event.set()
    dispatched = Mock(side_effect=submit)
    monkeypatch.setitem(sys.modules, 'core.handle.monitorHandle', SimpleNamespace(chat_with_monitor=object()))
    monkeypatch.setitem(sys.modules, 'core.utils.turn_dispatcher', SimpleNamespace(submit_monitor_turn=dispatched))
    await petHandle.heartbeat(c)
    dispatched.assert_called_once()


@pytest.mark.asyncio
async def test_new_input_during_start_delivery_prevents_reminder_audio(monkeypatch):
    c = connection()
    entered, release = asyncio.Event(), asyncio.Event()
    async def send(payload):
        if json.loads(payload).get('state') == 'start':
            entered.set()
            await release.wait()
    c.websocket.send = AsyncMock(side_effect=send)
    status = {'allowed': True, 'childId': 'child', 'monitorVersion': 1,
              'reminder': {'id': 'a'*32, 'reply': '学习时间到了。'}}
    submit = Mock()
    monkeypatch.setattr(module, 'request', AsyncMock(return_value=status))
    monkeypatch.setitem(sys.modules, 'core.handle.monitorHandle', SimpleNamespace(chat_with_monitor=object()))
    monkeypatch.setitem(sys.modules, 'core.utils.turn_dispatcher', SimpleNamespace(submit_monitor_turn=submit))
    await module.StandbyReminderHandler().handle(c, {'id': 'a'*32})
    task = c.standby_reminder_task
    try:
        await asyncio.wait_for(entered.wait(), .5)
        c.audio_input_generation = 1
    finally:
        release.set()
        await task
    submit.assert_not_called()
    assert c.client_is_speaking is False


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [{}, {'allowed': False}, {'allowed': True, 'reminder': {'id': 'b'*32, 'reply': 'wrong'}}])
async def test_revoked_or_changed_occurrence_never_speaks(monkeypatch, status):
    c = connection()
    monkeypatch.setattr(module, 'request', AsyncMock(return_value=status))
    await module.StandbyReminderHandler().handle(c, {'id': 'a'*32})
    await c.standby_reminder_task
    assert 'rejected' in c.websocket.send.call_args.args[0]
    assert c.monitor_generation == 5


@pytest.mark.asyncio
async def test_malformed_or_busy_messages_cannot_consume_reminders(monkeypatch):
    request = AsyncMock()
    monkeypatch.setattr(module, 'request', request)
    c = connection(client_is_speaking=True)
    handler = module.StandbyReminderHandler()
    await handler.handle(c, {'id': '../../unsafe'})
    await handler.handle(c, {'id': 'a'*32})
    await c.standby_reminder_task
    request.assert_not_awaited()
    assert not c.standby_reminder_busy


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['monitor_generation', 'audio_input_generation', 'pet_input_generation', 'last_voice_activity_time', 'client_have_voice', 'client_is_speaking'])
async def test_slow_reminder_never_overwrites_new_user_activity(monkeypatch, change):
    c = connection(client_abort=True)
    started, release = asyncio.Event(), asyncio.Event()
    async def deferred(*args):
        started.set()
        await release.wait()
        return {'allowed': True, 'reminder': {'id': 'a'*32, 'reply': 'rest'}}
    request = AsyncMock(side_effect=deferred)
    monkeypatch.setattr(module, 'request', request)
    handler = module.StandbyReminderHandler()
    await handler.handle(c, {'id': 'a'*32})
    task = c.standby_reminder_task
    await asyncio.wait_for(started.wait(), .5)  # The receiver is free while manager is slow.
    await handler.handle(c, {'id': 'b'*32})
    assert c.standby_reminder_task is task
    setattr(c, change, getattr(c, change, 0) + 1)
    release.set()
    await task
    assert c.client_abort is True
    assert c.monitor_generation == (6 if change == 'monitor_generation' else 5)
    assert '"id": "' + 'a'*32 + '"' in c.websocket.send.call_args.args[0]
    assert c.standby_reminder_task is None
    assert request.await_count == 1


@pytest.mark.asyncio
async def test_disconnect_cancels_pending_reminder_without_speech(monkeypatch):
    from core.utils import connection_cleanup
    c = connection(logger=Mock(), clear_queues=AsyncMock(), executor=None)
    c.websocket.close = AsyncMock()
    monkeypatch.setattr(connection_cleanup, 'diagnostic', Mock())
    request = AsyncMock(side_effect=lambda *args: None)
    entered = asyncio.Event()
    async def pending(*args):
        entered.set()
        await asyncio.Future()
    request.side_effect = pending
    monkeypatch.setattr(module, 'request', request)
    await module.StandbyReminderHandler().handle(c, {'id': 'a'*32})
    task = c.standby_reminder_task
    await entered.wait()
    await connection_cleanup.close_connection(c)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not c.standby_reminder_busy and c.standby_reminder_task is None
    c.websocket.send.assert_not_awaited()


@pytest.mark.asyncio
async def test_backpressured_rejection_cannot_hold_the_connection_busy_forever(monkeypatch):
    c = connection(client_have_voice=True)
    cancelled = asyncio.Event()
    async def blocked(*args):
        try: await asyncio.Future()
        finally: cancelled.set()
    c.websocket.send = blocked
    monkeypatch.setattr(module, 'REJECTION_SEND_TIMEOUT', .01)
    await module.StandbyReminderHandler().handle(c, {'id': 'a'*32})
    task = c.standby_reminder_task
    await asyncio.wait_for(task, .5)
    assert cancelled.is_set() and not c.standby_reminder_busy and c.standby_reminder_task is None
