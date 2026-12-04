import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from core.providers.tools.device_mcp.mcp_client import MCPClient
from core.providers.tools.device_mcp.mcp_handler import call_mcp_tool


async def client():
    value=MCPClient()
    await value.add_tool({'name':'self.test','description':'test','inputSchema':{}})
    await value.set_ready(True)
    return value


@pytest.mark.asyncio
@pytest.mark.parametrize('failure',['arguments','send','cancellation'])
async def test_failed_hardware_rpc_does_not_retain_a_pending_future(failure):
    c=await client();conn=SimpleNamespace(websocket=SimpleNamespace(send=AsyncMock()))
    if failure=='arguments':
        with pytest.raises(ValueError):await call_mcp_tool(conn,c,'self_test','[')
    else:
        error=OSError('network lost') if failure=='send' else asyncio.CancelledError()
        with patch('core.providers.tools.device_mcp.mcp_handler.send_mcp_message',new_callable=AsyncMock,side_effect=error):
            with pytest.raises(type(error)):await call_mcp_tool(conn,c,'self_test',{})
    assert c.call_results=={}


@pytest.mark.asyncio
async def test_repeated_disconnects_wake_hardware_waiters_without_retained_futures():
    for _ in range(60):
        c=await client();sent=asyncio.Event()
        async def send(*args):sent.set()
        conn=SimpleNamespace(features={'mcp':True},websocket=SimpleNamespace(send=AsyncMock(side_effect=send)))
        pending=asyncio.create_task(call_mcp_tool(conn,c,'self_test',{}))
        await asyncio.wait_for(sent.wait(),1)
        await c.close()
        with pytest.raises(ConnectionError,match='MCP_DISCONNECTED'):
            await asyncio.wait_for(pending,1)
        assert not c.call_results and not c.tools
        await c.set_ready(True)
        assert not await c.is_ready()


@pytest.mark.asyncio
async def test_hardware_deadline_includes_a_send_blocked_by_network_backpressure():
    c = await client()
    cancelled = asyncio.Event()
    async def blocked(*args):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.set()
    conn = SimpleNamespace(features={'mcp': True}, websocket=SimpleNamespace(send=blocked))
    # The outer deadline is only a watchdog for the regression itself. The
    # operation must report its own shorter timeout and remove its Future.
    with pytest.raises(TimeoutError, match='工具调用请求超时'):
        await asyncio.wait_for(call_mcp_tool(conn, c, 'self_test', {}, timeout=.01), .15)
    assert cancelled.is_set() and not c.call_results
