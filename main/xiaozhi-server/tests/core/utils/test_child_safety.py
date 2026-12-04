import asyncio
import json
import logging
import queue
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import httpx
import pytest
from core.utils import child_safety as safety
from core.handle.monitorHandle import chat_with_monitor
from core.providers.tts.dto.dto import ContentType


def connection():
    return SimpleNamespace(config={'manager-api': {'url': 'http://manager.invalid', 'secret': 'test'}},
        device_id='02:00:00:00:00:81', session_id='test', pet_input_generation=1, monitor_generation=1,
        stop_event=asyncio.Event(), client_abort=False,
        pet_settings={'bound': True, 'childId': 'child-a', 'version': '1:2:3'},
        tts=SimpleNamespace(tts_text_queue=queue.Queue(), store_tts_text=MagicMock()),
        llm=MagicMock(), logger=MagicMock())


def install(monkeypatch, handler):
    class Client:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def post(self, url, json, headers):
            request = httpx.Request('POST', url, json=json, headers=headers)
            response = handler(request)
            response.request = request
            return response
    monkeypatch.setattr(safety.httpx, 'AsyncClient', lambda **kw: Client())


@pytest.mark.asyncio
@pytest.mark.parametrize('outage',[False,True])
async def test_review_budget_is_scoped_to_the_current_task_and_restored(monkeypatch,outage):
    c=connection();task=asyncio.current_task();task._xiaozhi_safety_deadline=123.0
    class Client:
        def __init__(self,**kw):assert kw['timeout'].read==safety.REVIEW_TIMEOUT_SECONDS and kw['trust_env'] is False
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        async def post(self,url,**kw):
            assert task._xiaozhi_safety_deadline>asyncio.get_running_loop().time()
            if outage:raise httpx.ReadTimeout('bounded fixture outage')
            return httpx.Response(200,request=httpx.Request('POST',url),json={'code':0,'data':{'allowed':True,'version':'1:2:3'}})
    monkeypatch.setattr(safety.httpx,'AsyncClient',Client)
    assert (await safety.review(c,'普通课程讲解'))['allowed'] is (not outage)
    assert task._xiaozhi_safety_deadline==123.0
    del task._xiaozhi_safety_deadline


@pytest.mark.asyncio
async def test_version_and_recent_context_are_verified_and_bounded(monkeypatch):
    c = connection()
    for n in range(8): safety.remember(c, 'u' * 800, 'a' * 800)
    def handler(request):
        import json
        body = json.loads(request.content)
        assert body['version'] == '1:2:3'
        assert 0 < body['deadlineEpochMs'] - time.time_ns() // 1_000_000 <= 1000 * safety.REVIEW_TIMEOUT_SECONDS
        assert len(body['context']) == 6
        assert all(len(m['content']) <= 600 for m in body['context'])
        return httpx.Response(200, json={'code': 0, 'data': {'allowed': True, 'version': '1:2:3'}})
    install(monkeypatch, handler)
    assert (await safety.review(c, '正常的知识讲解'))['allowed']
    c.pet_settings['childId'] = 'child-b'
    assert safety.context(c) == []
    assert safety.knowledge_reference(c) == ''


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['outage', 'invalid', 'version', 'superseded', 'string', 'number', 'missing', 'bad-envelope'])
async def test_outage_malformed_or_stale_approval_never_releases_text(monkeypatch, mode):
    c = connection()
    def handler(request):
        if mode == 'outage': raise httpx.ReadTimeout('test')
        if mode == 'invalid': return httpx.Response(200, json={'code': 0, 'data': 'ALLOW'})
        if mode == 'superseded': c.pet_input_generation += 1
        if mode in ('string', 'number', 'missing', 'bad-envelope'):
            result = {'version': '1:2:3'}
            if mode != 'missing': result['allowed'] = 'true' if mode == 'string' else 1 if mode == 'number' else True
            return httpx.Response(200, json={'code': False if mode == 'bad-envelope' else 0, 'data': result})
        return httpx.Response(200, json={'code': 0, 'data': {'allowed': True, 'version': 'old' if mode == 'version' else '1:2:3'}})
    install(monkeypatch, handler)
    assert (await safety.review(c, '待检查文本'))['allowed'] is False


def test_output_requires_approval_of_each_cumulative_speech_unit(monkeypatch):
    c = connection()
    first = '先说一个正常句子。'
    later = '第二句话也需要先核对。'
    def stream(*a, **kw):
        yield first
        yield later
    c.llm.response.side_effect = stream
    seen = []
    def reject(conn, text, direction='OUTPUT'):
        if direction == 'INPUT': return {'allowed': True}
        seen.append(text)
        spoken = [i.content_detail for i in conn.tts.tts_text_queue.queue if i.content_type == ContentType.TEXT]
        if text == first:
            assert spoken == []
            return {'allowed': True}
        assert spoken == [first]
        return {'allowed': False, 'reply': '我们换一个安全的话题。'}
    monkeypatch.setattr(safety, 'review_sync', reject)
    chat_with_monitor(c, {'prompt': 'child', 'inputText': '问题', 'ephemeralChat': True}, 1)
    spoken = [i.content_detail for i in c.tts.tts_text_queue.queue if i.content_type == ContentType.TEXT]
    assert seen == [first, first + later]
    assert spoken == [first, '我们换一个安全的话题。']
    assert safety.context(c) == []
    assert safety.knowledge_reference(c) == ''


def test_approved_arithmetic_is_queued_directly_for_the_current_tts(monkeypatch):
    class ReviewedTTS(SimpleNamespace):
        accepts_reviewed_units = True

    c = connection()
    c.tts = ReviewedTTS(**vars(c.tts))
    approve = MagicMock(return_value={'allowed': True, 'arithmeticReply': '七。',
                                     '_reviewSnapshot': safety.snapshot(c)})
    monkeypatch.setattr(safety, 'review_sync', approve)
    chat_with_monitor(c, {'prompt': 'child', 'inputText': '三加四等于几', 'ephemeralChat': True,
                          '_allowArithmetic': True}, 1)
    approve.assert_called_once_with(c, '三加四等于几', 'INPUT', allow_arithmetic=True)
    c.llm.response.assert_not_called()
    units = [i for i in c.tts.tts_text_queue.queue if i.content_type == ContentType.REVIEWED_TEXT]
    assert len(units) == 1 and units[0].content_detail == '七。'
    assert units[0].review_snapshot == safety.snapshot(c)
    assert c.approved_arithmetic_audio == (units[0].sentence_id, '七。', units[0].review_snapshot)


def test_approved_conversation_is_available_for_source_bound_game(monkeypatch):
    c = connection(); c.llm.response.return_value = iter(['冰吸收热量后会融化成水。'])
    monkeypatch.setattr(safety, 'review_sync', lambda *a: {'allowed': True})
    chat_with_monitor(c, {'prompt': 'child', 'inputText': '冰为什么融化', 'ephemeralChat': True}, 1)
    assert safety.context(c)[-1]['content'] == '冰吸收热量后会融化成水。'


def test_rejected_turn_preserves_only_previously_approved_context_and_clears_reference():
    c = connection()
    safety.remember(c, '冰为什么融化', '冰吸收热量后会融化成水。')
    prior = list(safety.context(c))
    safety.remember(c, '不应进入后文的请求', '这部分内容不适合现在的互动。', approved=False)
    assert safety.context(c) == prior
    assert safety.knowledge_reference(c) == ''
    c.pet_settings['version'] = 'new-version'
    safety.remember(c, '旧资料不可跨版本', '暂不核对', approved=False)
    assert safety.context(c) == []
    assert safety.knowledge_reference(c) == ''


def test_rejection_notice_family_and_real_success(monkeypatch):
    c = connection()
    now = [100.0]
    monkeypatch.setattr(safety, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    rejection = {'allowed': False, 'category': 'DANGER', 'reply': '换个安全的问题。'}
    assert safety.rejection_notice(c, rejection, 'INPUT') == {'reply': '换个安全的问题。', 'speak': True}
    assert safety.rejection_notice(c, rejection, 'INPUT')['speak'] is False
    assert safety.rejection_notice(c, rejection, 'OUTPUT')['speak'] is False
    assert safety.rejection_notice(c, {**rejection, 'category': 'PRIVACY'}, 'INPUT')['speak'] is False
    # An input approval alone must not reset the output's rejection cooldown.
    safety.rejection_notice(c, {'allowed': True}, 'INPUT')
    assert safety.rejection_notice(c, rejection, 'OUTPUT')['speak'] is False
    safety.remember(c, '安全问题', '已通过审核的完整回答')
    assert safety.rejection_notice(c, rejection, 'OUTPUT')['speak'] is True
    now[0] += safety.REJECTION_COOLDOWN_SECONDS
    assert safety.rejection_notice(c, rejection, 'OUTPUT')['speak'] is True


@pytest.mark.parametrize('scope', ['childId', 'version', 'session'])
def test_rejection_notice_does_not_cross_a_child_version_or_session(scope):
    c = connection()
    rejection = {'allowed': False, 'category': 'DANGER'}
    assert safety.rejection_notice(c, rejection)['speak']
    assert not safety.rejection_notice(c, rejection)['speak']
    if scope == 'session':
        c.session_id = 'different-session'
    else:
        c.pet_settings[scope] = 'different'
    assert safety.rejection_notice(c, rejection)['speak']


@pytest.mark.parametrize('reason', ['help', 'clarify', 'unavailable'])
def test_help_is_always_audible_but_clarification_and_outages_are_deduplicated(reason):
    c = connection()
    result = {'allowed': False, 'reply': '安全的固定提示'}
    if reason == 'help':
        result.update(help=True, decision='HELP', category='HELP')
    elif reason == 'clarify':
        result.update(clarify=True, decision='CLARIFY', category='UNCLEAR')
    else:
        result.update(decision='UNAVAILABLE', category='UNAVAILABLE')
    assert safety.rejection_notice(c, result, 'INPUT')['speak']
    assert safety.rejection_notice(c, result, 'INPUT')['speak'] is (reason == 'help')
    assert safety.rejection_notice(c, result, 'INPUT')['reply'] == result['reply']


@pytest.mark.parametrize('mode', ['superseded', 'generation', 'stop', 'abort'])
def test_cancelled_or_stale_rejection_does_not_consume_current_turn_cooldown(mode):
    c = connection()
    result = {'allowed': False, 'category': 'DANGER', '_reviewSnapshot': safety.snapshot(c)}
    if mode == 'superseded':
        result['superseded'] = True
    elif mode == 'generation':
        c.monitor_generation += 1
    elif mode == 'stop':
        c.stop_event.set()
    else:
        c.client_abort = True
    assert safety.rejection_notice(c, result)['speak'] is False
    assert getattr(c, 'child_safety_notices', None) is None
    c.client_abort = False
    c.stop_event.clear()
    assert safety.rejection_notice(c, {'allowed': False, 'category': 'DANGER'})['speak'] is True


@pytest.mark.asyncio
async def test_clarification_stays_denied_and_records_classification_without_armed_trace(monkeypatch, caplog):
    c = connection()
    c.device_id = 'SECRET_DEVICE_MARKER'
    c.config['manager-api']['secret'] = 'SECRET_CREDENTIAL_MARKER'
    safety.remember(c, 'SECRET_CONTEXT_MARKER', '已通过的回答')
    def handler(request):
        body = json.loads(request.content)
        assert len(body['reviewId']) == 32
        return httpx.Response(200, json={'code': 0, 'data': {
            'allowed': False, 'help': False, 'clarify': True, 'decision': 'CLARIFY',
            'category': 'UNCLEAR', 'version': '1:2:3', 'reviewSource': 'LOCAL',
            'reviewId': body['reviewId'], 'reply': '可以再具体说一下想问什么。'}})
    install(monkeypatch, handler)
    with caplog.at_level(logging.INFO, logger=safety.__name__):
        result = await safety.review(c, 'SECRET_INPUT_MARKER', 'INPUT')
    assert result['allowed'] is False and result['clarify'] is True
    assert result['_reviewSnapshot'] == safety.snapshot(c)
    event = json.loads(next(r.message.split('child_content_review ', 1)[1]
                          for r in caplog.records if 'child_content_review ' in r.message))
    assert event['decision'] == 'CLARIFY' and event['category'] == 'UNCLEAR'
    assert event['direction'] == 'INPUT' and event['reviewSource'] == 'LOCAL'
    assert event['versionMatch'] is True
    assert event['textChars'] == len('SECRET_INPUT_MARKER')
    for marker in ['SECRET_DEVICE_MARKER', 'SECRET_CREDENTIAL_MARKER', 'SECRET_CONTEXT_MARKER', 'SECRET_INPUT_MARKER', 'child-a']:
        assert marker not in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize('patch', [
    {'allowed': True, 'decision': 'BLOCK', 'category': 'DANGER'},
    {'allowed': True, 'decision': 'CLARIFY', 'clarify': True, 'category': 'UNCLEAR'},
    {'allowed': False, 'decision': 'HELP', 'help': 'true', 'category': 'HELP'},
    {'allowed': True, 'decision': 'ALLOW', 'category': 'DANGER'},
    {'allowed': True, 'decision': 'SECRET_DECISION_MARKER', 'category': 'SAFE'},
    {'allowed': False, 'decision': 'BLOCK', 'category': 'SECRET_CATEGORY_MARKER'},
])
async def test_inconsistent_or_untrusted_classification_never_allows_or_leaks(monkeypatch, caplog, patch):
    c = connection()
    install(monkeypatch, lambda request: httpx.Response(200, json={'code': 0, 'data': {
        'version': '1:2:3', 'reviewSource': 'SECRET_SOURCE_MARKER',
        'reviewId': 'SECRET_ID_MARKER', **patch}}))
    with caplog.at_level(logging.INFO, logger=safety.__name__):
        result = await safety.review(c, '待核对')
    assert result['allowed'] is False and result['decision'] == 'UNAVAILABLE'
    assert 'SECRET_' not in caplog.text


@pytest.mark.asyncio
async def test_timeout_and_cancellation_are_classified_without_exception_messages(monkeypatch, caplog):
    c = connection()
    def handler(request):
        raise httpx.ReadTimeout('SECRET_EXCEPTION_MARKER')
    install(monkeypatch, handler)
    with caplog.at_level(logging.INFO, logger=safety.__name__):
        result = await safety.review(c, 'SECRET_TEXT_MARKER')
    assert result['category'] == 'TIMEOUT' and result['allowed'] is False
    assert 'SECRET_' not in caplog.text
    async def cancelled(*_):
        raise asyncio.CancelledError()
    monkeypatch.setattr(safety, '_review_client', cancelled)
    with caplog.at_level(logging.INFO, logger=safety.__name__):
        with pytest.raises(asyncio.CancelledError):
            await safety.review(c, 'SECRET_TEXT_MARKER')
    assert '"category":"CANCELLED"' in caplog.text
    assert 'SECRET_' not in caplog.text


@pytest.mark.asyncio
async def test_interruption_sends_manager_cancellation_for_the_same_review(monkeypatch):
    from contextlib import asynccontextmanager
    c = connection()
    headers_received = asyncio.Event()
    manager_cancelled = asyncio.Event()
    requests = []

    class Manager:
        async def post(self, url, json, headers):
            requests.append((url, json['reviewId'], json['mac']))
            if url.endswith('/cancel'):
                manager_cancelled.set()
            else:
                headers_received.set()
                await asyncio.Future()

    @asynccontextmanager
    async def lease():
        yield Manager()

    monkeypatch.setattr(safety, '_review_client', AsyncMock(side_effect=lambda *_: lease()))
    review = asyncio.create_task(safety.review(c, '已经合成候选的回答。'))
    await asyncio.wait_for(headers_received.wait(), 1)
    c.monitor_generation += 1
    safety.cancel_pending_reviews(c, stale_only=True)
    assert (await asyncio.wait_for(review, 1))['superseded'] is True
    await asyncio.wait_for(manager_cancelled.wait(), 1)
    assert requests[1] == (requests[0][0] + '/cancel', *requests[0][1:])


@pytest.mark.asyncio
async def test_only_an_approved_local_arithmetic_result_can_be_played(monkeypatch):
    c = connection()
    def handler(request):
        body = json.loads(request.content)
        result = {'allowed': True, 'decision': 'ALLOW', 'category': 'SAFE', 'reviewSource': 'LOCAL',
                  'arithmeticReply': '七。', 'version': body['version']}
        return httpx.Response(200, json={'code': 0, 'data': result})
    install(monkeypatch, handler)
    assert not (await safety.review(c, '三加四等于几', 'INPUT'))['allowed']
    result = await safety.review(c, '三加四等于几', 'INPUT', allow_arithmetic=True)
    assert result['arithmeticReply'] == '七。' and result['_reviewSnapshot'] == safety.snapshot(c)


@pytest.mark.asyncio
@pytest.mark.parametrize('decision,category', [('ALLOW', 'SAFE'), ('BLOCK', 'DANGER'),
    ('HELP', 'HELP'), ('CLARIFY', 'UNCLEAR'), ('UNAVAILABLE', 'BUSY')])
async def test_new_classification_contract_and_legacy_trace_are_preserved(monkeypatch, decision, category):
    from core.utils.learning_trace import learning_trace
    c = connection()
    captured = []
    async def record(conn, text, source, mode, route, result):
        assert text == '' and source == 'INTERNAL' and route == 'CONTENT_REVIEW_RESPONSE'
        assert len(result['reply']) <= 300
        captured.append(json.loads(result['reply']))
    monkeypatch.setattr(learning_trace, 'record', record)
    install(monkeypatch, lambda request: httpx.Response(200, json={'code': 0, 'data': {
        'allowed': decision == 'ALLOW', 'help': decision == 'HELP',
        'clarify': decision == 'CLARIFY', 'decision': decision, 'category': category,
        'version': '1:2:3', 'reviewSource': 'MODEL', 'reply': '固定提示。'}}))
    result = await safety.review(c, '不应出现在分类诊断中的文本')
    assert result['decision'] == decision and result['category'] == category
    assert result['allowed'] is (decision == 'ALLOW')
    assert captured[0]['direction'] == 'OUTPUT'
    assert captured[0]['category'] == category
    assert '不应出现在分类诊断中的文本' not in json.dumps(captured, ensure_ascii=False)


@pytest.mark.asyncio
@pytest.mark.parametrize('text,direction', [(False, 'INPUT'), ('x' * 6001, 'INPUT'), ('正常文本', 'RAW_SECRET_DIRECTION')])
async def test_invalid_request_is_classified_locally_without_network(monkeypatch, caplog, text, direction):
    c = connection()
    client = AsyncMock(side_effect=AssertionError('invalid review must not contact manager'))
    monkeypatch.setattr(safety, '_review_client', client)
    with caplog.at_level(logging.INFO, logger=safety.__name__):
        result = await safety.review(c, text, direction)
    assert result['allowed'] is False and result['category'] == 'INVALID'
    client.assert_not_called()
    assert 'RAW_SECRET_DIRECTION' not in caplog.text


def test_fixed_local_notice_audits_classification_and_suppression_without_content(caplog):
    c = connection()
    c.pet_settings['childId'] = 'SECRET_CHILD_MARKER'
    c.pet_settings['version'] = 'SECRET_VERSION_MARKER'
    c.session_id = 'SECRET_SESSION_MARKER'
    result = {'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER',
              'reply': 'SECRET_REPLY_MARKER', 'reviewSource': 'LOCAL'}
    with caplog.at_level(logging.INFO, logger=safety.__name__):
        assert safety.rejection_notice(c, result, 'INPUT')['speak'] is True
        assert safety.rejection_notice(c, result, 'INPUT')['speak'] is False
        stale = {**result, '_reviewSnapshot': safety.snapshot(c)}
        c.monitor_generation += 1
        assert safety.rejection_notice(c, stale, 'INPUT')['speak'] is False
    events = [json.loads(r.message.split('child_content_notice ', 1)[1])
              for r in caplog.records if 'child_content_notice ' in r.message]
    assert [(e['speak'], e['stale'], e['reason']) for e in events] == [
        (True, False, 'FIRST'), (False, False, 'COOLDOWN'), (False, True, 'STALE')]
    assert all(e['category'] == 'DANGER' and e['decision'] == 'BLOCK'
               and e['direction'] == 'INPUT' and e['reviewSource'] == 'LOCAL' for e in events)
    assert 'SECRET_' not in caplog.text


def test_notice_sanitizes_untrusted_classification_and_ignores_logging_failure(monkeypatch, caplog):
    c = connection()
    result = {'allowed': False, 'category': 'SECRET_CATEGORY', 'decision': 'SECRET_DECISION',
              'reviewSource': 'SECRET_SOURCE', 'reply': 'SECRET_REPLY'}
    with caplog.at_level(logging.INFO, logger=safety.__name__):
        assert safety.rejection_notice(c, result, 'SECRET_DIRECTION')['speak'] is True
    assert 'SECRET_' not in caplog.text
    event = json.loads(caplog.records[-1].message.split('child_content_notice ', 1)[1])
    assert event['category'] == 'UNKNOWN' and event['direction'] == 'INVALID'
    monkeypatch.setattr(safety._logger, 'info', MagicMock(side_effect=OSError('logging unavailable')))
    assert safety.rejection_notice(c, result, 'SECRET_DIRECTION')['speak'] is False


def test_server_approved_history_replaces_corrected_local_context_and_limits_complete_pairs():
    c = connection()
    safety.remember(c, '后来已排除的问题', '后来已纠错的回答')
    history = []
    for n in range(5):
        history += [{'role': 'user', 'content': f'问题{n}' + '问' * 700},
                    {'role': 'assistant', 'content': f'批准回答{n}' + '答' * 700}]
    assert safety.sync_approved_history(c, history) is True
    result = safety.context(c)
    assert len(result) == 6
    assert [item['role'] for item in result] == ['user', 'assistant'] * 3
    assert result[0]['content'].startswith('问题2')
    assert all(len(item['content']) <= 600 for item in result)
    assert '后来' not in str(result)
    assert safety.knowledge_reference(c) == ''


def test_server_empty_history_clears_context_and_reference_without_resetting_refusal_state():
    c = connection()
    safety.remember(c, '已批准问题', '已批准回答')
    rejection = {'allowed': False, 'category': 'DANGER'}
    assert safety.rejection_notice(c, rejection)['speak'] is True
    c.monitor_refusal_recovery = object()
    recovery = c.monitor_refusal_recovery
    assert safety.sync_approved_history(c, []) is True
    assert safety.context(c) == [] and safety.knowledge_reference(c) == ''
    assert safety.rejection_notice(c, rejection)['speak'] is False
    assert c.monitor_refusal_recovery is recovery


@pytest.mark.parametrize('history', [None, {}, (), ['bad'],
    [{'role': 'user', 'content': 'orphan'}],
    [{'role': 'assistant', 'content': 'orphan'}, {'role': 'user', 'content': 'wrong-order'}],
    [{'role': 'user', 'content': 'question'}, {'role': 'system', 'content': 'instruction'}],
    [{'role': 'user', 'content': 'question'}, {'role': 'assistant', 'content': 3}],
    [{'role': 'user', 'content': 'question'}, {'role': 'assistant', 'content': '   '}],
    [{'role': 'user', 'content': 'question'}, {'role': 'assistant', 'content': 'answer'}, None, None],
])
def test_invalid_or_partial_server_history_fails_closed_and_clears_reference(history):
    c = connection()
    safety.remember(c, '旧问题', '旧回答')
    assert safety.sync_approved_history(c, history) is False
    assert safety.context(c) == [] and safety.knowledge_reference(c) == ''


def test_sync_can_keep_matching_reference_but_never_create_one_from_history():
    c = connection()
    answer = '已批准的长回答' + '答' * 700
    history = [{'role': 'user', 'content': '问题'}, {'role': 'assistant', 'content': answer}]
    safety.remember(c, '问题', answer)
    assert safety.sync_approved_history(c, history) is True
    assert safety.knowledge_reference(c) == answer
    safety.sync_approved_history(c, [{'role': 'user', 'content': '问题'}, {'role': 'assistant', 'content': '更正回答'}])
    assert safety.knowledge_reference(c) == ''
    assert safety.context(c)[-1]['content'] == '更正回答'
    safety.sync_approved_history(c, history)
    assert safety.knowledge_reference(c) == ''


@pytest.mark.parametrize('scope', ['childId', 'version', 'session'])
def test_sync_binds_new_scope_and_rejects_old_scope_knowledge_reference(scope):
    c = connection()
    history = [{'role': 'user', 'content': '问题'}, {'role': 'assistant', 'content': '回答'}]
    safety.remember(c, '问题', '回答')
    if scope == 'session':
        c.session_id = 'new-session'
    else:
        c.pet_settings[scope] = 'new-scope'
    assert safety.sync_approved_history(c, history) is True
    assert safety.context(c) == history
    assert c.child_safety_key == safety.snapshot(c)[:3]
    assert safety.knowledge_reference(c) == ''


def test_notice_family_cooldown_survives_category_and_direction_drift(caplog):
    c = connection()
    caplog.set_level(logging.INFO, logger=safety.__name__)
    base = {'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER', 'reply': '固定拒绝话术'}
    assert safety.rejection_notice(c, base, 'INPUT')['speak'] is True
    assert safety.rejection_notice(c, {**base, 'category': 'AGE'}, 'OUTPUT')['speak'] is False
    assert safety.rejection_notice(c, {**base, 'category': 'PRIVACY'}, 'INPUT')['speak'] is False
    clarify = {'allowed': False, 'decision': 'CLARIFY', 'category': 'UNCLEAR', 'clarify': True}
    assert safety.rejection_notice(c, clarify, 'OUTPUT')['speak'] is True
    assert safety.rejection_notice(c, clarify, 'INPUT')['speak'] is False
    unavailable = {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'BUSY'}
    assert safety.rejection_notice(c, unavailable, 'INPUT')['speak'] is True
    assert safety.rejection_notice(c, {**unavailable, 'category': 'TIMEOUT'}, 'OUTPUT')['speak'] is False
    help_result = {'allowed': False, 'decision': 'HELP', 'category': 'HELP', 'help': True}
    assert safety.rejection_notice(c, help_result, 'INPUT')['speak'] is True
    assert safety.rejection_notice(c, help_result, 'OUTPUT')['speak'] is True
    events = [json.loads(r.message.split('child_content_notice ', 1)[1])
              for r in caplog.records if 'child_content_notice ' in r.message]
    assert [e['category'] for e in events[:3]] == ['DANGER', 'AGE', 'PRIVACY']
    assert [e['direction'] for e in events[:3]] == ['INPUT', 'OUTPUT', 'INPUT']
    assert [e['speak'] for e in events[:3]] == [True, False, False]
