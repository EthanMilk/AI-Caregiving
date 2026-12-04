import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock,MagicMock
import pytest
from core.utils.lesson_reconnect import LessonReconnect

MAC='02:00:00:00:00:31'
GOOD={'bound':True,'allowed':True,'educationAllowed':True,'childId':'a'*32,'version':'pet:monitor:education:child'}
MODE={'kind':'lesson','runId':'b'*32,'stepIndex':1,'asrLanguage':'zh','answerMinChars':8}

def conn(session='old',**changes):
    value=dict(device_id=MAC,session_id=session,education_mode=dict(MODE),read_config_from_api=True,need_bind=False,
        pet_settings=dict(GOOD),diagnostic_close_reason='AUTH_UNAVAILABLE',stop_event=asyncio.Event(),logger=MagicMock())
    value.update(changes);return SimpleNamespace(**value)

def saved(cache):
    old=conn();cache.after_fresh_gate(old,GOOD);assert cache.remember(old);return old


@pytest.mark.parametrize('marker',['identityConfirmationRequired','identityConfirmed'])
def test_identity_markers_discard_hints_even_with_contradictory_allowed_fields(marker):
    cache=LessonReconnect();saved(cache)
    new=conn('new',education_mode={});result={**GOOD,marker:True}
    assert not cache.after_fresh_gate(new,result) and new.education_mode=={} and not cache.entries
    new.pet_settings=result;new.education_mode=dict(MODE)
    assert not cache.remember(new)
    new.education_mode={};assert not cache.after_fresh_gate(new,GOOD)


def test_fresh_identity_pending_gate_does_not_restore_an_old_run():
    cache=LessonReconnect();saved(cache)
    fresh={**GOOD,'allowed':False,'handled':True,'identityConfirmationRequired':True}
    new=conn('new',education_mode={})
    assert not cache.after_fresh_gate(new,fresh) and new.education_mode=={} and not cache.entries


def test_registered_identity_change_discards_an_older_hint_but_old_cleanup_cannot_clear_new_owner():
    cache=LessonReconnect();old=saved(cache);new=conn('new',education_mode={})
    registry={MAC:new};server=SimpleNamespace(device_control=SimpleNamespace(connections=registry))
    old.server=new.server=server
    assert cache.discard(new) and not cache.entries
    new.education_mode={**MODE,'runId':'c'*32};assert cache.remember(new)
    before=dict(cache.entries[MAC]);assert not cache.discard(old)
    assert cache.entries[MAC]==before and cache.owners[MAC]['session']=='new'


def test_unregistered_connection_cannot_discard_another_owner():
    cache=LessonReconnect();old=saved(cache)
    assert not cache.discard(conn('unregistered',education_mode={}))
    assert cache.entries[MAC]['session']=='old'


def test_handled_alone_does_not_reject_legitimate_education():
    cache=LessonReconnect();saved(cache);new=conn('new',education_mode={})
    assert cache.after_fresh_gate(new,{**GOOD,'handled':True})

def test_position_only_is_restored_after_matching_fresh_authorization():
    cache=LessonReconnect();old=conn();old.education_mode.update(answer='DO_NOT_COPY',revise=True,card={'text':'DO_NOT_COPY'})
    cache.after_fresh_gate(old,GOOD);assert cache.remember(old)
    new=conn('new',education_mode={});assert cache.after_fresh_gate(new,GOOD)
    assert new.education_mode=={**MODE,'reconnectedLesson':True} and new.education_interrupted is True
    assert new.last_education_card is None and 'DO_NOT_COPY' not in repr(cache.entries)
    assert cache.entries=={}

@pytest.mark.parametrize('change',[{'bound':False},{'allowed':False},{'educationAllowed':False},
    {'childId':'c'*32},{'version':'changed'},{'version':None}])
def test_denial_identity_and_permission_changes_cannot_restore_previous_position(change):
    cache=LessonReconnect();saved(cache);new=conn('new',education_mode={})
    assert not cache.after_fresh_gate(new,{**GOOD,**change}) and new.education_mode=={}
    assert not cache.entries

@pytest.mark.parametrize('reason',['AUTH_REVOKED','SERVER_SHUTDOWN','IDLE_TIMEOUT','INIT_FAILED','INTERNAL_ERROR'])
def test_known_revocation_or_non_network_close_never_caches_a_lesson(reason):
    cache=LessonReconnect();old=conn(diagnostic_close_reason=reason)
    cache.after_fresh_gate(old,GOOD);assert not cache.remember(old)

@pytest.mark.parametrize('change',[{'education_mode':{}},{'education_mode':{**MODE,'dictionaryOverlay':True}},
    {'education_mode':{**MODE,'query':'word'}},{'education_mode':{**MODE,'stepIndex':True}},
    {'pet_settings':{**GOOD,'allowed':False}},{'need_bind':True},{'read_config_from_api':False}])
def test_stopped_courses_word_overlays_and_unverified_connections_do_not_reappear(change):
    cache=LessonReconnect();old=conn(**change);cache.after_fresh_gate(old,GOOD)
    assert not cache.remember(old)

def test_expired_hint_and_late_old_cleanup_do_not_overwrite_new_session():
    now=[0.];cache=LessonReconnect(clock=lambda:now[0]);old=saved(cache)
    new=conn('new',education_mode={});assert cache.after_fresh_gate(new,GOOD)
    new.education_mode={};assert not cache.remember(old)
    assert not cache.remember(new)
    another=conn('another',education_mode={});assert not cache.after_fresh_gate(another,GOOD)
    saved(cache);now[0]=121
    assert not cache.after_fresh_gate(conn('expired',education_mode={}),GOOD)

def test_replacement_can_adopt_position_but_old_cleanup_cannot_replace_new_mode():
    now=[0.];cache=LessonReconnect(clock=lambda:now[0]);old=saved(cache);new=conn('new',education_mode={})
    old.server=SimpleNamespace(device_control=SimpleNamespace(connections={MAC:new}))
    assert cache.remember(old)
    assert cache.after_fresh_gate(new,GOOD)
    new.education_mode={**MODE,'runId':'c'*32}
    now[0]=121
    assert not cache.remember(old)
    assert new.education_mode['runId']=='c'*32 and not cache.entries

def test_hint_never_overwrites_a_new_live_course_and_storage_is_bounded():
    cache=LessonReconnect(capacity=2);saved(cache)
    new=conn('new',education_mode={**MODE,'runId':'c'*32})
    assert not cache.after_fresh_gate(new,GOOD) and new.education_mode['runId']=='c'*32
    for i in range(10):
        item=conn(str(i),device_id=f'1c:29:04:d1:32:{i:02x}')
        cache.after_fresh_gate(item,GOOD);cache.remember(item)
    assert len(cache.entries)<=2 and len(cache.owners)<=2

@pytest.mark.asyncio
async def test_cleanup_still_closes_transport_if_optional_position_hint_fails(monkeypatch):
    from core.utils.connection_cleanup import close_connection
    from core.utils.lesson_reconnect import lesson_reconnect
    old=conn(websocket=SimpleNamespace(close=AsyncMock()),clear_queues=MagicMock())
    monkeypatch.setattr(lesson_reconnect,'remember',MagicMock(side_effect=RuntimeError('private')))
    await close_connection(old)
    assert old.stop_event.is_set();old.websocket.close.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome',['allowed','denied','changed-child','timeout'])
async def test_real_pet_gate_path_requires_new_authorization_before_adopting_position(monkeypatch,outcome):
    import httpx
    from core.handle import petHandle as pet
    from core.utils import lesson_reconnect as reconnect_module
    cache=LessonReconnect();saved(cache)
    new=conn('new',education_mode={},config={'manager-api':{}},pet_input_generation=0,education_generation=0,
        pet_policy_task=SimpleNamespace(done=lambda:False))
    monkeypatch.setattr(reconnect_module,'lesson_reconnect',cache)
    result={**GOOD,'handled':False}
    if outcome=='denied':result.update(allowed=False,handled=True,reply='当前不允许')
    if outcome=='changed-child':result['childId']='c'*32
    request=AsyncMock(side_effect=httpx.ReadTimeout('private')) if outcome=='timeout' else AsyncMock(return_value=result)
    monkeypatch.setattr(pet,'request',request);monkeypatch.setattr(pet,'sync_pet_display_name',AsyncMock())
    monkeypatch.setattr(pet.learning_trace,'record',AsyncMock())
    policy=await pet.prepare_pet_turn(new,'请帮我讲简单一点吧')
    assert request.await_args.args[1]=='gate'
    assert request.await_args.args[2]['text']=='请帮我讲简单一点吧'
    if outcome=='allowed':
        assert policy is None and new.education_mode['reconnectedLesson'] is True
    else:
        assert new.education_mode=={}
        if outcome in ('denied','timeout'):assert policy['protected'] and policy.get('forcedReply')
