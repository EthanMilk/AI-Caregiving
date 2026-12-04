import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock,MagicMock
import httpx
import pytest
from core.handle import petHandle as pet

def conn():return SimpleNamespace(stop_event=asyncio.Event(),pet_input_generation=1,education_mode={'kind':'lesson','runId':'course-run','stepIndex':1},pet_settings={'bound':True,'allowed':True,'version':'v1'},logger=MagicMock())
GOOD={'bound':True,'allowed':True,'version':'v1','childId':'test-child'}

@pytest.mark.asyncio
async def test_transient_failure_stops_output_then_fresh_check_retains_course(monkeypatch):
    c=conn();mode=c.education_mode;sequence=[]
    async def request(*args):
        sequence.append('request')
        if len(sequence)==1:raise httpx.ReadTimeout('private')
        assert c.pet_status_pending is True
        return GOOD
    pause=AsyncMock(side_effect=lambda _c:sequence.append('pause'))
    monkeypatch.setattr(pet,'request',request);monkeypatch.setattr(pet,'pause_for_status_recheck',pause);monkeypatch.setattr(pet.asyncio,'sleep',AsyncMock())
    assert await pet.verified_status(c,{},1)==GOOD
    assert sequence==['request','pause','request']
    assert c.education_mode is mode and c.pet_status_pending is False

@pytest.mark.asyncio
async def test_persistent_transport_failure_has_a_bound_and_never_clears_pending(monkeypatch):
    c=conn();request=AsyncMock(side_effect=httpx.ReadTimeout('private credential detail'))
    pause=AsyncMock();monkeypatch.setattr(pet,'request',request);monkeypatch.setattr(pet,'pause_for_status_recheck',pause);monkeypatch.setattr(pet.asyncio,'sleep',AsyncMock())
    with pytest.raises(httpx.ReadTimeout):await pet.verified_status(c,{},1)
    assert request.await_count==3 and pause.await_count==1 and c.pet_status_pending is True
    assert 'private credential detail' not in str(c.logger.mock_calls)

@pytest.mark.asyncio
@pytest.mark.parametrize('value',[{},None,{'bound':False},{'bound':True,'allowed':True},{'bound':True,'allowed':'yes','version':'v1'}])
async def test_unbound_and_malformed_results_never_use_previous_permission(monkeypatch,value):
    c=conn();request=AsyncMock(return_value=value);pause=AsyncMock()
    monkeypatch.setattr(pet,'request',request);monkeypatch.setattr(pet,'pause_for_status_recheck',pause)
    with pytest.raises(ValueError):await pet.verified_status(c,{},1)
    assert request.await_count==1;pause.assert_not_awaited()

@pytest.mark.asyncio
async def test_authoritative_denial_is_not_retried_or_changed_to_allowed(monkeypatch):
    c=conn();denied={**GOOD,'allowed':False,'version':'v2'};request=AsyncMock(return_value=denied)
    monkeypatch.setattr(pet,'request',request)
    assert await pet.verified_status(c,{},1)==denied
    request.assert_awaited_once()

@pytest.mark.asyncio
async def test_old_poll_does_not_abort_a_newer_turn(monkeypatch):
    c=conn()
    async def failure(*a):c.pet_input_generation=2;raise httpx.ReadTimeout('private')
    pause=AsyncMock();monkeypatch.setattr(pet,'request',failure);monkeypatch.setattr(pet,'pause_for_status_recheck',pause)
    assert await pet.verified_status(c,{},1) is None;pause.assert_not_awaited()

@pytest.mark.asyncio
async def test_abort_and_card_clear_keep_course_position_without_restarting_audio(monkeypatch):
    from core.handle import abortHandle,deviceVoiceHandle,educationHandle
    c=conn();mode=c.education_mode
    c.pet_game_task=None;c.pet_feed_task=None
    abort=AsyncMock();camera=AsyncMock();clear=AsyncMock(return_value=True)
    monkeypatch.setattr(abortHandle,'handleAbortMessage',abort);monkeypatch.setattr(deviceVoiceHandle,'stop_camera_preview',camera);monkeypatch.setattr(educationHandle,'_rpc',clear)
    await pet.pause_for_status_recheck(c)
    abort.assert_awaited_once_with(c);camera.assert_awaited_once_with(c);clear.assert_awaited_once_with(c,'self.education.clear_card',{})
    assert c.education_mode is mode


@pytest.mark.asyncio
async def test_unknown_permission_does_not_retry_if_device_cannot_clear_protected_card(monkeypatch):
    from core.handle import abortHandle,deviceVoiceHandle,educationHandle
    c=conn();c.pet_game_task=None;c.pet_feed_task=None
    request=AsyncMock(side_effect=httpx.ReadTimeout('private'))
    monkeypatch.setattr(pet,'request',request)
    monkeypatch.setattr(abortHandle,'handleAbortMessage',AsyncMock())
    monkeypatch.setattr(deviceVoiceHandle,'stop_camera_preview',AsyncMock())
    monkeypatch.setattr(educationHandle,'_rpc',AsyncMock(return_value=False))
    with pytest.raises(httpx.ReadTimeout):await pet.verified_status(c,{},1)
    request.assert_awaited_once()
    assert c.pet_status_pending is True


@pytest.mark.asyncio
async def test_recovery_pause_cannot_clear_a_newer_turns_card(monkeypatch):
    from core.handle import abortHandle,deviceVoiceHandle,educationHandle
    c=conn();c.pet_game_task=None;c.pet_feed_task=None;c.last_education_card={'id':'new-card'}
    async def newer(_c):c.pet_input_generation=2
    camera=AsyncMock();clear=AsyncMock()
    monkeypatch.setattr(abortHandle,'handleAbortMessage',AsyncMock(side_effect=newer));monkeypatch.setattr(deviceVoiceHandle,'stop_camera_preview',camera);monkeypatch.setattr(educationHandle,'_rpc',clear)
    await pet.pause_for_status_recheck(c)
    camera.assert_not_awaited();clear.assert_not_awaited();assert c.last_education_card=={'id':'new-card'}


def test_reminders_stay_paused_until_authorization_is_fresh():
    c=conn();c.education_mode={};c.tts=object()
    assert pet.reminder_idle(c)
    c.pet_status_pending=True;assert not pet.reminder_idle(c)


@pytest.mark.asyncio
async def test_changed_child_clears_lesson_even_if_server_reuses_version(monkeypatch):
    from core.handle import abortHandle,deviceVoiceHandle,educationHandle
    c=conn();c.pet_settings={**GOOD,'childId':'old-child'};c.device_id='test-device';c.session_id='test-session';c.education_generation=0
    changed={**GOOD,'childId':'new-child'}
    monkeypatch.setattr(pet,'request',AsyncMock(return_value=changed));monkeypatch.setattr(pet.asyncio,'sleep',AsyncMock())
    abort=AsyncMock();clear=AsyncMock();monkeypatch.setattr(abortHandle,'handleAbortMessage',abort);monkeypatch.setattr(deviceVoiceHandle,'stop_camera_preview',AsyncMock());monkeypatch.setattr(educationHandle,'_rpc',clear)
    async def done(*a):c.stop_event.set()
    monkeypatch.setattr(pet,'sync_pet_display_name',done)
    await pet.heartbeat(c)
    assert c.education_mode=={} and c.pet_settings['childId']=='new-child'
    abort.assert_awaited_once();clear.assert_awaited_once_with(c,'self.education.clear_card',{})


@pytest.mark.asyncio
async def test_status_change_during_camera_stop_does_not_abort_newer_authorized_input(monkeypatch):
    from core.handle import abortHandle,deviceVoiceHandle,educationHandle
    c=conn();mode=c.education_mode;c.device_id='test-device';c.session_id='test-session';c.pet_settings=GOOD
    changed={**GOOD,'version':'v2'}
    monkeypatch.setattr(pet,'request',AsyncMock(return_value=changed));monkeypatch.setattr(pet.asyncio,'sleep',AsyncMock())
    async def newer(_c):
        c.pet_input_generation+=1;c.stop_event.set()
    monkeypatch.setattr(deviceVoiceHandle,'stop_camera_preview',AsyncMock(side_effect=newer))
    abort=AsyncMock();clear=AsyncMock();monkeypatch.setattr(abortHandle,'handleAbortMessage',abort);monkeypatch.setattr(educationHandle,'_rpc',clear)
    await pet.heartbeat(c)
    abort.assert_not_awaited();clear.assert_not_awaited()
    assert c.education_mode is mode and c.pet_settings is GOOD
