"""Synthetic camera contracts: no capture, pictures, model or service calls."""
import asyncio
import json
import logging
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from core.api import vision_handler as vision
from core.handle import deviceVoiceHandle as device
from core.providers.tools.device_mcp.mcp_client import MCPClient


async def camera_connection():
    client=MCPClient()
    await client.add_tool({'name':'self.camera.take_photo','description':'fixture','inputSchema':{}})
    await client.set_ready(True)
    return SimpleNamespace(mcp_client=client,client_abort=False,monitor_generation=1,
        stop_event=threading.Event(),device_id='fixture-device',session_id='fixture-session',config={})


def handler(protected=False):
    h=object.__new__(vision.VisionHandler)
    h.config={'monitor_protected':protected,'selected_module':{'VLLM':'fixture'},
              'VLLM':{'fixture':{'type':'fixture'}}}
    h.logger=MagicMock();h._vision_slots=asyncio.Semaphore(2)
    h._verify_auth_token=lambda request:(True,'fixture-device')
    return h


@pytest.mark.asyncio
async def test_preview_intent_survives_missing_capability_without_cloud_fallback():
    c=await camera_connection();p={'inputText':'打开摄像头','deviceAction':{'kind':'CAMERA'}}
    assert device.local_camera_preview_requested(c,p)
    assert not device.supports_local_camera_preview(c)
    with patch.object(device,'camera_authorized',AsyncMock(return_value=True)),patch.object(device,'call_mcp_tool',AsyncMock()) as call:
        with pytest.raises(device.DeviceCommandError) as failed:
            await device.execute_device_action(c,p,1)
    assert failed.value.code=='TOOL_UNAVAILABLE'
    assert len(failed.value.request_id)==32
    call.assert_not_awaited()
    assert not hasattr(c,'voice_camera_permission')


@pytest.mark.asyncio
async def test_firmware_capture_failure_is_not_reported_as_model_failure(caplog):
    c=await camera_connection();p={'inputText':'看看前面是什么','deviceAction':{'kind':'CAMERA'}}
    with caplog.at_level(logging.INFO,logger=device.__name__),patch.object(device,'camera_authorized',AsyncMock(return_value=True)),patch.object(device,'call_mcp_tool',AsyncMock(side_effect=RuntimeError('Failed to capture photo PRIVATE-RAW'))) as call:
        with pytest.raises(device.DeviceCommandError) as failed:
            await device.execute_device_action(c,p,1)
    assert failed.value.code=='CAPTURE_FAILED'
    assert c.voice_camera_permission is None
    assert 'PRIVATE-RAW' not in str(failed.value) and 'PRIVATE-RAW' not in caplog.text
    assert 'CAPTURE_FAILED' in caplog.text and 'fixture-device' not in caplog.text
    call.assert_awaited_once()


@pytest.mark.asyncio
async def test_capture_timeout_keeps_a_specific_classification():
    c=await camera_connection()
    with patch.object(device,'camera_authorized',AsyncMock(return_value=True)),patch.object(device,'call_mcp_tool',AsyncMock(side_effect=TimeoutError('PRIVATE'))):
        with pytest.raises(device.DeviceCommandError) as failed:
            await device.execute_device_action(c,{'deviceAction':{'kind':'CAMERA'}},1)
    assert failed.value.code=='TIMEOUT' and c.voice_camera_permission is None


@pytest.mark.asyncio
async def test_permission_denial_and_unverifiable_permission_remain_distinct():
    c=await camera_connection();p={'childId':'fixture-child','version':'v','petStandalone':True}
    with patch('core.handle.petHandle.request',AsyncMock(return_value={'bound':True,'allowed':False})):
        assert not await device.camera_authorized(c,p)
        assert p['_cameraAuthorizationReason']=='PERMISSION_DENIED'
    with patch('core.handle.petHandle.request',AsyncMock(side_effect=RuntimeError('PRIVATE'))):
        assert not await device.camera_authorized(c,p)
        assert p['_cameraAuthorizationReason']=='PERMISSION_UNVERIFIED'


@pytest.mark.asyncio
async def test_tool_not_ready_never_dispatches_capture():
    c=await camera_connection();await c.mcp_client.set_ready(False)
    with patch.object(device,'camera_authorized',AsyncMock(return_value=True)),patch.object(device,'call_mcp_tool',AsyncMock()) as call:
        with pytest.raises(device.DeviceCommandError) as failed:
            await device.execute_device_action(c,{'deviceAction':{'kind':'CAMERA'}},1)
    assert failed.value.code=='TOOL_NOT_READY'
    call.assert_not_awaited()


@pytest.mark.parametrize('data',[b'',b'\xff\xd8\xff',b'\x89PNG\r\n\x1a\n',b'not-an-image'])
def test_empty_magic_only_and_invalid_bytes_are_not_valid_frames(data):
    assert not vision.valid_capture_image(data)


@pytest.mark.asyncio
async def test_bad_frame_never_constructs_or_calls_visual_model():
    h=handler();request=SimpleNamespace(headers={'Device-Id':'fixture-device'})
    with patch.object(vision,'read_vision_payload',AsyncMock(return_value=('synthetic question',b'\xff\xd8\xff'))),patch.object(vision,'create_instance') as create:
        response=await h.handle_post(request)
    assert response.status==400
    body=json.loads(response.text)
    assert body['success'] is False and body['code']=='CAPTURE_FAILED'
    assert len(body['requestId'])==32
    create.assert_not_called()
    assert h._vision_slots._value==2


@pytest.mark.asyncio
async def test_superseded_permission_before_model_never_constructs_visual_provider():
    c=await camera_connection()
    c.voice_camera_permission={'expires':time.monotonic()+30,'generation':1,'consumed':True,'requestId':'a'*32}
    h=handler(True);h._authorize_child_capture=AsyncMock(return_value=c)
    async def payload(request):
        c.monitor_generation=2
        return 'synthetic question',b'synthetic bytes without image'
    with patch.object(vision,'read_vision_payload',payload),patch.object(vision,'valid_capture_image',return_value=True),patch.object(vision,'create_instance') as create:
        response=await h.handle_post(SimpleNamespace(headers={'Device-Id':'fixture-device'}))
    assert response.status==403
    assert json.loads(response.text)['code']=='PERMISSION_DENIED'
    create.assert_not_called()


@pytest.mark.asyncio
async def test_revoked_permission_after_model_does_not_release_visual_result():
    c=await camera_connection()
    permission=c.voice_camera_permission={'expires':time.monotonic()+30,'generation':1,'consumed':True,'requestId':'b'*32}
    h=handler(True);h._authorize_child_capture=AsyncMock(return_value=c)
    def generated(question,image):
        c.voice_camera_permission=None
        return 'PRIVATE-VISUAL-RESULT'
    model=SimpleNamespace(response=generated)
    with patch.object(vision,'read_vision_payload',AsyncMock(return_value=('fixture',b'synthetic bytes'))),patch.object(vision,'valid_capture_image',return_value=True),patch.object(vision,'camera_authorized',AsyncMock(return_value=True)),patch.object(vision,'create_instance',return_value=model):
        response=await h.handle_post(SimpleNamespace(headers={'Device-Id':'fixture-device'}))
    assert response.status==403
    assert 'PRIVATE-VISUAL-RESULT' not in response.text
    assert permission['consumed'] is True
