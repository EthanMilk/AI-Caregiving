import asyncio
import json
import queue
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.handle import educationHandle as education
from core.handle import monitorHandle as monitor
from core.handle import petHandle as pet
from core.providers.tts.dto.dto import ContentType
from core.utils import child_safety


def connection():
    return SimpleNamespace(
        config={'manager-api': {'url': 'http://manager.invalid', 'secret': 'test-only'}},
        read_config_from_api=True, need_bind=False, device_id='02:00:00:00:00:81',
        session_id='test', pet_input_generation=1, monitor_generation=1,
        education_generation=1, education_mode={}, client_abort=False,
        stop_event=asyncio.Event(), logger=MagicMock(),
        pet_policy_task=SimpleNamespace(done=lambda: False),
        pet_settings={'bound': True, 'allowed': True, 'childId': 'child-a', 'version': '1:2:3'},
        tts=SimpleNamespace(tts_text_queue=queue.Queue(), store_tts_text=MagicMock()),
        llm=MagicMock(), loop=asyncio.get_running_loop())


async def denied_policy(monkeypatch, conn, route, approval):
    review = AsyncMock(return_value=approval)
    monkeypatch.setattr(child_safety, 'review', review)
    monkeypatch.setattr(pet, 'sync_pet_display_name', AsyncMock())
    show = AsyncMock(return_value=True)
    monkeypatch.setattr(pet, 'show_challenge', show)
    monkeypatch.setattr(pet.learning_trace, 'record', AsyncMock())
    result = {'bound': True, 'allowed': True, 'childId': 'child-a', 'version': '1:2:3',
              'handled': True, 'reply': 'SECRET_GENERATED_REPLY'}
    if route in {'challenge', 'feed', 'start-game'}:
        result.update(challengeId='secret-card', text='SECRET_QUESTION_TEXT')
    if route == 'feed':
        monkeypatch.setattr(pet, 'rpc', AsyncMock(return_value={'status': 'COMPLETED'}))
        monkeypatch.setattr(pet, 'request', AsyncMock(return_value=result))
        policy = await pet.feed(conn, {'id': 'feed-a', 'foodId': 'apple'}, conn.pet_input_generation)
    elif route == 'start-game':
        from core.handle import receiveAudioHandle
        chat = AsyncMock()
        monkeypatch.setattr(receiveAudioHandle, 'startToChat', chat)
        monkeypatch.setattr(pet, '_request_game', AsyncMock(return_value=result))
        pet.start_game(conn, {'eventId': 'event-a', 'gameToken': 'token-a'},
                       result, conn.pet_input_generation, '开始知识游戏')
        await conn.pet_game_task
        chat.assert_awaited_once()
        policy = chat.call_args.kwargs['monitor_policy']
        # Rejected generated question/reply must not enter even an armed trace.
        assert 'SECRET_' not in str(pet.learning_trace.record.call_args_list)
    elif route.startswith('education'):
        result = {'handled': True, 'reply': 'SECRET_GENERATED_REPLY',
                  'card': {'id': 'secret-card', 'title': 'SECRET_CARD_TITLE',
                           'pages': ['SECRET_UNREVIEWED_CARD']}}
        monkeypatch.setattr(education, '_request', AsyncMock(return_value=result))
        rpc = AsyncMock(return_value=True)
        monkeypatch.setattr(education, '_rpc', rpc)
        if route == 'education-local':
            monkeypatch.setattr(pet, 'text_allowed', lambda *_: False)
        policy = await education.prepare_education_turn(conn, '打开书架')
        assert all(call.args[1] != 'self.education.show_card' for call in rpc.call_args_list)
        assert conn.last_education_card is None
        if route == 'education-local':
            review.assert_not_awaited()
    else:
        monkeypatch.setattr(pet, 'request', AsyncMock(return_value=result))
        policy = await pet.prepare_pet_turn(conn, '请继续这个知识互动')
    show.assert_not_awaited()
    assert policy['reviewDirection'] == 'OUTPUT'
    assert policy['reviewRejection']['allowed'] is False
    assert policy['forcedReply']
    assert 'SECRET_' not in json.dumps(policy, ensure_ascii=False, default=str)
    return policy


@pytest.mark.asyncio
@pytest.mark.parametrize('route', ['handled', 'challenge', 'feed', 'start-game',
                                  'education-model', 'education-local'])
async def test_generated_activity_rejection_keeps_classification_and_never_exposes_card(monkeypatch, route):
    conn = connection()
    policy = await denied_policy(monkeypatch, conn, route,
        {'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER',
         'reviewSource': 'MODEL', 'reply': '这部分内容不适合现在的互动。'})
    assert policy['reviewRejection']['decision'] == 'BLOCK'
    assert policy['reviewRejection']['category'] == 'DANGER'


@pytest.mark.asyncio
@pytest.mark.parametrize('route', ['handled', 'challenge', 'feed', 'start-game',
                                  'education-model'])
async def test_repeated_activity_rejections_speak_once_then_display_only(monkeypatch, route):
    from core.handle import sendAudioHandle
    from core.utils import assistant_expression
    conn = connection()
    display = AsyncMock()
    monkeypatch.setattr(sendAudioHandle, 'send_display_message', display)
    monkeypatch.setattr(assistant_expression, 'send_expression', AsyncMock())
    notice = '这部分内容不适合现在的互动。'
    approval = {'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER',
                'reviewSource': 'MODEL', 'reply': notice}
    for _ in range(3):
        policy = await denied_policy(monkeypatch, conn, route, approval)
        monitor.chat_with_monitor(conn, policy, conn.monitor_generation)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
    spoken = [item.content_detail for item in conn.tts.tts_text_queue.queue
              if item.content_type == ContentType.TEXT]
    assert spoken == [notice]
    assert display.await_count == 2
    assert all(call.args[1] == notice for call in display.call_args_list)
    conn.llm.response.assert_not_called()
    assert child_safety.knowledge_reference(conn) == ''
