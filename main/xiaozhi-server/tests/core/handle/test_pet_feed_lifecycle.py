import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import pytest
from core.handle import petHandle as pet


def conn(**extra):
    values=dict(device_id='aa:bb:cc:dd:ee:ff',session_id='s',pet_input_generation=1,
        stop_event=asyncio.Event(),logger=MagicMock(),education_mode={},pet_settings={})
    values.update(extra)
    return SimpleNamespace(**values)


@pytest.fixture(autouse=True)
def no_real_outputs(monkeypatch):
    monkeypatch.setattr('core.handle.receiveAudioHandle.startToChat',AsyncMock())
    monkeypatch.setattr('core.utils.child_safety.review',AsyncMock(return_value={'allowed':True}))


@pytest.mark.asyncio
async def test_feed_releases_old_reading_card_before_animation_and_preserves_lesson(monkeypatch):
    c=conn(education_mode={'kind':'read','bookId':'book'},reading_access={'bookId':'book'},
        reading_delivery={'old':True},last_education_card={'id':'old'})
    order=[]
    async def clear(_c,name,body):
        assert c.reading_access is None and c.reading_delivery is None
        order.append(name);return True
    monkeypatch.setattr('core.handle.educationHandle._rpc',clear)
    async def animation(*_):
        order.append('animation');return {'superseded':True}
    monkeypatch.setattr(pet,'feed',animation)
    await pet.start_feed(c,{'id':'a'*32,'foodId':'apple','status':'RESERVED'},1)
    assert order==['self.education.clear_card','animation']
    assert c.pet_saved_mode['bookId']=='book' and c.education_mode=={}
    assert not c.pet_feed_active


@pytest.mark.asyncio
async def test_new_feed_is_not_dropped_or_cleared_by_old_task_finally(monkeypatch):
    c=conn();first=asyncio.Event();second=asyncio.Event();release=asyncio.Event()
    monkeypatch.setattr(pet,'release_display_for_feed',AsyncMock(return_value=True))
    monkeypatch.setattr(pet,'rpc',AsyncMock(return_value={'status':'UNKNOWN'}))
    receipts=AsyncMock(return_value={});monkeypatch.setattr(pet,'request',receipts)
    async def animation(_c,item,_generation):
        if item['id']=='a'*32:
            first.set();await asyncio.Event().wait()
        second.set();await release.wait();return {'superseded':True}
    monkeypatch.setattr(pet,'feed',animation)
    old=pet.start_feed(c,{'id':'a'*32,'foodId':'apple'},1);await first.wait()
    c.pet_input_generation=2
    new=pet.start_feed(c,{'id':'b'*32,'foodId':'pear'},2);await asyncio.wait_for(second.wait(),1)
    assert c.pet_feed_active and c.pet_feed_operation['feedId']=='b'*32
    assert old.cancelled() and not new.done()
    release.set();await new;assert not c.pet_feed_active
    assert any(call.args[2].get('feedId')=='a'*32 for call in receipts.await_args_list)


@pytest.mark.asyncio
async def test_animation_lease_ends_while_knowledge_is_still_preparing(monkeypatch):
    c=conn();entered=asyncio.Event()
    monkeypatch.setattr(pet,'release_display_for_feed',AsyncMock(return_value=True))
    monkeypatch.setattr(pet,'feed',AsyncMock(return_value={'feedCompleted':True,'feedReceipt':{'learningAvailable':True}}))
    monkeypatch.setattr(pet,'request',AsyncMock(return_value={}))
    async def planning(*args):
        entered.set();await asyncio.Event().wait()
    monkeypatch.setattr(pet,'_request_game',planning)
    await pet.start_feed(c,{'id':'a'*32,'foodId':'apple','gameToken':'token'},1)
    await entered.wait()
    assert not c.pet_feed_active and not c.pet_knowledge_task.done()
    c.pet_knowledge_task.cancel();await asyncio.gather(c.pet_knowledge_task,return_exceptions=True)


@pytest.mark.asyncio
async def test_unconfirmed_display_does_not_claim_animation_or_lose_reservation(monkeypatch):
    c=conn();monkeypatch.setattr('core.handle.educationHandle._rpc',AsyncMock(return_value=False))
    animation=AsyncMock();monkeypatch.setattr(pet,'feed',animation)
    receipts=AsyncMock(return_value={});monkeypatch.setattr(pet,'request',receipts)
    await pet.start_feed(c,{'id':'a'*32,'foodId':'apple','status':'RESERVED'},1)
    animation.assert_not_awaited();assert c.pet_feed_failure=='DISPLAY_UNCONFIRMED'
    assert receipts.await_args.args[2]['status']=='NOT_STARTED'


@pytest.mark.asyncio
async def test_permanent_knowledge_rejection_never_automatically_retries(monkeypatch):
    c=conn();call=AsyncMock(return_value={'knowledgeState':'FAILED','knowledgeReason':'SAFETY_REJECTED',
        'knowledgeRetryable':False,'knowledgeAttempt':1,'reply':'当前题目未通过安全限制。'})
    monkeypatch.setattr(pet,'_request_game',call)
    result=await pet.prepare_feed_knowledge(c,{'id':'a'*32,'gameToken':'token'},{'learningAvailable':True},1)
    assert call.await_count==1 and result['forcedReply']=='当前题目未通过安全限制。'
    assert c.pet_knowledge_state['reason']=='SAFETY_REJECTED'


@pytest.mark.asyncio
async def test_transient_preparation_has_one_retry_and_never_replays_food(monkeypatch):
    c=conn();call=AsyncMock(side_effect=[{'knowledgeState':'FAILED','knowledgeReason':'REVIEW_UNAVAILABLE',
        'knowledgeRetryable':True,'knowledgeAttempt':1},{'knowledgeState':'READY','challengeId':'q','title':'题目','text':'一加一是多少？'}])
    monkeypatch.setattr(pet,'_request_game',call);monkeypatch.setattr(pet,'show_challenge',AsyncMock(return_value=True))
    rpc=AsyncMock();monkeypatch.setattr(pet,'rpc',rpc)
    result=await pet.prepare_feed_knowledge(c,{'id':'a'*32,'gameToken':'token'},{'learningAvailable':True},1)
    assert call.await_count==2 and result['forcedReply']=='一加一是多少？'
    assert c.pet_knowledge_state['state']=='READY';rpc.assert_not_awaited()


@pytest.mark.asyncio
async def test_late_old_knowledge_cannot_replace_current_generation(monkeypatch):
    c=conn();entered=asyncio.Event();release=asyncio.Event()
    async def planning(*args):
        entered.set();await release.wait();return {'challengeId':'old','title':'旧题','text':'旧内容'}
    monkeypatch.setattr(pet,'_request_game',planning);display=AsyncMock();monkeypatch.setattr(pet,'show_challenge',display)
    task=asyncio.create_task(pet.prepare_feed_knowledge(c,{'id':'a'*32},{'learningAvailable':True},1));await entered.wait()
    c.pet_input_generation=2;c.pet_knowledge_operation={'feedId':'b'*32};release.set()
    assert (await task)['superseded'];display.assert_not_awaited()


@pytest.mark.asyncio
async def test_camera_release_is_confirmed_before_card_clear_and_feed(monkeypatch):
    c=conn();order=[]
    async def camera(_conn,timeout=2.0):
        order.append('camera-confirmed');return True
    async def clear(*args):
        order.append('card-clear');return True
    async def animation(*args):
        order.append('feed');return {'superseded':True}
    monkeypatch.setattr('core.handle.deviceVoiceHandle.release_camera_for_handoff',camera)
    monkeypatch.setattr('core.handle.educationHandle._rpc',clear);monkeypatch.setattr(pet,'feed',animation)
    await pet.start_feed(c,{'id':'a'*32,'foodId':'apple','status':'RESERVED'},1)
    assert order==['camera-confirmed','card-clear','feed']


@pytest.mark.asyncio
async def test_unconfirmed_camera_never_sends_feed_and_returns_not_started(monkeypatch):
    c=conn();monkeypatch.setattr('core.handle.deviceVoiceHandle.release_camera_for_handoff',AsyncMock(return_value=False))
    clear=AsyncMock();monkeypatch.setattr('core.handle.educationHandle._rpc',clear)
    animation=AsyncMock();monkeypatch.setattr(pet,'feed',animation)
    receipts=AsyncMock(return_value={'status':'NOT_STARTED'});monkeypatch.setattr(pet,'request',receipts)
    await pet.start_feed(c,{'id':'a'*32,'foodId':'apple','status':'RESERVED'},1)
    assert c.pet_feed_failure=='CAMERA_UNCONFIRMED';clear.assert_not_awaited();animation.assert_not_awaited()
    assert receipts.await_args.args[2]['status']=='NOT_STARTED'


@pytest.mark.asyncio
async def test_take_photo_only_capability_does_not_block_feed(monkeypatch):
    from core.handle import deviceVoiceHandle as device
    client=SimpleNamespace(name_mapping={'photo':'self.camera.take_photo'},tools={'photo':{}},call_tool=AsyncMock())
    c=conn(mcp_client=client)
    camera_rpc=AsyncMock();monkeypatch.setattr(device,'call_mcp_tool',camera_rpc)
    monkeypatch.setattr('core.handle.educationHandle._rpc',AsyncMock(return_value=True))
    animation=AsyncMock(return_value={'superseded':True});monkeypatch.setattr(pet,'feed',animation)
    await pet.start_feed(c,{'id':'a'*32,'foodId':'apple','status':'RESERVED'},1)
    animation.assert_awaited_once();camera_rpc.assert_not_awaited()
