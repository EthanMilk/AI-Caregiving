import threading
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import openai
import pytest

from core.providers.llm.failover import FailoverLLM, ModelCoolingDown


def test_rate_limit_without_backup_cools_down_across_sessions_then_recovers(monkeypatch):
    clock=[100.0]
    monkeypatch.setattr('core.providers.llm.failover.time.monotonic',lambda:clock[0])
    primary=Mock();primary.detach_response.return_value=None
    rate= openai.RateLimitError('busy',response=httpx.Response(429,request=httpx.Request('POST','https://local.invalid')),body={})
    primary.response.side_effect=[rate,iter(['恢复后的直接回答'])]
    service=FailoverLLM(primary,cooldown=90)
    with pytest.raises(ModelCoolingDown):list(service.response('one',[]))
    clock[0]=120
    with pytest.raises(ModelCoolingDown) as caught:list(service.response('two',[]))
    assert caught.value.retry_after_seconds==70 and primary.response.call_count==1
    assert service.requests=={}
    clock[0]=191
    assert list(service.response('three',[]))==['恢复后的直接回答']
    assert service.retry_at==0 and not service.probing and primary.response.call_count==2


def test_timeout_without_backup_is_not_misclassified_as_rate_limiting():
    primary=Mock();primary.response.side_effect=timeout()
    service=FailoverLLM(primary)
    with pytest.raises(openai.APITimeoutError):list(service.response('one',[]))
    assert service.retry_at==0


def test_cooldown_factory_reuses_the_same_provider_across_connections(monkeypatch):
    from core.providers.llm.openai import openai as implementation
    primary=Mock();monkeypatch.setattr(implementation,'LLMProvider',Mock(return_value=primary))
    config={'model_name':'isolated-cooldown-fixture','reuse_http_session':True,'rate_limit_cooldown':90}
    one=llm.create_instance('openai',config);two=llm.create_instance('openai',config)
    assert one is two and isinstance(one,FailoverLLM) and one.backup is None
    implementation.LLMProvider.assert_called_once()
from core.utils import llm


def timeout():
    return openai.APITimeoutError(request=httpx.Request('POST', 'https://local.invalid/chat'))


def providers():
    primary = Mock()
    backup = Mock()
    primary.detach_response.return_value = backup.detach_response.return_value = None
    backup.response.side_effect = lambda *a, **kw: iter(['备用回答'])
    return primary, backup


def test_first_token_failure_uses_same_dialogue_and_cooldown_skips_busy_primary():
    primary, backup = providers()
    primary.response.side_effect = timeout()
    service = FailoverLLM(primary, backup)
    history = [{'role': 'user', 'content': '记住画纸，再讲故事'}]
    assert list(service.response('a', history)) == ['备用回答']
    assert list(service.response('b', history)) == ['备用回答']
    assert primary.response.call_count == 1
    assert backup.response.call_count == 2
    assert backup.response.call_args.args[1] is history


def test_partially_streamed_reply_is_never_replayed_or_spliced_from_backup():
    primary, backup = providers()
    def partial(*args, **kw):
        yield '故事开头'
        raise timeout()
    primary.response.side_effect = partial
    service = FailoverLLM(primary, backup)
    result = service.response('a', [])
    assert next(result) == '故事开头'
    with pytest.raises(openai.APITimeoutError):
        next(result)
    backup.response.assert_not_called()


def test_authentication_errors_do_not_silently_use_another_account():
    primary, backup = providers()
    primary.response.side_effect = openai.AuthenticationError('invalid credential',
        response=httpx.Response(401, request=httpx.Request('POST', 'https://local.invalid')), body={})
    with pytest.raises(openai.AuthenticationError):
        list(FailoverLLM(primary, backup).response('a', []))
    backup.response.assert_not_called()


def test_cancel_while_waiting_for_headers_prevents_backup_and_preserves_other_device():
    primary, backup = providers()
    entered, release = threading.Event(), threading.Event()
    def blocked(session, *args, **kw):
        if session == 'a':
            entered.set()
            assert release.wait(2)
            raise timeout()
        return iter(['另一台设备'])
    primary.response.side_effect = blocked
    service = FailoverLLM(primary, backup)
    result = []
    worker = threading.Thread(target=lambda: result.extend(service.response('a', [])))
    worker.start()
    try:
        assert entered.wait(1)
        assert service.cancel_response('a')
        assert list(service.response('b', [])) == ['另一台设备']
    finally:
        release.set(); worker.join(2)
    assert not worker.is_alive() and result == []
    backup.response.assert_not_called()


@pytest.mark.parametrize('method', ['response', 'response_with_functions'])
def test_superseded_same_session_timeout_cannot_start_a_stale_backup(method):
    primary, backup = providers()
    entered, release = threading.Event(), threading.Event()
    old_history = [{'role': 'user', 'content': '讲故事'}]

    def respond(session, history, *args, **kwargs):
        if history is old_history:
            entered.set()
            assert release.wait(3)
            raise timeout()
        return iter(['现在音量是七十'])

    getattr(primary, method).side_effect = respond
    getattr(backup, method).side_effect = lambda *a, **kw: iter(['过期的故事'])
    service = FailoverLLM(primary, backup)
    old_result, errors = [], []

    def old_request():
        try:
            old_result.extend(getattr(service, method)('same-device', old_history))
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=old_request)
    worker.start()
    current = None
    try:
        assert entered.wait(1)
        current = getattr(service, method)('same-device', [{'role': 'user', 'content': '现在音量是多少'}])
        assert next(current) == '现在音量是七十'
        release.set()
        worker.join(2)
        assert not worker.is_alive()
        assert old_result == [] and errors == []
        getattr(backup, method).assert_not_called()
        assert list(current) == []
    finally:
        release.set()
        worker.join(3)
        if current is not None:
            current.close()
    assert service.requests == {}


def test_older_primary_success_cannot_clear_a_newer_failure_cooldown():
    primary, backup = providers()
    entered, release = threading.Event(), threading.Event()

    def respond(session, *args, **kwargs):
        if session == 'older-device':
            entered.set()
            assert release.wait(3)
            return iter(['旧请求成功'])
        raise timeout()

    primary.response.side_effect = respond
    service = FailoverLLM(primary, backup)
    older_result, errors = [], []

    def old_request():
        try:
            older_result.extend(service.response('older-device', []))
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=old_request)
    worker.start()
    try:
        assert entered.wait(1)
        assert list(service.response('busy-device', [])) == ['备用回答']
        retry_at = service.retry_at
        release.set()
        worker.join(2)
        assert not worker.is_alive() and older_result == ['旧请求成功'] and errors == []
        assert service.retry_at == retry_at
        assert list(service.response('third-device', [])) == ['备用回答']
        assert primary.response.call_count == 2
    finally:
        release.set()
        worker.join(3)


def test_shared_transport_configuration_isolated_by_credential_and_request_settings(monkeypatch):
    module = __import__('core.providers.llm.openai.openai', fromlist=['LLMProvider'])
    made = []
    def build(config):
        value = Mock(); made.append(value); return value
    monkeypatch.setattr(module, 'LLMProvider', build)
    monkeypatch.setattr(llm, '_http_providers', llm.OrderedDict())
    settings = {'api_key': 'private-fixture-a', 'reuse_http_session': True}
    a = llm.create_instance('openai', settings)
    assert llm.create_instance('openai', dict(settings)) is a
    assert llm.create_instance('openai', {**settings, 'api_key': 'private-fixture-b'}) is not a
    assert llm.create_instance('openai', {**settings, 'temperature': .9}) is not a
    assert len(made) == 3


def test_provider_loading_does_not_depend_on_process_working_directory(monkeypatch, tmp_path):
    module = __import__('core.providers.llm.openai.openai', fromlist=['LLMProvider'])
    expected = Mock()
    build = Mock(return_value=expected)
    monkeypatch.setattr(module, 'LLMProvider', build)
    monkeypatch.chdir(tmp_path)
    assert llm.create_instance('openai', {'model_name': 'isolated-provider'}) is expected
    build.assert_called_once_with({'model_name': 'isolated-provider'})
