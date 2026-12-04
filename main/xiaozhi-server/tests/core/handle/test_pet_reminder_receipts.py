import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from core.handle.sendAudioHandle import send_tts_message
from core.handle.abortHandle import handleAbortMessage
from core.handle.textHandler.listenMessageHandler import ListenTextMessageHandler
from core.utils.pet_reminder_receipts import (
    bind_reminder_delivery, before_reminder_tts_send, after_reminder_tts_send,
    reminder_device_listening)
from core.handle import petHandle as pet

REMINDER='a'*32


def connection(packets=3):
    conn=SimpleNamespace(session_id='session',sentence_id='reminder-speech',device_id='30:ed:a0:2b:76:d0',
        config={},client_abort=False,client_is_speaking=True,client_listen_mode='realtime',
        realtime_capture_started=True,logger=MagicMock(),stop_event=threading.Event(),
        websocket=SimpleNamespace(send=AsyncMock()),clear_queues=MagicMock(),
        audio_flow_control={'sentence_id':'reminder-speech','packet_count':packets})
    conn.clearSpeakStatus=lambda:setattr(conn,'client_is_speaking',False)
    bind_reminder_delivery(conn,{'petReminderId':REMINDER,'petReminderStartSent':True},conn.sentence_id)
    return conn


async def listening(conn):
    with patch('core.handle.textHandler.listenMessageHandler.wake_audio_probe.boundary',new_callable=AsyncMock), \
         patch('core.handle.textHandler.listenMessageHandler.begin_capture'):
        await ListenTextMessageHandler().handle(conn,{'state':'start','mode':'realtime'})


async def finish_jobs(conn):
    jobs=list(getattr(conn,'pet_reminder_receipt_tasks',{}).values())
    if jobs:await asyncio.gather(*jobs)


@pytest.mark.asyncio
@pytest.mark.parametrize('early_device_ack',[False,True])
async def test_real_tts_stop_and_device_listening_are_both_required_for_played(early_device_ack):
    conn=connection()
    async def wire(raw):
        assert json.loads(raw)['state']=='stop'
        if early_device_ack:await listening(conn)
    conn.websocket.send.side_effect=wire
    with patch('core.handle.petHandle.request',new_callable=AsyncMock,return_value={'acknowledged':True}) as request, \
         patch('core.handle.sendAudioHandle._wait_for_audio_completion',new_callable=AsyncMock):
        await send_tts_message(conn,'stop')
        if not early_device_ack:
            request.assert_not_awaited()
            await listening(conn)
        await finish_jobs(conn)
        request.assert_awaited_once_with(conn,'reminder',
            {'mac':conn.device_id,'ackId':REMINDER,'ackState':'PLAYED'})
        await listening(conn);await finish_jobs(conn)
        assert request.await_count==1
    assert conn.pet_reminder_delivery is None


@pytest.mark.asyncio
@pytest.mark.parametrize('early_device_ack',[False,True])
async def test_abort_receipt_waits_for_the_device_and_cannot_become_played(early_device_ack):
    conn=connection()
    async def wire(raw):
        message=json.loads(raw)
        assert message['state']=='stop' and message['reason']=='interrupted'
        if early_device_ack:await listening(conn)
    conn.websocket.send.side_effect=wire
    with patch('core.handle.petHandle.request',new_callable=AsyncMock,return_value={'acknowledged':True}) as request:
        await handleAbortMessage(conn)
        if not early_device_ack:
            request.assert_not_awaited()
            await listening(conn)
        await finish_jobs(conn)
        request.assert_awaited_once_with(conn,'reminder',
            {'mac':conn.device_id,'ackId':REMINDER,'ackState':'INTERRUPTED'})
    assert conn.client_abort and not conn.client_is_speaking


@pytest.mark.asyncio
@pytest.mark.parametrize('case',['no-audio','no-start','no-stop','other-sentence','other-session','aborted'])
async def test_missing_playback_evidence_and_stale_acknowledgements_cannot_report_played(case):
    conn=connection(0 if case=='no-audio' else 3)
    if case=='no-start':conn.pet_reminder_delivery['started']=False
    if case=='other-sentence':conn.sentence_id='newer-answer'
    if case=='other-session':conn.session_id='new-connection'
    if case=='aborted':conn.client_abort=True
    with patch('core.handle.petHandle.request',new_callable=AsyncMock) as request:
        if case!='no-stop':
            before_reminder_tts_send(conn,'stop','reminder-speech')
            after_reminder_tts_send(conn,'stop','reminder-speech')
        await listening(conn);await finish_jobs(conn)
        request.assert_not_awaited()


@pytest.mark.asyncio
async def test_failed_stop_transport_never_persists_completion():
    conn=connection();conn.websocket.send.side_effect=OSError('transport closed')
    with patch('core.handle.petHandle.request',new_callable=AsyncMock) as request, \
         patch('core.handle.sendAudioHandle._wait_for_audio_completion',new_callable=AsyncMock):
        with pytest.raises(OSError):await send_tts_message(conn,'stop')
        await listening(conn);await finish_jobs(conn)
        request.assert_not_awaited()


@pytest.mark.asyncio
async def test_verified_receipt_retries_same_fact_without_replaying_audio_or_changing_state():
    conn=connection()
    with patch('core.handle.petHandle.request',new_callable=AsyncMock,
               side_effect=[OSError('offline'),{'acknowledged':False},{'acknowledged':True}]) as request:
        before_reminder_tts_send(conn,'stop',conn.sentence_id)
        after_reminder_tts_send(conn,'stop',conn.sentence_id)
        await listening(conn);await finish_jobs(conn)
        assert request.await_count==3
        assert all(call.args[2]=={'mac':conn.device_id,'ackId':REMINDER,'ackState':'PLAYED'}
                   for call in request.await_args_list)
    conn.websocket.send.assert_not_awaited()


def test_ordinary_output_and_invalid_reminder_ids_do_not_arm_receipt_tracking():
    for policy in ({},{'petReminderId':'invalid'},{'petReminderId':7}):
        conn=SimpleNamespace()
        bind_reminder_delivery(conn,policy,'speech')
        before_reminder_tts_send(conn,'stop','speech')
        after_reminder_tts_send(conn,'stop','speech')
        reminder_device_listening(conn)
        assert not hasattr(conn,'pet_reminder_delivery')


@pytest.mark.asyncio
@pytest.mark.parametrize('superseded',[False,True])
async def test_connected_heartbeat_claims_an_offered_id_before_playing_and_never_acknowledges_early(monkeypatch,superseded):
    profile={'bound':True,'allowed':True,'standalone':True,'childId':'child','version':'1:2:3'}
    conn=connection();conn.client_is_speaking=False;conn.pet_settings=profile
    conn.pet_input_generation=1;conn.monitor_generation=1;conn.last_voice_activity_time=0
    monkeypatch.setattr(pet,'sync_pet_display_name',AsyncMock())
    monkeypatch.setattr(pet,'reminder_idle',lambda _:True)
    start=AsyncMock(return_value=True);monkeypatch.setattr(pet,'start_reminder_playback',start)
    async def request(_conn,endpoint,body):
        if endpoint=='status':return {**profile,'reminder':{'id':REMINDER,'kind':'STUDY'}}
        assert endpoint=='reminder' and body=={'mac':conn.device_id,'id':REMINDER}
        if superseded:
            conn.pet_input_generation+=1;conn.stop_event.set()
        return {**profile,'reminder':{'id':REMINDER,'kind':'STUDY','reply':'到了设定的学习时间。'}}
    request=AsyncMock(side_effect=request);monkeypatch.setattr(pet,'request',request)
    submitted=[]
    def submit(_conn,function,policy,generation):
        submitted.append(policy);conn.stop_event.set()
    monkeypatch.setattr('core.utils.turn_dispatcher.submit_monitor_turn',submit)
    await pet.heartbeat(conn)
    assert request.await_count==2
    if superseded:
        start.assert_not_awaited();assert submitted==[]
    else:
        start.assert_awaited_once_with(conn)
        assert submitted[0]['petReminderId']==REMINDER and submitted[0]['petReminderStartSent'] is True
        assert 'ackId' not in request.await_args.args[2]
