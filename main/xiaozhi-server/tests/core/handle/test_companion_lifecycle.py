import asyncio
import json
import queue
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from core.handle.monitorHandle import prepare_monitor_turn
from core.handle.petHandle import standalone_policy
from core.handle.deviceVoiceHandle import start_camera_lease, stop_camera_preview
from core.providers.tools.device_mcp.mcp_client import MCPClient
from core.utils.assistant_expression import send_expression
from core.utils.companion_emergency import fallback


def connection():
    return SimpleNamespace(read_config_from_api=True, config={'manager-api': {'url':'http://manager','secret':'test'}},
        device_id='02:00:00:00:00:81', session_id='session', monitor_generation=1, client_abort=False,
        stop_event=threading.Event(), websocket=SimpleNamespace(send=AsyncMock()), logger=MagicMock())


@pytest.mark.asyncio
async def test_wake_disclosure_is_visible_and_does_not_replace_the_first_question():
    conn=connection();wake=MagicMock();question=MagicMock()
    wake.json.return_value={'code':0,'data':{'protected':True,'record':False,'silent':True,
        'childId':'child','version':4,'displayNotice':'聊天会记录，家长能看摘要。'}}
    question.json.return_value={'code':0,'data':{'protected':True,'record':True,'childId':'child','version':4}}
    with patch('httpx.AsyncClient') as client:
        client.return_value.__aenter__.return_value.post=AsyncMock(side_effect=[wake,question,question])
        assert (await prepare_monitor_turn(conn,'元仔',source='WAKE'))['silent']
        assert '家长能看摘要' in json.loads(conn.websocket.send.call_args.args[0])['text']
        actual=await prepare_monitor_turn(conn,'月亮为什么会变圆')
        assert actual['record'] and actual['inputText']=='月亮为什么会变圆'
        assert 'disclosure' not in actual
        assert 'disclosure' not in await prepare_monitor_turn(conn,'再讲一点')
        assert conn.websocket.send.await_count==1


def test_education_only_authorization_never_falls_through_to_general_chat():
    conn=connection();conn.pet_settings={'educationOnly':True,'allowed':True}
    reply=standalone_policy(conn,'你好')
    assert reply['protected'] and not reply['record'] and not reply.get('ephemeralChat')


@pytest.mark.asyncio
async def test_manager_outage_keeps_real_help_available_without_claiming_notification():
    conn=connection()
    with patch('httpx.AsyncClient',side_effect=OSError('offline')):
        policy=await prepare_monitor_turn(conn,'我想自杀')
    assert not policy['record'] and '安全' in policy['forcedReply'] and '不能保证' in policy['forcedReply']
    for text in ['我不想死','故事里他说我想死','如果我想自杀怎么办','“我想死”这句台词']:
        assert fallback(text) is None


@pytest.mark.asyncio
async def test_revoked_camera_lease_stops_the_device_without_renewing():
    conn=connection();client=MCPClient();conn.mcp_client=client
    for name in ['self.camera.stop_live_preview','self.camera.renew_live_preview']:
        await client.add_tool({'name':name,'description':'test','inputSchema':{}})
    with patch('core.handle.deviceVoiceHandle.camera_authorized',AsyncMock(return_value=False)), \
         patch('core.handle.deviceVoiceHandle.call_mcp_tool',AsyncMock(return_value=True)) as call:
        start_camera_lease(conn,{'childId':'child','version':4},7)
        task=conn.camera_preview_task;await task
        assert [client.name_mapping[c.args[2]] for c in call.await_args_list]==['self.camera.stop_live_preview']
        assert conn.camera_preview_task is None


@pytest.mark.asyncio
async def test_old_assistant_expression_is_discarded_and_plain_speech_uses_neutral():
    conn=connection();await send_expression(conn,'我在听',0);conn.websocket.send.assert_not_awaited()
    await send_expression(conn,'我在听',1)
    assert json.loads(conn.websocket.send.call_args.args[0])['emotion']=='neutral'


@pytest.mark.asyncio
async def test_lazy_provider_logging_survives_a_cleared_config_cache(monkeypatch):
    import config.logger as logging
    monkeypatch.setattr(logging, '_logger_initialized', True)
    with patch.object(logging.cache_manager, 'get', return_value=None), \
         patch.object(logging, 'load_config', AsyncMock()) as load:
        assert logging.setup_logging() is logging.logger
        load.assert_not_called()
