"""Only the renderer-stop handoff; no capture, model, service or image."""
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock,patch
import pytest
from core.handle import deviceVoiceHandle as voice
from core.providers.tools.device_mcp.mcp_client import MCPClient


async def fixture(preview=True,stop=True):
    client=MCPClient()
    names=['self.camera.take_photo']
    if preview:names+=['self.camera.open_preview','self.camera.get_preview_status']
    if preview and stop:names+=['self.camera.stop_live_preview']
    for name in names:await client.add_tool({'name':name,'description':'fixture','inputSchema':{}})
    await client.set_ready(True)
    return SimpleNamespace(mcp_client=client,pet_input_generation=4,stop_event=threading.Event())


STOPPED={'state':'stopped','liveActive':False,'powerGateOff':True,
         'xclkDriveState':'gpio_output_disabled','displayPreview':{'active':False}}
ACTIVE={'state':'running','liveActive':True,'powerGateOff':False,
        'xclkDriveState':'peripheral_controlled','displayPreview':{'active':True}}


@pytest.mark.asyncio
async def test_photo_only_is_not_an_active_renderer():
    c=await fixture(preview=False)
    with patch.object(voice,'call_mcp_tool',AsyncMock()) as call:
        assert await voice.release_camera_for_handoff(c)
    call.assert_not_awaited()


@pytest.mark.asyncio
async def test_reconnected_active_preview_stops_before_releasing_renderer():
    c=await fixture()
    with patch.object(voice,'call_mcp_tool',AsyncMock(side_effect=[ACTIVE,True,STOPPED])) as call:
        assert await voice.release_camera_for_handoff(c)
    assert [c.mcp_client.name_mapping[a.args[2]] for a in call.await_args_list]==[
        'self.camera.get_preview_status','self.camera.stop_live_preview','self.camera.get_preview_status']
    assert c.camera_preview_owner_id is None


@pytest.mark.asyncio
async def test_active_preview_without_stop_capability_stays_unconfirmed():
    c=await fixture(stop=False)
    with patch.object(voice,'call_mcp_tool',AsyncMock(return_value=ACTIVE)) as call:
        assert not await voice.release_camera_for_handoff(c)
    call.assert_awaited_once()


@pytest.mark.asyncio
async def test_new_input_does_not_let_old_handoff_stop_its_camera():
    c=await fixture()
    async def newer(*args,**kwargs):
        c.pet_input_generation+=1
        return ACTIVE
    with patch.object(voice,'call_mcp_tool',AsyncMock(side_effect=newer)) as call:
        assert not await voice.release_camera_for_handoff(c)
    call.assert_awaited_once()
