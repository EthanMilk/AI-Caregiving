import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp import web
from core.utils.device_control import DeviceControl
from core.providers.tools.device_mcp.mcp_client import MCPClient

MAC='30:ed:a0:2b:76:d0'

def request(method='GET',token='Bearer server-test',body=None):
    return SimpleNamespace(method=method,headers={'Authorization':token},match_info={'mac':MAC},read=AsyncMock(return_value=json.dumps(body).encode()))

def connected(control):
    client=MCPClient();client.ready=True
    conn=SimpleNamespace(device_id=MAC,session_id='session',stop_event=threading.Event(),features={'mcp':True},mcp_client=client,websocket=SimpleNamespace(send=AsyncMock()))
    control.register(conn)
    return conn

@pytest.mark.asyncio
async def test_browser_or_missing_server_credentials_cannot_enumerate_devices():
    control=DeviceControl({'manager-api':{'secret':'server-test'}})
    for token in ['', 'Bearer user-token', 'Bearer 不是密钥']:
        with pytest.raises(web.HTTPUnauthorized):await control.handle(request(token=token))

@pytest.mark.asyncio
async def test_admin_tool_discovery_does_not_put_user_only_tools_into_model_cache():
    control=DeviceControl({'manager-api':{'secret':'server-test'}});conn=connected(control)
    async def send(value):
        msg=json.loads(value)['payload']
        assert msg['params']['withUserTools'] is True
        await conn.mcp_client.resolve_call_result(msg['id'],{'tools':[{'name':'self.reboot','inputSchema':{}}]})
    conn.websocket.send.side_effect=send
    response=await control.handle(request())
    assert json.loads(response.body)['tools'][0]['name']=='self.reboot'
    assert not conn.mcp_client.tools and not conn.mcp_client.call_results

@pytest.mark.asyncio
async def test_call_matches_advertised_original_name_and_preserves_false_result():
    control=DeviceControl({'manager-api':{'secret':'server-test'}});conn=connected(control)
    ids=[]
    async def send(value):
        msg=json.loads(value)['payload'];ids.append(msg['id'])
        result={'tools':[{'name':'self.screen.get_info'}]} if msg['method']=='tools/list' else {'content':[{'type':'text','text':'false'}]}
        await conn.mcp_client.resolve_call_result(msg['id'],result)
    conn.websocket.send.side_effect=send
    response=await control.handle(request('POST',body={'name':'self.screen.get_info','arguments':{}}))
    assert json.loads(response.body)['result'] is False
    assert ids==[3,4] and not conn.mcp_client.call_results

@pytest.mark.asyncio
async def test_non_advertised_tool_and_offline_device_are_rejected():
    control=DeviceControl({'manager-api':{'secret':'server-test'}})
    with pytest.raises(web.HTTPNotFound):await control.handle(request())
    conn=connected(control);control.rpc=AsyncMock(return_value={'tools':[]})
    with pytest.raises(web.HTTPBadRequest):await control.handle(request('POST',body={'name':'self.reboot'}))
    assert control.rpc.await_count==1

def test_old_disconnect_cannot_unregister_a_reconnected_device():
    control=DeviceControl({});old=connected(control);new=connected(control)
    control.unregister(old)
    assert control.connection(MAC) is new


@pytest.mark.asyncio
async def test_reconnect_during_tool_discovery_cannot_execute_an_old_queued_write():
    control=DeviceControl({'manager-api':{'secret':'server-test'}});old=connected(control)
    async def send(value):
        payload=json.loads(value)['payload']
        assert payload['method']=='tools/list','old connection received a write after replacement'
        connected(control)
        await old.mcp_client.resolve_call_result(payload['id'],{'tools':[{'name':'self.reboot'}]})
    old.websocket.send.side_effect=send
    with pytest.raises(web.HTTPConflict):
        await control.handle(request('POST',body={'name':'self.reboot','arguments':{}}))
    assert old.websocket.send.await_count==1 and not old.mcp_client.call_results


@pytest.mark.asyncio
async def test_repeated_reconnect_retires_old_sessions_and_keeps_one_registry_owner():
    control=DeviceControl({});old=connected(control)
    for _ in range(100):
        old.close=AsyncMock()
        new=connected(control)
        assert old.stop_event.is_set() and old.client_abort
        assert control.connection(MAC) is new
        await asyncio.gather(*control.retiring_tasks)
        await asyncio.sleep(0)
        old.close.assert_awaited_once()
        assert not control.retiring_tasks and len(control.connections)==1
        control.unregister(old)
        assert control.connection(MAC) is new
        old=new


@pytest.mark.asyncio
async def test_manager_rpc_deadline_also_covers_a_blocked_send(monkeypatch):
    control = DeviceControl({})
    conn = connected(control)
    cancelled = asyncio.Event()
    async def blocked(*args):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    conn.websocket.send = blocked
    actual_wait_for = asyncio.wait_for
    async def short_deadline(awaitable, timeout):
        return await actual_wait_for(awaitable, min(timeout, .01))
    monkeypatch.setattr('core.utils.device_control.asyncio.wait_for', short_deadline)
    with pytest.raises(web.HTTPGatewayTimeout):
        await actual_wait_for(control.rpc(conn, 'tools/call', {'name': 'self.test'}), .15)
    assert cancelled.is_set() and not conn.mcp_client.call_results
