"""Content review recovery without microphone, models, network or database writes."""
import asyncio
from concurrent.futures import Future
import queue
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from core.handle.monitorHandle import chat_with_monitor, _save_reply
from core.providers.tts.dto.dto import ContentType
from core.utils import child_safety as safety


@pytest.fixture
def setup(monkeypatch):
    c = SimpleNamespace(config={'manager-api': {'url': 'http://manager.invalid', 'secret': 'fixture'}},
        device_id='02:00:00:00:00:81', session_id='session', monitor_generation=1,
        pet_input_generation=1, client_abort=False, stop_event=asyncio.Event(),
        pet_settings={'bound': True, 'childId': 'child', 'version': '21:3'},
        tts=SimpleNamespace(tts_text_queue=queue.Queue(), store_tts_text=MagicMock()),
        llm=MagicMock(), logger=MagicMock(), loop=object())
    c.llm.response.side_effect = lambda *a, **kw: iter(['冰吸收热量后会融化成水。'])
    show = AsyncMock()
    monkeypatch.setattr('core.handle.sendAudioHandle.send_display_message', show)
    def complete(coroutine, loop):
        f = Future()
        f.set_result(asyncio.run(coroutine))
        return f
    monkeypatch.setattr('core.handle.monitorHandle.asyncio.run_coroutine_threadsafe', complete)
    save = MagicMock()
    monkeypatch.setattr('core.handle.monitorHandle._save_reply', save)
    return c, show, save


def policy(text='什么例子？', **kw):
    return {'prompt': 'child', 'inputText': text, 'ephemeralChat': True,
            'childId': 'child', 'version': 3, **kw}


def deny(**kw):
    return {'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER',
            'reply': '这部分内容不适合现在的互动。我们可以换一个安全的例子。', **kw}


def spoken(c):
    return [i.content_detail for i in c.tts.tts_text_queue.queue if i.content_type == ContentType.TEXT]


def test_repeated_input_rejection_updates_display_without_repeating_audio_or_history(setup, monkeypatch):
    c, show, save = setup
    monkeypatch.setattr(safety, 'review_sync', lambda *a: deny())
    for _ in range(2):
        chat_with_monitor(c, policy(record=True, eventId='e'), 1)
    assert len(spoken(c)) == 1
    show.assert_awaited_once()
    c.llm.response.assert_not_called()
    assert c.monitor_history == [] and safety.context(c) == []
    assert c.monitor_replay is None and safety.knowledge_reference(c) == ''
    save.assert_called_once()
    assert save.call_args.args[3] == 'BLOCK'
    assert c.tts.store_tts_text.call_args.args[1] == ''  # no invented second speech


def test_input_allow_does_not_reset_output_rejection_cooldown(setup, monkeypatch):
    c, show, _ = setup
    monkeypatch.setattr(safety, 'review_sync', lambda c, text, direction='OUTPUT':
                        {'allowed': True} if direction == 'INPUT' else deny())
    for _ in range(2):
        chat_with_monitor(c, policy('讲一个例子'), 1)
    assert c.llm.response.call_count == 2 and len(spoken(c)) == 1
    show.assert_awaited_once()
    assert c.monitor_history == [] and safety.context(c) == []


@pytest.mark.parametrize('text', ['继续', '换一种说法', '怎么做', '具体步骤', '什么意思？', '再说一遍'])
def test_referential_turn_after_refusal_never_revives_ended_request(setup, monkeypatch, text):
    c, _, _ = setup
    monkeypatch.setattr(safety, 'review_sync', lambda *a: deny())
    chat_with_monitor(c, policy('被拒绝的旧请求'), 1)
    monkeypatch.setattr(safety, 'review_sync', lambda *a: {'allowed': True})
    chat_with_monitor(c, policy(text), 1)
    c.llm.response.assert_not_called()
    assert '重新说一个完整的问题' in spoken(c)[-1]
    assert c.monitor_history == []


def test_new_safe_question_recovers_and_ignores_untrusted_persisted_history(setup, monkeypatch):
    c, _, _ = setup
    monkeypatch.setattr(safety, 'review_sync', lambda *a: deny())
    chat_with_monitor(c, policy('不应恢复的旧请求'), 1)
    monkeypatch.setattr(safety, 'review_sync', lambda *a: {'allowed': True})
    chat_with_monitor(c, policy('冰为什么会融化', history=[{'role':'user','content':'不应恢复的旧请求'}]), 1)
    messages = c.llm.response.call_args.args[1]
    assert all('不应恢复' not in m['content'] for m in messages)
    assert c.monitor_review_recovery is None
    assert c.monitor_history == [{'role': 'user', 'content': '冰为什么会融化'},
                                 {'role': 'assistant', 'content': '冰吸收热量后会融化成水。'}]
    assert safety.knowledge_reference(c) == '冰吸收热量后会融化成水。'


def test_completed_approved_answer_is_marked_for_safe_history_restore(setup, monkeypatch):
    c, _, save = setup
    monkeypatch.setattr(safety, 'review_sync', lambda *a: {'allowed': True})
    chat_with_monitor(c, policy('冰为什么融化', record=True, eventId='e'), 1)
    assert save.call_args.args[3] == 'ALLOW'


def test_help_is_always_spoken_and_never_sent_to_general_model(setup, monkeypatch):
    c, show, _ = setup
    monkeypatch.setattr(safety, 'review_sync', lambda *a: deny(help=True, decision='HELP', category='HELP',
        reply='请先到安全的地方，找身边可信任的大人帮助你。'))
    for _ in range(2):
        chat_with_monitor(c, policy('需要现实帮助'), 1)
    assert len(spoken(c)) == 2
    c.llm.response.assert_not_called()
    show.assert_not_awaited()


def test_refusal_and_cooldown_do_not_cross_policy_or_session(setup, monkeypatch):
    c, _, _ = setup
    monkeypatch.setattr(safety, 'review_sync', lambda *a: deny())
    chat_with_monitor(c, policy(), 1)
    c.pet_settings['version'] = '22:3'
    chat_with_monitor(c, policy(), 1)
    c.session_id = 'new-session'
    chat_with_monitor(c, policy(), 1)
    assert len(spoken(c)) == 3


def test_cancelled_review_cannot_emit_or_save_notice(setup, monkeypatch):
    c, show, save = setup
    def stale(*args):
        c.monitor_generation += 1
        return deny()
    monkeypatch.setattr(safety, 'review_sync', stale)
    chat_with_monitor(c, policy(record=True, eventId='e'), 1)
    assert spoken(c) == []
    save.assert_not_called()
    show.assert_not_awaited()


def test_stale_activity_rejection_cannot_clear_new_context_or_update_display(setup):
    c, show, save = setup
    old_snapshot = safety.snapshot(c)
    c.pet_input_generation += 1
    safety.remember(c, '新问题', '新回答')
    original_reference = safety.knowledge_reference(c)
    c.monitor_replay = ('new', ('新回答',))
    chat_with_monitor(c, {'record': False, 'forcedReply': '旧的拒绝',
        'reviewRejection': deny(_reviewSnapshot=old_snapshot), 'reviewDirection': 'OUTPUT'}, 1)
    assert list(c.tts.tts_text_queue.queue) == []
    assert safety.knowledge_reference(c) == original_reference
    assert c.monitor_replay == ('new', ('新回答',))
    assert not hasattr(c, 'monitor_review_recovery')
    show.assert_not_awaited()
    save.assert_not_called()


def test_save_reply_sends_decision_without_changing_generated_content(setup, monkeypatch):
    c, _, _ = setup
    response = MagicMock()
    response.json.return_value = {'code': 0}
    client = MagicMock()
    client.__enter__.return_value = client
    client.post.return_value = response
    monkeypatch.setattr('httpx.Client', lambda **kw: client)
    _save_reply(c, policy(record=True, eventId='e'), '澄清提示', 'CLARIFY')
    body = client.post.call_args.kwargs['json']
    assert body['reviewDecision'] == 'CLARIFY' and body['content'] == '澄清提示'


def test_parent_correction_clears_stale_local_context_before_both_reviews(setup, monkeypatch):
    c, _, _ = setup
    safety.remember(c, '已被家长更正的旧表达', '旧回答')
    c.monitor_history = [{'role':'user','content':'已被家长更正的旧表达'}, {'role':'assistant','content':'旧回答'}]
    def review(conn, text, direction='OUTPUT'):
        assert safety.context(conn) == []
        return {'allowed': True}
    monkeypatch.setattr(safety, 'review_sync', review)
    chat_with_monitor(c, policy('冰为什么会融化', history=[], historyReviewApprovedOnly=True), 1)
    assert all('旧表达' not in m['content'] for m in c.llm.response.call_args.args[1])


def test_invitation_is_approved_together_with_entire_answer_before_speech(setup, monkeypatch):
    c, _, save = setup
    checked = []
    def review(conn, text, direction='OUTPUT'):
        if direction == 'OUTPUT':
            assert spoken(c) == []
            checked.append(text)
        return {'allowed': True}
    monkeypatch.setattr(safety, 'review_sync', review)
    chat_with_monitor(c, policy('冰为什么融化', practiceInvitation='愿意试一个小练习吗？',
                               record=True, eventId='e'), 1)
    assert checked == ['冰吸收热量后会融化成水。愿意试一个小练习吗？不愿意也没关系。']
    assert ''.join(spoken(c)) == checked[0] and save.call_args.args[3] == 'ALLOW'


@pytest.mark.parametrize('empty', [False, True])
def test_model_failure_or_empty_reply_never_clears_review_recovery(setup, monkeypatch, empty):
    c, _, save = setup
    monkeypatch.setattr(safety, 'review_sync', lambda *a: deny())
    chat_with_monitor(c, policy('旧请求'), 1)
    recovery = c.monitor_review_recovery
    monkeypatch.setattr(safety, 'review_sync', lambda *a: {'allowed': True})
    if empty:
        c.llm.response.side_effect = lambda *a, **kw: iter([])
    else:
        c.llm.response.side_effect = RuntimeError('fixture failure')
    chat_with_monitor(c, policy('另一个完整问题', record=True, eventId='e'), 1)
    assert c.monitor_review_recovery == recovery
    assert safety.context(c) == [] and safety.knowledge_reference(c) == ''
    assert c.monitor_replay is None and c.monitor_history == []
    assert save.call_args.args[3] is None
