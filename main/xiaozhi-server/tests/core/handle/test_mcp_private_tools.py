from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from core.providers.tools.device_mcp.mcp_client import MCPClient
from core.providers.tools.device_mcp.mcp_executor import DeviceMCPExecutor
from core.providers.tools.device_mcp import mcp_executor
from core.providers.tools.device_mcp.mcp_handler import handle_mcp_message
from plugins_func.register import Action


def tool(name,audience=None):
    value={'name':name,'description':'test','inputSchema':{'type':'object','properties':{}}}
    if audience is not None:value['annotations']={'audience':audience}
    return value


@pytest.mark.asyncio
async def test_user_only_tools_remain_available_to_business_rpc_but_not_model_dispatch(monkeypatch):
    client=MCPClient()
    await client.add_tool(tool('self.education.show_card',['user']))
    await client.add_tool(tool('self.pet.feed'))
    await client.add_tool(tool('self.pet.set_name',['user']))
    await client.add_tool(tool('self.audio_speaker.set_volume'))
    await client.set_ready(True)
    c=SimpleNamespace(mcp_client=client);executor=DeviceMCPExecutor(c)
    names={x['function']['name'] for x in client.get_available_tools()}
    assert names=={'self_audio_speaker_set_volume'}
    assert client.has_tool('self_pet_feed') and client.has_tool('self_education_show_card')
    assert not executor.has_tool('self_pet_feed') and not executor.has_tool('self_education_show_card')
    call=AsyncMock();monkeypatch.setattr(mcp_executor,'call_mcp_tool',call)
    for name in ('self_pet_feed','self_pet_set_name','self_education_show_card'):
        result=await executor.execute(c,name,{'feed_id':'a'*32,'food':'apple'})
        assert result.action==Action.NOTFOUND
    call.assert_not_awaited()
    call.return_value='{"volume":60}'
    result=await executor.execute(c,'self_audio_speaker_set_volume',{'volume':60})
    assert result.action==Action.REQLLM;call.assert_awaited_once()


@pytest.mark.asyncio
async def test_assistant_audience_and_cache_refresh_preserve_ordinary_tools():
    client=MCPClient()
    await client.add_tool(tool('self.screen.set_theme',['user','assistant']))
    assert len(client.get_available_tools())==1
    await client.add_tool(tool('self.screen.snapshot',['user']))
    assert len(client.get_available_tools())==1
    await client.add_tool(tool('self.screen.set_brightness'))
    assert len(client.get_available_tools())==2
    await client.close();assert client.get_available_tools()==[]


@pytest.mark.asyncio
async def test_actual_tool_handshake_preserves_user_only_audience():
    client=MCPClient();c=SimpleNamespace(func_handler=None)
    await handle_mcp_message(c,client,{'id':2,'result':{'tools':[
        tool('self.education.show_card',['user']),tool('self.audio_speaker.set_volume')
    ]}})
    assert await client.is_ready()
    assert client.tools['self_education_show_card']['annotations']['audience']==['user']
    assert client.has_tool('self_education_show_card')
    assert {x['function']['name'] for x in client.get_available_tools()}=={'self_audio_speaker_set_volume'}
