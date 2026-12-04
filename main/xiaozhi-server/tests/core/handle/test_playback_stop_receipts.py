import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock,AsyncMock

import pytest
from core.utils import playback_receipts as receipts


def connection(capable=True):
    return SimpleNamespace(features={'audio_stop_ack':capable},session_id='session',
        client_abort=False,logger=MagicMock(),close=AsyncMock())


def ack(c,request,state='queues_cleared',**extra):
    return {**request,'session_id':c.session_id,'state':state,'playback_generation':2,
        'queues_cleared':True,'decode_in_flight':False,'listening_restored':state=='listening_restored',
        'output_in_flight':False,'audio_idle':True,'acoustic_silence_confirmed':False,**extra}


@pytest.mark.asyncio
async def test_legacy_devices_and_inactive_playback_never_wait_for_receipts():
    c=connection(False)
    assert receipts.register_stop(c,'a'*32,True)=={}
    await receipts.before_new_playback(c)
    c=connection(True)
    assert receipts.register_stop(c,'a'*32,False)=={}
    await receipts.before_new_playback(c)


@pytest.mark.asyncio
async def test_receipt_advances_without_blocking_websocket_reader():
    c=connection();request=receipts.register_stop(c,'a'*32,True)
    waiter=asyncio.create_task(receipts.before_new_playback(c))
    assert receipts.accept_receipt(c,ack(c,request,'stop_received'))
    assert not waiter.done()
    assert receipts.accept_receipt(c,ack(c,request))
    await waiter
    assert not c.client_abort
    receipts.cancel_receipts(c)


@pytest.mark.asyncio
@pytest.mark.parametrize('state,change',[
    ('queues_cleared',{'queues_cleared':False}),
    ('queues_cleared',{'queues_cleared':1}),
    ('listening_restored',{'listening_restored':False}),
    ('listening_restored',{'audio_idle':False}),
    ('listening_restored',{'decode_in_flight':True}),
    ('listening_restored',{'output_in_flight':True}),
])
async def test_state_label_never_substitutes_for_explicit_completion_flags(state,change):
    c=connection();request=receipts.register_stop(c,'a'*32,True)
    assert not receipts.accept_receipt(c,ack(c,request,state,**change))
    assert not c.playback_stop_pending['future'].done()
    receipts.cancel_receipts(c)


@pytest.mark.asyncio
async def test_late_receipt_cannot_release_a_new_stop_owner():
    c=connection();old=receipts.register_stop(c,'a'*32,True)
    new=receipts.register_stop(c,'b'*32,True)
    assert not receipts.accept_receipt(c,ack(c,old))
    assert not c.playback_stop_pending['future'].done()
    assert receipts.accept_receipt(c,ack(c,new))
    await receipts.before_new_playback(c)
    receipts.cancel_receipts(c)


@pytest.mark.asyncio
@pytest.mark.parametrize('change',[{'session_id':'other'},{'audio_idle':1},{'output_in_flight':0},{'acoustic_silence_confirmed':True}])
async def test_wrong_scope_and_invalid_status_cannot_claim_stop(change):
    c=connection();request=receipts.register_stop(c,'a'*32,True)
    assert not receipts.accept_receipt(c,ack(c,request,**change))
    receipts.cancel_receipts(c)


@pytest.mark.asyncio
async def test_unconfirmed_stop_prevents_new_audio_and_closes_only_its_connection():
    c=connection();request=receipts.register_stop(c,'a'*32,True)
    assert receipts.accept_receipt(c,ack(c,request,'unconfirmed'))
    with pytest.raises(RuntimeError,match='PLAYBACK_STOP_NOT_CONFIRMED'):
        await receipts.before_new_playback(c)
    await asyncio.sleep(0)
    assert c.client_abort
    c.close.assert_awaited_once()
    receipts.cancel_receipts(c)


@pytest.mark.asyncio
async def test_missing_receipt_has_bounded_timeout(monkeypatch):
    monkeypatch.setattr(receipts,'STOP_ACK_SECONDS',.001)
    c=connection();receipts.register_stop(c,'a'*32,True)
    with pytest.raises(RuntimeError,match='PLAYBACK_STOP_NOT_CONFIRMED'):
        await receipts.before_new_playback(c)
    await asyncio.sleep(0)
    receipts.cancel_receipts(c)

