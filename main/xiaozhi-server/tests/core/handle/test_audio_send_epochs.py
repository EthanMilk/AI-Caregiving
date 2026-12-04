import asyncio
import queue
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from core.handle.sendAudioHandle import sendAudioMessage
from core.handle.sendAudioHandle import _wait_for_audio_completion
from core.providers.tts.dto.dto import SentenceType
from core.utils.audioRateController import AudioRateController
from core.handle.abortHandle import handleAbortMessage


def connection():
    return SimpleNamespace(sentence_id='old',session_id='session',client_abort=False,
        stop_event=threading.Event(),logger=MagicMock(),config={},calling=False,
        conn_from_mqtt_gateway=False,client_aec=False,close_after_chat=True,close=AsyncMock(),
        clearSpeakStatus=MagicMock(),tts=SimpleNamespace(tts_audio_first_sentence=False),
        websocket=SimpleNamespace(send=AsyncMock()))


@pytest.mark.asyncio
@pytest.mark.parametrize('mqtt', [False, True])
async def test_interrupted_bulk_tail_cannot_send_more_packets_stop_or_close_new_turn(mqtt):
    conn=connection();conn.conn_from_mqtt_gateway=mqtt
    async def send(value):
        if isinstance(value,bytes):conn.sentence_id='new'
    conn.websocket.send.side_effect=send
    try:
        await sendAudioMessage(conn,SentenceType.LAST,[b'old-one',b'old-two'],None,'old')
        sent=[call.args[0] for call in conn.websocket.send.await_args_list]
        assert len(sent)==1 and sent[0].endswith(b'old-one')
        conn.clearSpeakStatus.assert_not_called();conn.close.assert_not_awaited()
    finally:
        if hasattr(conn,'audio_rate_controller'):
            conn.audio_rate_controller.stop_sending()
            await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_delayed_old_subtitle_cannot_become_new_reply_echo_reference():
    conn=connection();callback=[]
    conn.audio_flow_control={'sentence_id':'old'}
    conn.audio_rate_controller=SimpleNamespace(pending_send_task=MagicMock(),add_message=callback.append)
    await sendAudioMessage(conn,SentenceType.FIRST,[],'旧故事字幕','old')
    conn.sentence_id='new'
    await callback[0]()
    conn.websocket.send.assert_not_awaited()
    assert not getattr(conn,'playback_echo_history',None)


@pytest.mark.asyncio
async def test_rate_clock_is_not_rebased_while_last_packet_is_still_sending():
    rate=AudioRateController();entered,release=asyncio.Event(),asyncio.Event()
    now=[10.0]
    async def send(packet):
        if packet==b'first':entered.set();await release.wait()
    with patch('core.utils.audioRateController.time.monotonic',side_effect=lambda:now[0]):
        rate.add_audio(b'first');task=asyncio.create_task(rate.check_queue(send))
        await entered.wait();baseline=rate.start_timestamp;now[0]=11.0
        rate.add_audio(b'second')
        try:assert rate.start_timestamp==baseline
        finally:release.set();await task


@pytest.mark.asyncio
async def test_reset_in_flight_sender_cannot_consume_or_clear_new_generation_queue():
    rate=AudioRateController();entered,release=asyncio.Event(),asyncio.Event();sent=[]
    async def send(packet):
        sent.append(packet);entered.set();await release.wait()
    rate.add_audio(b'old');task=asyncio.create_task(rate.check_queue(send));await entered.wait()
    rate.reset();rate.add_audio(b'new');release.set();await task
    assert sent==[b'old'] and list(rate.queue)==[('audio',b'new')]
    assert not rate.queue_empty_event.is_set() and rate.queue_has_data_event.is_set()


@pytest.mark.asyncio
async def test_network_send_failure_wakes_completion_without_claiming_success():
    rate=AudioRateController()
    async def broken(packet):raise OSError('network closed')
    rate.start_sending(broken);rate.add_audio(b'one');rate.add_audio(b'two')
    await rate.pending_send_task
    conn=connection();conn.audio_rate_controller=rate
    with pytest.raises(RuntimeError,match='Audio sender failed'):
        await asyncio.wait_for(_wait_for_audio_completion(conn),.2)
    assert not rate.queue and rate.queue_empty_event.is_set()


@pytest.mark.asyncio
async def test_old_abort_stop_write_cannot_clear_the_new_reply_speaking_state():
    conn=connection();conn.clear_queues=MagicMock();conn.client_is_speaking=True
    async def send(value):
        conn.sentence_id='new-reply';conn.client_is_speaking=True;conn.client_abort=False
    conn.websocket.send.side_effect=send
    await handleAbortMessage(conn)
    conn.clearSpeakStatus.assert_not_called()
    assert conn.client_is_speaking and not conn.client_abort


def reading_completion_connection(monkeypatch):
    """Keep the real LAST/reading/abort functions; replace only external I/O."""
    import core.handle.sendAudioHandle as audio
    import core.handle.petHandle as pet
    import core.utils.monitor_delivery as monitor_delivery
    import core.utils.pet_reminder_receipts as reminder
    from core.utils.learning_trace import learning_trace

    conn=connection();conn.close_after_chat=False
    conn.monitor_generation=0;conn.education_generation=0
    conn.education_mode={'kind':'read','revision':1};conn.reading_access=object()
    conn.reading_delivery={'sentence':'old','position':{'paragraphIndex':1},
        'access':conn.reading_access,'card':None}
    conn.tts.tts_text_queue=queue.Queue();conn.tts.tts_audio_queue=queue.Queue()
    conn.tts.store_tts_text=MagicMock();conn.clear_queues=MagicMock()
    conn.llm=SimpleNamespace(response=MagicMock(side_effect=AssertionError('No model calls')))
    conn.loop=None

    async def sent_audio(target,audios,frame_duration=60,sentence_id=None):
        target.audio_flow_control={'sentence_id':sentence_id,'packet_count':len(audios)}
    monkeypatch.setattr(audio,'sendAudio',sent_audio)
    monkeypatch.setattr(audio,'send_tts_message',AsyncMock())
    monkeypatch.setattr(pet,'cancel_game',lambda *_:None)
    monkeypatch.setattr(pet,'text_allowed',lambda *_:True)
    monkeypatch.setattr(monitor_delivery,'monitor_interrupted',lambda *_:None)
    monkeypatch.setattr(monitor_delivery,'bind_monitor_delivery',lambda *_:None)
    monkeypatch.setattr(reminder,'prepare_reminder_abort',lambda *_:None)
    monkeypatch.setattr(reminder,'reminder_abort_sent',lambda *_:None)
    monkeypatch.setattr(reminder,'bind_reminder_delivery',lambda *_:None)
    monkeypatch.setattr(learning_trace,'record',AsyncMock())
    return conn


def start_new_close_after_reply(conn):
    """Run the real authorized fixed-reply producer, without a model request."""
    from core.handle.monitorHandle import chat_with_monitor
    conn.client_abort=False;conn.monitor_generation+=1
    chat_with_monitor(conn,{'protected':True,'record':False,'controlReply':True,
        'closeAfterReply':True,'forcedReply':'先待机。想聊时再叫我。'},conn.monitor_generation)
    conn.llm.response.assert_not_called()
    assert conn.sentence_id!='old' and conn.close_after_chat
    assert conn.tts.tts_text_queue.qsize()==3  # FIRST, current fixed text, LAST.
    return conn.sentence_id


@pytest.mark.asyncio
async def test_old_reading_bookmark_completion_cannot_close_new_close_after_reply(monkeypatch):
    from core.handle import educationHandle as reading
    conn=reading_completion_connection(monkeypatch)
    entered,release=asyncio.Event(),asyncio.Event()
    async def save_position(target,position):
        entered.set();await release.wait();return {'saved':True,'revision':42}
    monkeypatch.setattr(reading,'save_reading_position',save_position)
    old_last=asyncio.create_task(sendAudioMessage(conn,SentenceType.LAST,[b'old'],None,'old'))
    try:
        await asyncio.wait_for(entered.wait(),1)
        await handleAbortMessage(conn)
        new_sentence=start_new_close_after_reply(conn)
    finally:
        release.set();await asyncio.wait_for(old_last,1)
    conn.close.assert_not_awaited()
    assert conn.sentence_id==new_sentence and conn.close_after_chat
    assert conn.education_mode['revision']==1
    assert conn.tts.tts_text_queue.qsize()==3
    # The new reply still owns its normal close; the old completion did not eat it.
    await sendAudioMessage(conn,SentenceType.LAST,[b'new'],None,new_sentence)
    conn.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('close_after_reply',[False,True])
async def test_current_reading_bookmark_completion_preserves_normal_close(monkeypatch,close_after_reply):
    from core.handle import educationHandle as reading
    conn=reading_completion_connection(monkeypatch);conn.close_after_chat=close_after_reply
    entered,release=asyncio.Event(),asyncio.Event()
    async def save_position(target,position):
        entered.set();await release.wait();return {'saved':True,'revision':42}
    monkeypatch.setattr(reading,'save_reading_position',save_position)
    current_last=asyncio.create_task(sendAudioMessage(conn,SentenceType.LAST,[b'current'],None,'old'))
    try:await asyncio.wait_for(entered.wait(),1)
    finally:release.set();await asyncio.wait_for(current_last,1)
    assert conn.education_mode['revision']==42
    assert conn.sentence_id=='old' and conn.close_after_chat==close_after_reply
    assert conn.close.await_count==int(close_after_reply)
    conn.llm.response.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('boundary',['confirmation-replaced','bookmark-stopped'])
async def test_last_delivery_after_async_boundary_rejects_replaced_or_stopped_connection(monkeypatch,boundary):
    from core.handle import educationHandle as reading
    conn=reading_completion_connection(monkeypatch);conn.close_after_chat=True
    entered,release=asyncio.Event(),asyncio.Event()
    async def wait_for_confirmation(*args,**kwargs):
        entered.set();await release.wait();return True
    async def save_position(*args,**kwargs):
        entered.set();await release.wait();return {'saved':True,'revision':42}
    if boundary=='confirmation-replaced':
        conn.reading_delivery=None
        old_mode=conn.education_mode
        conn.book_confirmation_delivery=('old',old_mode,{'id':'old-book','pages':['page']})
        monkeypatch.setattr(reading,'_rpc',wait_for_confirmation)
    else:
        monkeypatch.setattr(reading,'save_reading_position',save_position)
    pending=asyncio.create_task(sendAudioMessage(conn,SentenceType.LAST,[b'old'],None,'old'))
    try:
        await asyncio.wait_for(entered.wait(),1)
        if boundary=='confirmation-replaced':
            await handleAbortMessage(conn)
            new_sentence=start_new_close_after_reply(conn)
        else:
            conn.stop_event.set()  # Same sentence: prove the stopped guard matters too.
    finally:
        release.set();await asyncio.wait_for(pending,1)
    conn.close.assert_not_awaited()
    if boundary=='confirmation-replaced':
        assert conn.sentence_id==new_sentence and conn.close_after_chat
        assert 'promptReady' not in old_mode
    else:
        assert conn.sentence_id=='old' and conn.stop_event.is_set()
    conn.llm.response.assert_not_called()
