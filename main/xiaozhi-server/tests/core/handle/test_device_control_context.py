import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.utils.device_control_context import remember_setting, take_setting_context, setting_followup, setting_candidate
from core.handle.monitorHandle import prepare_monitor_turn
from core.handle import petHandle, educationHandle


@pytest.mark.parametrize('text', ['调到百分之百。', '那就调到百分之七十', '请调成30%', '元崽，请设为五十吧',
                                '调到60%调到60%，。', '调到60%调到60%调到60%', '请调到60%，请调到60%。'])
def test_verified_readback_context_resolves_only_the_immediate_setting_followup(text):
    conn = SimpleNamespace(session_id='session')
    remember_setting(conn, 'VOLUME', at=100)
    assert setting_followup(text)
    assert take_setting_context(conn, text, at=129) == 'VOLUME'
    assert take_setting_context(conn, text, at=129) is None


@pytest.mark.parametrize('text', ['调到60%调到70%', '调到60%，不要调到60%', '不要调到60%不要调到60%'])
def test_conflicting_or_negated_retries_cannot_inherit_a_write_target(text):
    conn = SimpleNamespace(session_id='session')
    remember_setting(conn, 'VOLUME', at=100)
    assert not setting_followup(text)
    assert take_setting_context(conn, text, at=110) is None


@pytest.mark.parametrize('text', ['不要调到100', '调到100是什么意思', '他说调到70', '他说“调到70”',
                                 '调到70吗', '百分之七十', '我的答案是70', '讲一个故事'])
def test_negations_questions_stories_and_learning_answers_do_not_inherit_a_hardware_target(text):
    conn = SimpleNamespace(session_id='session')
    remember_setting(conn, 'VOLUME', at=100)
    assert not setting_followup(text)
    assert take_setting_context(conn, text, at=110) is None
    assert take_setting_context(conn, text, at=111) is None


@pytest.mark.parametrize('mode', ['expired', 'future', 'other_session', 'unverified'])
def test_stale_or_unverified_context_cannot_change_hardware(mode):
    conn = SimpleNamespace(session_id='session')
    remember_setting(conn, 'BRIGHTNESS', at=100)
    now = 131 if mode == 'expired' else 99 if mode == 'future' else 110
    if mode == 'other_session':
        conn.session_id = 'new-session'
    elif mode == 'unverified':
        conn.voice_setting_context = {'kind': 'VOLUME', 'at': 100, 'session_id': 'session'}
    assert take_setting_context(conn, '调到70', at=now) is None


@pytest.mark.parametrize('text', ['六十', '60%', '百分之六十', '六十吧'])
@pytest.mark.parametrize('asked', [False, True])
def test_bare_values_require_a_real_hardware_prompt_not_just_an_earlier_query(text, asked):
    conn = SimpleNamespace(session_id='session')
    remember_setting(conn, 'VOLUME', at=100, value_requested=asked)
    result=take_setting_context(conn, text, at=110)
    assert result == ({'kind':'VOLUME','valueRequested':True} if asked else None)
    assert take_setting_context(conn, text, at=111) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('text,context,value', [('调到百分之百。','VOLUME',100),
    ('六十',{'kind':'VOLUME','valueRequested':True},60)])
async def test_manager_payload_keeps_the_actual_words_separate_from_the_typed_control_target(text,context,value):
    conn = SimpleNamespace(read_config_from_api=True, device_id='30:ed:a0:2b:76:d0', session_id='session',
                           config={'manager-api': {'url': 'http://manager', 'secret': 'test'}})
    response = MagicMock()
    response.json.return_value = {'code': 0, 'data': {'protected': True, 'record': False,
        'deviceAction': {'kind': 'VOLUME', 'value': value}}}
    with patch('core.handle.monitorHandle.httpx.AsyncClient') as client:
        post = AsyncMock(return_value=response)
        client.return_value.__aenter__.return_value.post = post
        policy = await prepare_monitor_turn(conn, text, control_context=context)
    payload = post.call_args.kwargs['json']
    assert payload['content'] == policy['inputText'] == text
    assert payload['controlContext'] == context
    assert policy['record'] is False and policy['deviceAction']['value'] == value


@pytest.mark.asyncio
async def test_pet_gate_receives_the_same_typed_target_without_rewriting_speech(monkeypatch):
    conn = SimpleNamespace(read_config_from_api=True, need_bind=False, session_id='session',
                           device_id='30:ed:a0:2b:76:d0', config={})
    request = AsyncMock(return_value={'bound': False})
    monkeypatch.setattr(petHandle, 'request', request)
    assert await petHandle.prepare_pet_turn(conn, '调到百分之百。', control_context='VOLUME') is None
    assert request.call_args.args[2]['text'] == '调到百分之百。'
    assert request.call_args.args[2]['controlContext'] == 'VOLUME'


@pytest.mark.asyncio
async def test_targetless_settings_in_a_lesson_are_never_submitted_for_grading(monkeypatch):
    conn = SimpleNamespace(read_config_from_api=True, need_bind=False, session_id='session',
        device_id='30:ed:a0:2b:76:d0', config={}, education_mode={'kind': 'lesson', 'runId': 'a' * 32})
    request = AsyncMock()
    monkeypatch.setattr(educationHandle, '_request', request)
    monkeypatch.setattr(educationHandle.learning_trace, 'record', AsyncMock())
    assert await educationHandle.prepare_education_turn(conn, '调到百分之百。') is None
    request.assert_not_awaited()


@pytest.mark.parametrize('text', ['像这营调到百分之百。', '调到60%调到70%'])
def test_unclear_settings_are_not_learning_answers_and_are_not_authorized_to_write(text):
    assert setting_candidate(text)
    assert not setting_followup(text)
    assert not setting_candidate('我的答案是调到60%')


@pytest.mark.asyncio
async def test_router_forwards_verified_context_and_keeps_raw_recognition(monkeypatch):
    import core.handle.receiveAudioHandle as receive
    conn = SimpleNamespace(need_bind=False, client_is_speaking=False, current_speaker=None,
        read_config_from_api=True, introduced_speakers=set(), education_mode={}, session_id='session',
        config={}, logger=MagicMock())
    remember_setting(conn, 'VOLUME')
    gate = AsyncMock(return_value=None)
    monkeypatch.setattr(petHandle, 'prepare_pet_turn', gate)
    monkeypatch.setattr(petHandle, 'standalone_policy', MagicMock(return_value=None))
    monkeypatch.setattr(receive, 'prepare_education_turn', AsyncMock(return_value=None))
    policy = {'protected': True, 'record': False, 'deviceAction': {'kind': 'VOLUME', 'value': 100}}
    monitor = AsyncMock(return_value=policy)
    monkeypatch.setattr(receive, 'prepare_monitor_turn', monitor)
    display = AsyncMock()
    submit = MagicMock()
    monkeypatch.setattr(receive, 'send_stt_message', display)
    monkeypatch.setattr(receive, 'submit_monitor_turn', submit)
    await receive.startToChat(conn, json.dumps({'content': '调到百分之百。', 'language': 'zh'}, ensure_ascii=False))
    assert gate.call_args.args[1] == monitor.call_args.args[1] == '调到百分之百。'
    assert gate.call_args.kwargs['control_context'] == monitor.call_args.kwargs['control_context'] == 'VOLUME'
    display.assert_awaited_once_with(conn, '调到百分之百。')
    assert submit.call_args.args[2] is policy
    assert conn.voice_setting_context is None


@pytest.mark.asyncio
async def test_bare_hardware_value_after_an_actual_prompt_cannot_enter_lesson_grading(monkeypatch):
    import core.handle.receiveAudioHandle as receive
    conn = SimpleNamespace(need_bind=False, client_is_speaking=False, current_speaker=None,
        read_config_from_api=True, introduced_speakers=set(), education_mode={'kind':'lesson'}, session_id='session',
        config={}, logger=MagicMock())
    remember_setting(conn, 'VOLUME', value_requested=True)
    monkeypatch.setattr(petHandle, 'prepare_pet_turn', AsyncMock(return_value=None))
    monkeypatch.setattr(petHandle, 'standalone_policy', MagicMock(return_value=None))
    grade = AsyncMock(return_value=None)
    monkeypatch.setattr(receive, 'prepare_education_turn', grade)
    monitor = AsyncMock(return_value={'protected':True,'record':False,'silent':True})
    monkeypatch.setattr(receive, 'prepare_monitor_turn', monitor)
    monkeypatch.setattr(receive, 'submit_monitor_turn', MagicMock())
    await receive.startToChat(conn, '六十')
    grade.assert_not_awaited()
    assert monitor.call_args.args[1]=='六十'
    assert monitor.call_args.kwargs['control_context']=={'kind':'VOLUME','valueRequested':True}
