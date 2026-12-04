import asyncio
import threading
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from core.handle.deviceVoiceHandle import execute_device_action, DeviceCommandError, supports_display_brightness, DISPLAY_BRIGHTNESS_TOOL
from core.providers.tools.device_mcp.mcp_client import MCPClient
from core.api.vision_handler import VisionHandler
from core.handle.deviceVoiceHandle import local_stop
from core.utils.device_control_context import take_setting_context


def test_natural_standby_commands_work_during_manager_outage_without_guessing_negation():
    for text in ['你关机吧','请你先待机吧','元仔，请关机','我想结束陪伴']:
        assert local_stop(text)
    for text in ['你不要关机','你关机的时候会怎样','他说关机吧','关机是什么意思']:
        assert not local_stop(text)


async def connection():
    client = MCPClient()
    for name in ['self.get_device_status','self.audio_speaker.set_volume','self.screen.set_brightness','self.camera.take_photo']:
        await client.add_tool({'name':name,'description':'test','inputSchema':{}})
    await client.set_ready(True)
    return SimpleNamespace(mcp_client=client,client_abort=False,monitor_generation=1,stop_event=threading.Event(),device_id='30:ed:a0:2b:76:d0',session_id='session',config={})


@pytest.mark.asyncio
@pytest.mark.parametrize('direction,tool,label', [
    ('FORWARD','self.chassis.go_forward','前进'),
    ('BACKWARD','self.chassis.go_back','后退'),
    ('LEFT','self.chassis.turn_left','左转'),
    ('RIGHT','self.chassis.turn_right','右转'),
])
async def test_explicit_chassis_motion_dispatches_exactly_one_live_tool(direction,tool,label):
    conn=await connection()
    await conn.mcp_client.add_tool({'name':tool,'description':'test','inputSchema':{}})
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,return_value='true') as call:
        reply=await execute_device_action(conn,{'deviceAction':{'kind':'CHASSIS_MOVE','direction':direction}},1)
        assert label in reply and '指令已发送' in reply
        call.assert_awaited_once()
        assert call.call_args.args[2]==tool.replace('.','_') and call.call_args.args[3]=={}


@pytest.mark.asyncio
async def test_chassis_motion_rejects_unknown_directions_missing_tools_and_negative_acks():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        for direction in ('DANCE','self.reboot',None,{}):
            with pytest.raises(DeviceCommandError):
                await execute_device_action(conn,{'deviceAction':{'kind':'CHASSIS_MOVE','direction':direction}},1)
        with pytest.raises(DeviceCommandError,match='没有提供'):
            await execute_device_action(conn,{'deviceAction':{'kind':'CHASSIS_MOVE','direction':'FORWARD'}},1)
        call.assert_not_called()
    await conn.mcp_client.add_tool({'name':'self.chassis.go_forward','description':'test','inputSchema':{}})
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,return_value='false') as call:
        with pytest.raises(DeviceCommandError,match='没有确认'):
            await execute_device_action(conn,{'deviceAction':{'kind':'CHASSIS_MOVE','direction':'FORWARD'}},1)
        call.assert_awaited_once()


@pytest.mark.asyncio
async def test_otto_commands_speak_only_after_the_live_tool_confirms():
    from core.handle.deviceVoiceHandle import OTTO_ANIMATION_IDS
    conn=await connection()
    for name in ['self.screen.play_animation','self.screen.reset_animation']:
        await conn.mcp_client.add_tool({'name':name,'description':'test','inputSchema':{}})
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,return_value='true') as call:
        for animation in OTTO_ANIMATION_IDS:
            assert await execute_device_action(conn,{'deviceAction':{'kind':'ANIMATION','animation':animation}},1)=='表情已切换。'
            assert call.call_args.args[3]=={'animation':animation}
        assert call.await_count==42
        assert await execute_device_action(conn,{'deviceAction':{'kind':'ANIMATION_RESET'}},1)=='已恢复默认表情。'
        assert call.call_args.args[3]=={}
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        for invalid in ('../unknown',None,{},[]):
            with pytest.raises(DeviceCommandError):
                await execute_device_action(conn,{'deviceAction':{'kind':'ANIMATION','animation':invalid}},1)
        call.assert_not_called()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,return_value='false'):
        with pytest.raises(DeviceCommandError):
            await execute_device_action(conn,{'deviceAction':{'kind':'ANIMATION','animation':'happy'}},1)


@pytest.mark.asyncio
async def test_relative_volume_reads_actual_status_and_verifies_the_write():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        call.side_effect=['{"audio_speaker":{"volume":40}}','true','{"audio_speaker":{"volume":50}}']
        reply=await execute_device_action(conn,{'deviceAction':{'kind':'VOLUME_DELTA','delta':10}},1)
        assert '50' in reply
        assert call.call_args_list[1].args[3]=={'volume':50}
        assert call.await_count==3


@pytest.mark.asyncio
async def test_failed_write_never_reports_success():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,side_effect=['{"screen":{"brightness":40}}','false']):
        with pytest.raises(DeviceCommandError):await execute_device_action(conn,{'deviceAction':{'kind':'BRIGHTNESS','value':50}},1)
    assert take_setting_context(conn, '调到70') is None


@pytest.mark.asyncio
async def test_only_a_successful_readback_creates_a_single_use_setting_context():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,
               return_value='{"audio_speaker":{"volume":80}}'):
        assert await execute_device_action(conn,{'deviceAction':{'kind':'VOLUME_READ'}},1)=='当前音量是百分之80。'
    assert take_setting_context(conn, '调到百分之百。') == 'VOLUME'
    assert take_setting_context(conn, '调到70') is None


@pytest.mark.asyncio
@pytest.mark.parametrize('group,field,kind', [('audio_speaker','volume','VOLUME'),('screen','brightness','BRIGHTNESS')])
async def test_selecting_a_setting_reads_the_real_value_and_asks_for_a_target_without_writing(group,field,kind):
    import json
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,
               return_value=json.dumps({group:{field:80}})) as call:
        reply=await execute_device_action(conn,{'deviceAction':{'kind':kind+'_READ','askValue':True}},1)
    assert '80' in reply and reply.endswith('你想调到多少？')
    assert call.await_count==1 and call.call_args.args[2]=='self_get_device_status'
    assert take_setting_context(conn, '调到百分之六十')==kind


@pytest.mark.asyncio
async def test_verified_prompt_accepts_a_bare_value_in_the_next_turn():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,
               return_value='{"audio_speaker":{"volume":80}}'):
        await execute_device_action(conn,{'deviceAction':{'kind':'VOLUME_READ','askValue':True}},1)
    assert take_setting_context(conn, '六十')=={'kind':'VOLUME','valueRequested':True}


@pytest.mark.asyncio
async def test_brightness_waits_for_firmware_fade_without_repeating_write():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        call.side_effect=['{"screen":{"brightness":75}}','true','{"screen":{"brightness":72}}','{"screen":{"brightness":60}}']
        reply=await execute_device_action(conn,{'deviceAction':{'kind':'BRIGHTNESS','value':60}},1)
        assert '60' in reply
        assert sum(item.args[2]=='self_screen_set_brightness' for item in call.call_args_list)==1
        assert call.await_count==4


@pytest.mark.asyncio
async def test_display_dimmer_uses_advertised_tool_and_actual_readback():
    conn=await connection()
    await conn.mcp_client.add_tool({'name':DISPLAY_BRIGHTNESS_TOOL,'description':'display dimming','inputSchema':{}})
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        call.side_effect=['{"screen":{"brightness":75,"brightness_mode":"display-v1"}}','true',
                          '{"screen":{"brightness":40}}','{"screen":{"brightness":20}}']
        reply=await execute_device_action(conn,{'deviceAction':{'kind':'BRIGHTNESS','value':20}},1)
        assert reply=='屏幕显示亮度已调到百分之20。'
        assert call.call_args_list[1].args[2]=='self_screen_set_display_brightness'
        assert call.call_args_list[1].args[3]=={'brightness':20}
        assert call.await_count==4


@pytest.mark.asyncio
async def test_display_dimmer_capability_cannot_be_inferred_from_a_name_alone():
    conn=await connection()
    assert not supports_display_brightness(conn)
    conn.mcp_client.name_mapping['missing']=DISPLAY_BRIGHTNESS_TOOL
    assert not supports_display_brightness(conn)
    conn.mcp_client.tools['missing']={}
    assert supports_display_brightness(conn)
    conn.mcp_client=None
    assert not supports_display_brightness(conn)


@pytest.mark.asyncio
async def test_readback_that_never_converges_still_fails_honestly():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        call.side_effect=['{"screen":{"brightness":75}}','true']+['{"screen":{"brightness":75}}']*6
        with pytest.raises(DeviceCommandError,match='一致'):
            await execute_device_action(conn,{'deviceAction':{'kind':'BRIGHTNESS','value':60}},1)
        assert call.await_count==8


@pytest.mark.asyncio
async def test_camera_requires_live_policy_and_permission_is_cleared():
    conn=await connection();policy={'version':4,'deviceAction':{'kind':'CAMERA'}}
    with patch('core.handle.deviceVoiceHandle.camera_authorized',new_callable=AsyncMock,return_value=False),patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        with pytest.raises(DeviceCommandError):await execute_device_action(conn,policy,1)
        call.assert_not_called()
    async def capture(*args,**kwargs):
        assert conn.voice_camera_permission['generation']==1
        return '{"success":true,"response":"前面有一本书。"}'
    with patch('core.handle.deviceVoiceHandle.camera_authorized',new_callable=AsyncMock,return_value=True),patch('core.handle.deviceVoiceHandle.call_mcp_tool',side_effect=capture):
        assert '一本书' in await execute_device_action(conn,policy,1)
        assert conn.voice_camera_permission is None


async def preview_connection():
    conn = await connection()
    for name in ('self.camera.open_preview', 'self.camera.get_preview_status'):
        await conn.mcp_client.add_tool({'name': name, 'description': 'test', 'inputSchema': {}})
    return conn


def preview_complete(request_id=7):
    return {'requestId': request_id, 'state': 'succeeded', 'powerGateOff': True,
            'xclkDriveState': 'gpio_output_disabled', 'previewResult': 'submitted',
            'displayPreview': {'active': True, 'lcdReady': True, 'brightness': 75,
                               'revision': 4, 'presentedRevision': 4}}


@pytest.mark.asyncio
async def test_spoken_open_camera_waits_for_local_screen_without_vision_upload():
    conn = await preview_connection()
    policy = {'inputText': '打开摄像头', 'deviceAction': {'kind': 'CAMERA'}}
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=True)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock(
                side_effect=[{'requestId': 7}, {'requestId': 7, 'state': 'running'}, preview_complete()])) as call:
        assert '画面已显示' in await execute_device_action(conn, policy, 1)
        names = [conn.mcp_client.name_mapping[c.args[2]] for c in call.await_args_list]
        assert names == ['self.camera.open_preview', 'self.camera.get_preview_status',
                         'self.camera.get_preview_status']
        assert not hasattr(conn, 'voice_camera_permission')


@pytest.mark.asyncio
async def test_local_camera_preserves_live_authorization_and_rejects_changed_request():
    conn = await preview_connection()
    policy = {'inputText': '打开摄像头', 'deviceAction': {'kind': 'CAMERA'}}
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=False)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock()) as call:
        with pytest.raises(DeviceCommandError):
            await execute_device_action(conn, policy, 1)
        call.assert_not_called()
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=True)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock(
                side_effect=[{'requestId': 7}, preview_complete(8)])) as call:
        with pytest.raises(DeviceCommandError, match='任务状态已变化'):
            await execute_device_action(conn, policy, 1)
        assert call.await_count == 2


@pytest.mark.asyncio
async def test_local_camera_does_not_claim_success_before_lcd_completion():
    conn = await preview_connection()
    policy = {'inputText': '打开摄像头', 'deviceAction': {'kind': 'CAMERA'}}
    status = preview_complete()
    status['displayPreview']['presentedRevision'] = 3
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=True)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock(
                side_effect=[{'requestId': 7}, status])) as call, \
            patch('core.handle.deviceVoiceHandle.time', SimpleNamespace(
                monotonic=MagicMock(side_effect=[0, 0, 20]))), \
            patch('core.handle.deviceVoiceHandle.asyncio.sleep', AsyncMock()):
        with pytest.raises(DeviceCommandError, match='屏幕预览完成'):
            await execute_device_action(conn, policy, 1)
        assert call.await_count == 2


@pytest.mark.asyncio
async def test_visual_question_keeps_existing_vision_behavior_on_preview_capable_device():
    conn = await preview_connection()
    policy = {'inputText': '看看镜头前是什么', 'deviceAction': {'kind': 'CAMERA'}}
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=True)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock(
                return_value={'success': True, 'response': '前面有一本书。'})) as call:
        assert '一本书' in await execute_device_action(conn, policy, 1)
        assert conn.mcp_client.name_mapping[call.call_args.args[2]] == 'self.camera.take_photo'


@pytest.mark.asyncio
async def test_open_camera_uses_native_live_stream_and_waits_for_first_displayed_frame():
    conn = await preview_connection()
    await conn.mcp_client.add_tool({'name': 'self.camera.start_live_preview', 'description': 'live', 'inputSchema': {}})
    await conn.mcp_client.add_tool({'name': 'self.camera.renew_live_preview', 'description': 'lease', 'inputSchema': {}})
    policy = {'inputText': '打开摄像头', 'deviceAction': {'kind': 'CAMERA'}}
    ready = preview_complete()
    ready.update(state='running', previewMode='live', liveActive=True, liveFrames=1,
                 liveLimitSeconds=0, liveContinuous=True, powerGateOff=False, xclkDriveState='peripheral_controlled')
    pending = dict(ready, liveFrames=0)
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=True)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock(
                side_effect=[{'requestId': 7}, pending, ready])) as call, \
            patch('core.handle.deviceVoiceHandle.start_camera_lease') as lease:
        assert '摄像头已开启' in await execute_device_action(conn, policy, 1)
        names = [conn.mcp_client.name_mapping[c.args[2]] for c in call.await_args_list]
        assert names == ['self.camera.start_live_preview', 'self.camera.get_preview_status',
                         'self.camera.get_preview_status']
        assert call.await_args_list[0].args[3] == {'seconds': 0}
        assert not hasattr(conn, 'voice_camera_permission')
        lease.assert_called_once_with(conn, policy, 7)
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=False)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock()) as call:
        with pytest.raises(DeviceCommandError):
            await execute_device_action(conn, policy, 1)
        call.assert_not_awaited()


@pytest.mark.asyncio
async def test_explicit_live_preview_is_not_replaced_with_a_photo_or_cloud_vision():
    conn = await preview_connection()
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=True)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock()) as call:
        with pytest.raises(DeviceCommandError, match='连续摄像头预览'):
            await execute_device_action(conn, {'inputText': '实时打开摄像头',
                'deviceAction': {'kind': 'CAMERA'}}, 1)
        call.assert_not_awaited()


@pytest.mark.asyncio
async def test_timed_preview_is_not_acknowledged_as_continuous_camera_operation():
    conn = await preview_connection()
    await conn.mcp_client.add_tool({'name': 'self.camera.start_live_preview', 'description': 'live', 'inputSchema': {}})
    await conn.mcp_client.add_tool({'name': 'self.camera.renew_live_preview', 'description': 'lease', 'inputSchema': {}})
    timed = dict(preview_complete(), state='running', previewMode='live', liveActive=True,
                 liveFrames=1, liveLimitSeconds=15, liveContinuous=False)
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=True)), \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock(
                side_effect=[{'requestId': 7}, timed])) as call, \
            patch('core.handle.deviceVoiceHandle.time', SimpleNamespace(
                monotonic=MagicMock(side_effect=[0, 0, 20]))), \
            patch('core.handle.deviceVoiceHandle.asyncio.sleep', AsyncMock()):
        with pytest.raises(DeviceCommandError, match='屏幕预览完成'):
            await execute_device_action(conn, {'inputText': '打开摄像头', 'deviceAction': {'kind': 'CAMERA'}}, 1)
        assert call.await_args_list[0].args[3] == {'seconds': 0}


@pytest.mark.asyncio
async def test_camera_stop_needs_no_cloud_permission_and_waits_for_power_and_display_off():
    conn = await preview_connection()
    await conn.mcp_client.add_tool({'name': 'self.camera.stop_live_preview', 'description': 'stop', 'inputSchema': {}})
    running = dict(preview_complete(), state='running', liveActive=True, powerGateOff=False)
    stopped = dict(preview_complete(), state='stopped', liveActive=False,
                   displayPreview={'active': False})
    with patch('core.handle.deviceVoiceHandle.camera_authorized', AsyncMock(return_value=False)) as auth, \
            patch('core.handle.deviceVoiceHandle.call_mcp_tool', AsyncMock(
                side_effect=[True, running, stopped])) as call:
        assert '已关闭' in await execute_device_action(conn, {'deviceAction': {'kind': 'CAMERA_STOP'}}, 1)
        auth.assert_not_awaited()
        assert call.await_count == 3
        assert conn.mcp_client.name_mapping[call.await_args_list[0].args[2]] == 'self.camera.stop_live_preview'


@pytest.mark.asyncio
async def test_standalone_camera_rejects_another_child_and_stale_policy():
    from core.handle.deviceVoiceHandle import camera_authorized

    conn = await connection()
    conn.config = {'manager-api': {}}
    conn.device_id, conn.session_id = 'device', 'session'
    policy = {'childId': 'old-child', 'version': '1:2:3', 'petStandalone': True}
    latest = {'bound': True, 'allowed': True, 'cameraAllowed': True,
              'childId': 'new-child', 'version': '1:2:3', 'standalone': True}
    with patch('core.handle.petHandle.request', new_callable=AsyncMock, return_value=latest):
        assert not await camera_authorized(conn, policy)
        latest['childId'] = 'old-child'
        latest['version'] = '2:2:3'
        assert not await camera_authorized(conn, policy)
        latest['version'] = '1:2:3'
        assert await camera_authorized(conn, policy)


@pytest.mark.asyncio
async def test_abort_prevents_a_queued_write():
    conn=await connection()
    async def read(*args,**kwargs):
        conn.monitor_generation=2
        return '{"audio_speaker":{"volume":40}}'
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,side_effect=read) as call:
        with pytest.raises(asyncio.CancelledError):await execute_device_action(conn,{'deviceAction':{'kind':'VOLUME','value':50}},1)
        assert call.await_count==1


@pytest.mark.asyncio
async def test_abort_while_waiting_for_mcp_ready_cannot_dispatch_old_hardware_action():
    conn=await connection()
    await conn.mcp_client.add_tool({'name':'self.screen.set_theme','description':'test','inputSchema':{}})
    async def ready():conn.monitor_generation+=1;return True
    conn.mcp_client.is_ready=AsyncMock(side_effect=ready)
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,return_value='true') as call:
        with pytest.raises(asyncio.CancelledError):
            await execute_device_action(conn,{'deviceAction':{'kind':'THEME','theme':'dark'}},1)
        call.assert_not_awaited()


@pytest.mark.asyncio
async def test_old_status_read_finishing_after_abort_cannot_confirm_a_current_command():
    conn=await connection()
    async def read(*args,**kwargs):
        conn.monitor_generation+=1
        return '{"audio_speaker":{"volume":40}}'
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock,side_effect=read):
        with pytest.raises(asyncio.CancelledError):
            await execute_device_action(conn,{'deviceAction':{'kind':'VOLUME_READ'}},1)


@pytest.mark.asyncio
async def test_privileged_or_unknown_commands_are_not_dispatchable():
    conn=await connection()
    with patch('core.handle.deviceVoiceHandle.call_mcp_tool',new_callable=AsyncMock) as call:
        with pytest.raises(DeviceCommandError):await execute_device_action(conn,{'deviceAction':{'kind':'FIRMWARE_UPGRADE'}},1)
        call.assert_not_called()


@pytest.mark.asyncio
async def test_protected_camera_permission_is_single_use_and_policy_bound():
    conn=await connection();conn.voice_camera_permission={'expires':time.monotonic()+20,'generation':1,'version':4,'consumed':False}
    handler=object.__new__(VisionHandler);handler.device_control=SimpleNamespace(connection=lambda mac:conn)
    with patch('core.api.vision_handler.camera_authorized',new_callable=AsyncMock,return_value=True):
        await handler._authorize_child_capture(conn.device_id)
        with pytest.raises(PermissionError):await handler._authorize_child_capture(conn.device_id)
    conn.voice_camera_permission={'expires':time.monotonic()-1,'generation':1,'version':4}
    with pytest.raises(PermissionError):await handler._authorize_child_capture(conn.device_id)
    conn.voice_camera_permission={'expires':time.monotonic()+20,'generation':2,'version':4}
    with pytest.raises(PermissionError):await handler._authorize_child_capture(conn.device_id)


def test_test_client_header_does_not_bypass_camera_authentication():
    handler=object.__new__(VisionHandler);handler.auth=MagicMock()
    request=SimpleNamespace(headers={'Client-Id':'web_test_client','Device-Id':'arbitrary-device'})
    assert handler._verify_auth_token(request)==(False,None)
    handler.auth.verify_token.assert_not_called()
