import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import pytest
import httpx
from core.handle import petHandle as pet
from core.providers.tools.device_mcp.mcp_client import MCPClient

@pytest.fixture(autouse=True)
def approve_mocked_manager_content(monkeypatch):
    # These protocol tests mock the manager; semantic review has its own suite.
    monkeypatch.setattr('core.utils.child_safety.review', AsyncMock(return_value={'allowed': True}))


def conn(**extra):
    values=dict(config={'manager-api':{'url':'http://test.invalid/xiaozhi','secret':'test-only'}},
        read_config_from_api=True,need_bind=False,device_id='30:ed:a0:2b:76:d0',session_id='session',
        stop_event=asyncio.Event(),logger=MagicMock(),pet_input_generation=1)
    values.update(extra);return SimpleNamespace(**values)


def test_fixed_pet_replies_start_with_content_without_acknowledgement():
    assert pet.reply_policy('好的，知识互动先暂停。')['forcedReply']=='知识互动先暂停。'
    assert pet.reply_policy('好呀，我愿意。愿意！我叫星仔。')['forcedReply']=='我叫星仔。'
    assert pet.reply_policy('好的')['silent'] is True
    assert pet.reply_policy('好的学习习惯能帮你。')['forcedReply']=='好的学习习惯能帮你。'


@pytest.mark.asyncio
async def test_identity_uses_current_verified_name_without_model_or_confirmation(monkeypatch):
    async def heartbeat(c):
        await asyncio.Event().wait()
    monkeypatch.setattr(pet,'heartbeat',heartbeat)
    request=AsyncMock(return_value={'bound':True,'allowed':True,'petName':'星仔'})
    monkeypatch.setattr(pet,'request',request)
    c=conn()
    try:
        answer=await pet.prepare_pet_turn(c,'你叫什么名字？')
        assert answer=={**pet.reply_policy('我叫星仔。'), 'clearLearningCard': True}
        request.return_value['petName']='元仔'
        assert (await pet.prepare_pet_turn(c,'你的名字是什么？'))['forcedReply']=='我叫元仔。'
        assert await pet.prepare_pet_turn(c,'故事里的人叫什么名字？') is None
        assert await pet.prepare_pet_turn(c,'你叫什么名字，给我讲故事。') is None
    finally:
        c.pet_policy_task.cancel()
        await asyncio.gather(c.pet_policy_task,return_exceptions=True)


@pytest.mark.asyncio
async def test_identity_cannot_override_parent_gate_or_expose_revoked_name(monkeypatch):
    c=conn(pet_policy_task=SimpleNamespace(done=lambda:False))
    request=AsyncMock(return_value={'bound':True,'allowed':False,'petName':'星仔',
        'handled':True,'reply':'现在休息'})
    monkeypatch.setattr(pet,'request',request)
    assert (await pet.prepare_pet_turn(c,'你叫什么名字？'))['forcedReply']=='现在休息'
    for settings in ({'bound':False,'allowed':True,'petName':'星仔'},
                     {'bound':True,'allowed':False,'petName':'星仔'},
                     {'bound':True,'allowed':True,'petName':'bad\nname'}):
        request.return_value=settings
        assert await pet.prepare_pet_turn(c,'你叫什么名字？') is None


@pytest.mark.asyncio
async def test_display_name_sync_is_optional_silent_and_uses_acknowledged_current_profile(monkeypatch):
    c=conn(mcp_client=SimpleNamespace(tools={'self_pet_set_name':{'name':'self.pet.set_name'}}))
    rpc=AsyncMock(return_value={'petName':'星仔'});monkeypatch.setattr(pet,'rpc',rpc)
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':'星仔'},1)
    rpc.assert_awaited_once_with(c,'self.pet.set_name',{'name':'星仔'})
    assert c.pet_display_name=='星仔' and not hasattr(c,'pet_feed_task')
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':'星仔'},1)
    assert rpc.await_count==1
    await pet.sync_pet_display_name(conn(),{'bound':True,'allowed':True,'petName':'星仔'},1)
    assert rpc.await_count==1


@pytest.mark.asyncio
async def test_revoked_profile_resets_display_to_generic_without_reusing_private_name(monkeypatch):
    c=conn(pet_display_name='星仔',mcp_client=SimpleNamespace(tools={'name':{'name':'self.pet.set_name'}}))
    rpc=AsyncMock(return_value={'petName':'学习伙伴'});monkeypatch.setattr(pet,'rpc',rpc)
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':False,'petName':'星仔'},1)
    rpc.assert_awaited_once_with(c,'self.pet.set_name',{'name':'学习伙伴'})
    assert c.pet_display_name=='学习伙伴'


@pytest.mark.asyncio
async def test_stale_or_failed_name_ack_cannot_be_cached(monkeypatch):
    c=conn(mcp_client=SimpleNamespace(tools={'name':{'name':'self.pet.set_name'}}))
    async def superseded(*args):
        c.pet_input_generation=2
        return {'petName':'星仔'}
    rpc=AsyncMock(side_effect=superseded);monkeypatch.setattr(pet,'rpc',rpc)
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':'星仔'},1)
    assert not hasattr(c,'pet_display_name')
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':'旧名字'},1)
    assert rpc.await_count==1


@pytest.mark.asyncio
async def test_display_name_failure_or_bad_input_does_not_block_dialogue(monkeypatch):
    c=conn(mcp_client=SimpleNamespace(tools={'name':{'name':'self.pet.set_name'}}))
    rpc=AsyncMock(side_effect=TimeoutError);monkeypatch.setattr(pet,'rpc',rpc)
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':'星仔'},1)
    assert not hasattr(c,'pet_display_name')
    for name in ('','a'*49,'bad\nname'):
        await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':name},1)
    assert rpc.await_count==1


@pytest.mark.asyncio
async def test_user_only_name_discovery_never_populates_model_tools(monkeypatch):
    import json
    client=MCPClient();await client.set_ready(True)
    async def send(text):
        payload=json.loads(text)['payload'];assert payload['method']=='tools/list'
        assert payload['params']['withUserTools'] is True
        await client.resolve_call_result(payload['id'],{'tools':[{'name':'self.pet.set_name','annotations':{'audience':['user']}}]})
    websocket=SimpleNamespace(send=AsyncMock(side_effect=send))
    c=conn(mcp_client=client,websocket=websocket)
    rpc=AsyncMock(return_value={'petName':'星仔'});monkeypatch.setattr(pet,'rpc',rpc)
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':'星仔'},1)
    assert c.pet_display_name=='星仔' and c.pet_name_capable is True
    assert client.tools=={} and client.get_available_tools()==[] and not client.call_results
    await pet.sync_pet_display_name(c,{'bound':True,'allowed':True,'petName':'星仔'},1)
    websocket.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_legacy_board_without_name_capability_is_probed_only_once():
    import json
    client=MCPClient();await client.set_ready(True)
    async def send(text):
        payload=json.loads(text)['payload']
        await client.resolve_call_result(payload['id'],{'tools':[]})
    websocket=SimpleNamespace(send=AsyncMock(side_effect=send));c=conn(mcp_client=client,websocket=websocket)
    assert not await pet.display_name_capable(c)
    assert not await pet.display_name_capable(c)
    websocket.send.assert_awaited_once();assert not client.call_results


@pytest.mark.asyncio
async def test_transport_keepalive_is_not_counted_as_child_voice_activity(monkeypatch):
    profile = {'bound': True, 'allowed': True, 'version': '1:2:3'}
    c = conn(pet_settings=profile, last_activity_time=10000, last_voice_activity_time=0, tts=object())
    monkeypatch.setattr(pet.time, 'time', lambda: 10.0)
    real_sleep = asyncio.sleep
    async def yield_without_delay(_seconds):
        # This patches the shared asyncio module. Preserve a scheduling point
        # so pending heartbeat tasks can receive cancellation during teardown.
        await real_sleep(0)
    monkeypatch.setattr(pet.asyncio, 'sleep', yield_without_delay)

    async def status(_conn, endpoint, data):
        assert endpoint == 'status'
        assert data['active'] is False
        assert data['reminderReady'] is True
        assert data['reminderVersion'] == profile['version']
        c.stop_event.set()
        return profile

    request = AsyncMock(side_effect=status)
    monkeypatch.setattr(pet, 'request', request)
    await pet.heartbeat(c)
    request.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('error',[httpx.ReadTimeout('private test detail'),ValueError('private test detail')])
async def test_failed_heartbeat_records_reason_without_sensitive_error_text(monkeypatch,error):
    from core.utils import connection_cleanup
    c=conn()
    c.diagnostics=MagicMock()
    close=AsyncMock()
    monkeypatch.setattr(connection_cleanup,'close_connection',close)
    monkeypatch.setattr(pet.asyncio,'sleep',AsyncMock())
    monkeypatch.setattr(pet,'request',AsyncMock(side_effect=error))
    await pet.heartbeat(c)
    assert c.diagnostic_close_reason=='AUTH_UNAVAILABLE'
    c.diagnostics.fault.assert_called_once_with('POLICY_UNAVAILABLE')
    close.assert_awaited_once_with(c)
    c.logger.bind.return_value.warning.assert_called_once_with(
        'Pet status verification failed; type={}',type(error).__name__)


@pytest.mark.asyncio
async def test_disabled_and_failed_policy_never_fall_through_to_shared_chat(monkeypatch):
    c=conn();request=AsyncMock(return_value={'bound':True,'allowed':False,'handled':True,'version':2,'reply':'现在休息'})
    monkeypatch.setattr(pet,'request',request)
    result=await pet.prepare_pet_turn(c,'讲一个故事');assert result['forcedReply']=='现在休息'
    c.pet_policy_task.cancel()
    request.side_effect=RuntimeError('offline');result=await pet.prepare_pet_turn(c,'讲故事')
    assert result['protected'] and not result['record'] and '暂时无法核对' in result['forcedReply']
    assert await pet.prepare_pet_turn(c,'待机吧') is None


@pytest.mark.asyncio
async def test_superseded_gate_cannot_start_old_feeding(monkeypatch):
    c=conn()
    async def request(*args):
        c.pet_input_generation+=1
        return {'bound':True,'feed':{'id':'a'*32,'foodId':'apple'}}
    monkeypatch.setattr(pet,'request',request)
    assert (await pet.prepare_pet_turn(c,'投喂苹果'))['superseded']
    assert not hasattr(c,'pet_feed_task')


@pytest.mark.asyncio
async def test_first_speaker_labelled_feed_uses_utterance_and_starts_the_accounted_animation(monkeypatch):
    import json
    c=conn()
    item={'id':'a'*32,'foodId':'apple','status':'RESERVED'}
    request=AsyncMock(return_value={'bound':True,'allowed':True,'feed':item})
    monkeypatch.setattr(pet,'request',request)
    start=MagicMock();monkeypatch.setattr(pet,'start_feed',start)
    result=await pet.prepare_pet_turn(c,json.dumps({'speaker':'adult-test','content':'投喂苹果'},ensure_ascii=False))
    gate_calls = [call for call in request.await_args_list if call.args[1] == 'gate']
    assert len(gate_calls) == 1
    assert gate_calls[0].args[2]['text']=='投喂苹果'
    assert result['silent'] and result['inputText']=='投喂苹果'
    start.assert_called_once_with(c,item,c.pet_input_generation)
    c.pet_policy_task.cancel()


@pytest.mark.asyncio
async def test_feed_is_nonblocking_and_new_command_cancels_animation(monkeypatch):
    c=conn();gate=asyncio.Event();entered=asyncio.Event()
    monkeypatch.setattr(pet,'release_display_for_feed',AsyncMock(return_value=True))
    async def feed(*args):
        entered.set();await gate.wait();return {'superseded':True}
    monkeypatch.setattr(pet,'feed',feed)
    pet.start_feed(c,{'id':'a'*32,'foodId':'apple'},1)
    await entered.wait();assert c.pet_feed_active and not c.pet_feed_task.done()
    c.pet_input_generation=2;gate.set();await c.pet_feed_task
    assert not c.pet_feed_active


@pytest.mark.asyncio
async def test_game_preparation_releases_input_route_and_exit_cancels_exact_request(monkeypatch):
    c=conn(pet_policy_task=SimpleNamespace(done=lambda:False))
    entered=asyncio.Event();blocked=asyncio.Event();cancelled=asyncio.Event()
    settings={'bound':True,'allowed':True,'childId':'c'*32,'version':'v','gameRequest':True,'gameToken':'t'*32}
    calls=[]
    async def request(_conn, endpoint, body):
        calls.append((endpoint,body))
        if endpoint=='game':
            entered.set();await blocked.wait()
            return {'challengeId':'q'*32,'title':'知识互动','text':'迟到的题目'}
        if endpoint=='status':
            cancelled.set();return {}
        return settings if body['text']=='来个知识游戏' else {'bound':True,'allowed':True,'handled':True,'leaveGame':True,'reply':'已退出游戏。'}
    monkeypatch.setattr(pet,'request',request)
    monkeypatch.setattr(pet,'sync_pet_display_name',AsyncMock())
    monkeypatch.setattr('core.utils.child_safety.knowledge_reference',lambda _conn:'冰遇热融化成水。')
    show=AsyncMock(return_value=True);speak=AsyncMock()
    monkeypatch.setattr(pet,'show_challenge',show)
    monkeypatch.setattr('core.handle.receiveAudioHandle.startToChat',speak)
    result=await asyncio.wait_for(pet.prepare_pet_turn(c,'来个知识游戏'),.2)
    assert result['silent'] and result['inputText']=='来个知识游戏'
    await asyncio.wait_for(entered.wait(),.2)
    game_task=c.pet_game_task
    result=await pet.prepare_pet_turn(c,'退出游戏')
    assert result['forcedReply']=='已退出游戏。'
    await asyncio.wait_for(cancelled.wait(),.2)
    with pytest.raises(asyncio.CancelledError):
        await game_task
    game=next(body for endpoint,body in calls if endpoint=='game')
    cancel=next(body for endpoint,body in calls if endpoint=='status')
    assert game['reference']=='冰遇热融化成水。'
    assert cancel['cancelGameEventId']==game['eventId'] and cancel['gameToken']==game['gameToken']
    assert cancel['expectedChildId']==settings['childId']
    show.assert_not_awaited();speak.assert_not_awaited()


@pytest.mark.asyncio
async def test_prepared_game_speaks_acknowledged_question_without_inventing_input(monkeypatch):
    c=conn(pet_policy_task=SimpleNamespace(done=lambda:False))
    settings={'bound':True,'allowed':True,'childId':'c'*32,'version':'v','gameRequest':True,'gameToken':'t'*32}
    monkeypatch.setattr(pet,'request',AsyncMock(side_effect=[settings,{'challengeId':'q'*32,'title':'知识互动','text':'冰遇热会变成什么？'}]))
    monkeypatch.setattr(pet,'sync_pet_display_name',AsyncMock())
    show=AsyncMock(return_value=True);speak=AsyncMock();trace=AsyncMock()
    monkeypatch.setattr(pet,'show_challenge',show)
    monkeypatch.setattr('core.handle.receiveAudioHandle.startToChat',speak)
    monkeypatch.setattr(pet.learning_trace,'record',trace)
    await pet.prepare_pet_turn(c,'来个知识游戏')
    await c.pet_game_task
    show.assert_awaited_once()
    assert speak.call_args.args==(c,'')
    assert speak.call_args.kwargs['monitor_policy']['forcedReply']=='冰遇热会变成什么？'
    assert trace.call_args.args[1:3]==('来个知识游戏','AUDIO')


@pytest.mark.asyncio
async def test_game_exit_cannot_restore_lesson_after_learning_consent_or_version_changes(monkeypatch):
    c=conn(pet_card_active=True,pet_visible_challenge='q'*32,
           pet_saved_card={'id':'old','pages':['不应恢复的内容']},pet_saved_mode={'kind':'lesson'},
           pet_saved_policy_version='old',pet_settings={'bound':True,'educationAllowed':False,'version':'new'})
    screen=AsyncMock(return_value=True)
    monkeypatch.setattr('core.handle.educationHandle._rpc',screen)
    await pet.restore_card(c)
    screen.assert_awaited_once_with(c,'self.education.clear_card',{})
    assert c.education_mode=={} and c.pet_visible_challenge==''


@pytest.mark.asyncio
@pytest.mark.parametrize('name,accepted', [('self.education.clear_card',True),
    ('self.education.show_card',True),('self.education.show_card',False)])
async def test_only_acknowledged_replacement_removes_the_visible_answer_context(name,accepted):
    import json
    from core.handle.educationHandle import _rpc
    client=MCPClient();await client.set_ready(True)
    async def send(text):
        payload=json.loads(text)['payload']
        await client.resolve_call_result(payload['id'],{'content':[{'type':'text','text':'true' if accepted else 'false'}]})
    c=conn(mcp_client=client,websocket=SimpleNamespace(send=send),
           pet_card_active=True,pet_visible_challenge='old-question')
    arguments={'card':json.dumps({'id':'new-lesson','pages':['新课程']})} if name.endswith('show_card') else {}
    assert await _rpc(c,name,arguments) is accepted
    assert c.pet_visible_challenge==('' if accepted else 'old-question')
    assert c.pet_card_active is (not accepted)


@pytest.mark.asyncio
async def test_completed_receipt_opens_one_card_without_advancing_lesson(monkeypatch):
    c=conn(last_education_card={'id':'lesson-card','pages':['原题']},education_mode={'kind':'lesson','runId':'run','stepIndex':1})
    monkeypatch.setattr(pet,'rpc',AsyncMock(side_effect=[{'status':'STARTED'},{'status':'COMPLETED'}]))
    request=AsyncMock(side_effect=[{}, {'challengeId':'c'*32,'title':'知识互动','text':'题目','reply':'来试试'}]);monkeypatch.setattr(pet,'request',request)
    from core.handle import educationHandle as edu
    screen=AsyncMock(return_value=True);monkeypatch.setattr(edu,'_rpc',screen)
    item={'id':'a'*32,'foodId':'apple'}
    animation=await pet.feed(c,item,1)
    result=await pet.prepare_feed_knowledge(c,item,animation['feedReceipt'],1)
    assert result['forcedReply']=='题目' and c.pet_saved_mode['stepIndex']==1
    assert c.education_mode=={}
    assert c.pet_visible_challenge == 'c'*32
    assert request.call_args.args[2]['status']=='COMPLETED'
    await pet.restore_card(c);assert screen.call_args.args[1]=='self.education.show_card';assert '原题' in screen.call_args.args[2]['card']
    assert c.education_mode['stepIndex']==1
    assert not c.pet_card_active
    assert c.pet_visible_challenge == ''


@pytest.mark.asyncio
async def test_failed_question_display_does_not_open_answer_context(monkeypatch):
    c=conn(education_mode={'kind':'lesson','stepIndex':1})
    monkeypatch.setattr(pet,'rpc',AsyncMock(return_value={'status':'COMPLETED'}))
    monkeypatch.setattr(pet,'request',AsyncMock(return_value={'challengeId':'c'*32,'title':'知识互动','text':'题目'}))
    monkeypatch.setattr('core.handle.educationHandle._rpc',AsyncMock(return_value=False))
    item={'id':'a'*32,'foodId':'apple'}
    animation=await pet.feed(c,item,1)
    result=await pet.prepare_feed_knowledge(c,item,animation['feedReceipt'],1)
    assert '设备未确认显示' in result['forcedReply']
    assert c.pet_visible_challenge=='' and not c.pet_card_active
    assert c.education_suspended_mode['stepIndex']==1


@pytest.mark.asyncio
@pytest.mark.parametrize('active', [True, False])
async def test_next_turn_reports_only_the_visible_question(monkeypatch, active):
    c=conn(pet_card_active=active,pet_visible_challenge='c'*32,pet_policy_task=SimpleNamespace(done=lambda:False))
    request=AsyncMock(return_value={'bound':True,'allowed':True})
    monkeypatch.setattr(pet,'request',request)
    monkeypatch.setattr(pet,'sync_pet_display_name',AsyncMock())
    await pet.prepare_pet_turn(c,'我喜欢画画')
    assert request.call_args.args[2]['visibleChallengeId']==('c'*32 if active else '')


@pytest.mark.asyncio
async def test_completed_food_without_authorized_knowledge_keeps_explicit_status(monkeypatch):
    c=conn()
    monkeypatch.setattr(pet,'rpc',AsyncMock(return_value={'status':'COMPLETED'}))
    monkeypatch.setattr(pet,'request',AsyncMock(return_value={'reply':'谢谢这份虚拟食物！'}))
    item={'id':'a'*32,'foodId':'apple'}
    animation=await pet.feed(c,item,1)
    result=await pet.prepare_feed_knowledge(c,item,animation['feedReceipt'],1)
    assert result['forcedReply'] and c.pet_knowledge_state['reason']=='AUTHORIZATION_REQUIRED'


@pytest.mark.asyncio
async def test_unknown_reconnect_queries_status_without_replay_or_repeated_notice(monkeypatch):
    c=conn();rpc=AsyncMock(return_value={'status':'UNKNOWN'});request=AsyncMock(return_value={})
    monkeypatch.setattr(pet,'rpc',rpc);monkeypatch.setattr(pet,'request',request)
    assert (await pet.feed(c,{'id':'a'*32,'foodId':'apple','status':'UNKNOWN'},1))['superseded']
    assert rpc.call_args.args[1]=='self.pet.status';assert request.call_args.args[2]['status']=='UNKNOWN'


@pytest.mark.asyncio
async def test_no_device_capability_is_proven_not_started(monkeypatch):
    assert await pet.rpc(conn(mcp_client=None),'self.pet.feed',{})=={'status':'NOT_STARTED'}


def test_output_boundaries_and_standalone_history_are_parent_scoped():
    c=conn(pet_settings={'corePattern':'只有我爱你','blockedTopics':['SCARY'],'topicPatterns':{'SCARY':'鬼故事'},
        'standalone':True,'bound':True,'allowed':True,'childId':'child','version':2,'prompt':'pet'})
    assert not pet.text_allowed(c,'只有我爱你') and not pet.text_allowed(c,'鬼故事')
    assert pet.text_allowed(c,'一起了解身体安全，向信任的大人求助。')
    p=pet.standalone_policy(c,'你好');assert p['ephemeralChat'] and p['record'] is False
    c.pet_settings['allowed']=False;assert pet.standalone_policy(c,'你好') is None


@pytest.mark.asyncio
async def test_food_basket_replaces_stale_strokes_with_an_expiring_icon_card(monkeypatch):
    c=conn();monkeypatch.setattr(pet,'request',AsyncMock(return_value={'bound':True,'allowed':True,'handled':True,'version':1,
        'foods':[{'id':'apple','name':'苹果','quantity':2,'image':'/pet/foods/apple.png'}], 'reply':'食物篮里有苹果2份。','inputText':'查看实物栏（按食物篮指令理解）'}))
    from core.handle import educationHandle as edu
    screen=AsyncMock(return_value=True);monkeypatch.setattr(edu,'_rpc',screen)
    result=await pet.prepare_pet_turn(c,'查看实物栏')
    assert '食物篮' in result['inputText'];assert 'autoCloseMs' in screen.call_args.args[2]['card']
    assert '苹果 2份' in screen.call_args.args[2]['card']
    import json
    card=json.loads(screen.call_args.args[2]['card'])
    assert card['foods']==[{'id':'apple','quantity':2}]
    assert 'image' not in card['foods'][0] and not card['strokeData']
    c.pet_policy_task.cancel()
