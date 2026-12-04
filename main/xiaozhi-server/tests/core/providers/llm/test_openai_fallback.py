from types import SimpleNamespace
from unittest.mock import Mock
import json
import threading

import httpx
import openai
import pytest
from httpx._client import Client as HttpClient

from core.providers.llm.openai.openai import LLMProvider
from core.providers.llm.failover import FailoverLLM

SDKClient = openai.OpenAI

def status_error(status, body):
    request = httpx.Request("POST", "https://open.bigmodel.cn/api/paas/v4/chat/completions")
    return openai.APIStatusError(
        "provider rejected request",
        response=httpx.Response(status, request=request),
        body=body,
    )


class Stream:
    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    def __iter__(self):
        return iter(self.chunks)

    def close(self):
        self.closed = True


def provider_with(create, fallback="glm-4.5-flash"):
    provider = LLMProvider.__new__(LLMProvider)
    provider.model_name = "glm-4.7-flash"
    provider.fallback_model_name = fallback
    provider.base_url = "https://open.bigmodel.cn/api/paas/v4/"
    provider.max_tokens = 500
    provider.temperature = 0.7
    provider.top_p = None
    provider.frequency_penalty = None
    provider._active_streams = {}
    provider._active_streams_lock = threading.Lock()
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    return provider


def test_cancellation_captures_old_stream_without_closing_new_or_other_sessions():
    provider=provider_with(Mock())
    old,new,other=Stream([]),Stream([]),Stream([])
    provider._active_streams={"session":old,"other":other}
    captured=provider.detach_response("session")
    provider._active_streams["session"]=new
    captured.close()
    assert old.closed and not new.closed and not other.closed
    assert provider.cancel_response("session") and new.closed
    assert not other.closed and not provider.cancel_response("session")


def test_owned_response_cleanup_cannot_detach_a_new_turn():
    provider = provider_with(Mock())
    old_owner, new_owner = threading.Event(), threading.Event()
    current = SimpleNamespace(parent_cancelled=new_owner)
    provider._active_streams['session'] = current
    assert provider.detach_response('session', owner=old_owner) is None
    assert provider.detach_response('session', owner=new_owner) is current


def test_failover_cancel_cannot_detach_the_replacement_during_provider_handoff():
    def chunk(value):
        return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=value, tool_calls=None))])

    old_stream = Stream([chunk('旧故事')])
    new_stream = Stream([chunk('新回答'), chunk('，音量七十')])
    primary = provider_with(Mock(side_effect=[old_stream, new_stream]))
    backup = Mock()
    backup.detach_response.return_value = None
    service = FailoverLLM(primary, backup)
    old = service.response('session', [])
    assert next(old) == '旧故事'
    entered, release = threading.Event(), threading.Event()
    attempted, new_ready, finish_new = threading.Event(), threading.Event(), threading.Event()
    original_detach = primary.detach_response

    def detach(session):
        entered.set()
        assert release.wait(3)
        return original_detach(session)

    primary.detach_response = detach
    captured, new_result, errors = [], [], []

    def cancel_old():
        try:
            captured.append(service.detach_response('session'))
        except Exception as error:
            errors.append(error)

    def new_request():
        attempted.set()
        try:
            current = service.response('session', [])
            try:
                new_result.append(next(current))
                new_ready.set()
                assert finish_new.wait(3)
                new_result.extend(current)
            finally:
                current.close()
        except Exception as error:
            errors.append(error)

    closer = threading.Thread(target=cancel_old)
    newer = threading.Thread(target=new_request)
    closer.start()
    try:
        assert entered.wait(1)
        newer.start()
        assert attempted.wait(1)
        # Let the replacement race with provider detachment, without requiring
        # it to start until the captured old ownership has been removed.
        new_ready.wait(.15)
        release.set()
        closer.join(2)
        assert not closer.is_alive() and len(captured) == 1
        assert new_ready.wait(1)
        captured[0].close()
        assert old_stream.closed and not new_stream.closed
    finally:
        release.set()
        finish_new.set()
        closer.join(3)
        if newer.ident is not None:
            newer.join(3)
        old.close()
    assert not newer.is_alive() and errors == []
    assert new_result == ['新回答', '，音量七十']
    assert service.requests == {} and primary._active_streams == {}


@pytest.mark.parametrize('with_functions', [False, True])
def test_late_canceled_backup_cannot_register_over_the_new_reply(with_functions):
    method = 'response_with_functions' if with_functions else 'response'

    def chunk(value):
        return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=value, tool_calls=None))])

    old_stream = Stream([chunk('过期故事')])
    new_stream = Stream([chunk('当前回答'), chunk('，音量七十')])
    create = Mock(side_effect=lambda **params: old_stream if params['messages'][0]['content'] == '旧故事' else new_stream)
    backup = provider_with(create)
    primary = Mock()
    getattr(primary, method).side_effect = connection_error(httpx.ReadTimeout)
    primary.detach_response.return_value = None
    service = FailoverLLM(primary, backup)
    entered, release = threading.Event(), threading.Event()
    original = getattr(backup, method)

    def delayed_registration(session_id, history, *args, **kwargs):
        if history[0]['content'] == '旧故事':
            entered.set()
            assert release.wait(3)
        return original(session_id, history, *args, **kwargs)

    setattr(backup, method, delayed_registration)
    result, errors = [], []

    def old_request():
        try:
            result.extend(getattr(service, method)('session', [{'role': 'user', 'content': '旧故事'}]))
        except Exception as error:
            errors.append(error)

    worker = threading.Thread(target=old_request)
    worker.start()
    current = None
    try:
        assert entered.wait(1)
        current = getattr(service, method)('session', [{'role': 'user', 'content': '新问题'}])
        assert next(current) == (('当前回答', None) if with_functions else '当前回答')
        release.set()
        worker.join(2)
        assert not worker.is_alive() and result == [] and errors == []
        assert list(current) == ([('，音量七十', None)] if with_functions else ['，音量七十'])
        assert create.call_count == 1
        assert all('_cancel_event' not in call.kwargs for call in create.call_args_list)
    finally:
        release.set()
        worker.join(3)
        if current is not None:
            current.close()
    assert service.requests == {} and backup._active_streams == {}


@pytest.mark.parametrize('with_functions', [False, True])
@pytest.mark.parametrize('failure', ['connect', 'busy'])
def test_canceled_request_cannot_start_connect_retry_or_busy_model_fallback(with_functions, failure):
    provider = None
    completed = Stream([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='新回答', tool_calls=None))])])
    calls = []

    def create(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            captured = provider.detach_response('session')
            assert captured is not None
            captured.close()
            if failure == 'connect':
                raise connection_error(httpx.ConnectError)
            raise status_error(429, {'code': '1305'})
        return completed

    provider = provider_with(create)
    provider.retry_connect = True
    method = provider.response_with_functions if with_functions else provider.response
    assert list(method('session', [{'role': 'user', 'content': '旧故事'}])) == []
    assert len(calls) == 1
    assert list(method('session', [{'role': 'user', 'content': '新问题'}])) == ([('新回答', None)] if with_functions else ['新回答'])
    assert len(calls) == 2 and not provider._active_streams


@pytest.mark.parametrize('with_functions',[False,True])
def test_cancel_before_http_headers_cannot_later_register_or_emit_old_reply(with_functions):
    entered,release=threading.Event(),threading.Event();result=[]
    stream=Stream([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='旧回答',tool_calls=None))])])
    def create(**kwargs):entered.set();assert release.wait(2);return stream
    provider=provider_with(create)
    method=provider.response_with_functions if with_functions else provider.response
    worker=threading.Thread(target=lambda:result.extend(method('session',[])))
    worker.start()
    try:
        assert entered.wait(1)
        captured=provider.detach_response('session')
        assert captured is not None
        captured.close()
    finally:
        release.set();worker.join(2)
    assert not worker.is_alive() and result==[] and stream.closed
    assert not provider._active_streams


@pytest.mark.parametrize('with_functions',[False,True])
def test_out_of_order_old_headers_cannot_replace_new_stream_ownership(with_functions):
    entered,release=threading.Event(),threading.Event();old_result=[];calls=[0]
    def chunk(value):return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=value,tool_calls=None))])
    old,new=Stream([chunk('old')]),Stream([chunk('new'),chunk('new tail')])
    def create(**kwargs):
        calls[0]+=1
        if calls[0]==1:entered.set();assert release.wait(2);return old
        return new
    provider=provider_with(create)
    method=provider.response_with_functions if with_functions else provider.response
    worker=threading.Thread(target=lambda:old_result.extend(method('session',[])));worker.start()
    active=None
    try:
        assert entered.wait(1)
        active=method('session',[]);next(active)
        release.set();worker.join(2)
        assert not worker.is_alive() and old_result==[]
        captured=provider.detach_response('session');assert captured is not None
        captured.close();assert new.closed
    finally:
        release.set();worker.join(2)
        if active is not None:active.close()
    assert not provider._active_streams


@pytest.mark.parametrize("with_functions", [False, True])
@pytest.mark.parametrize("nested_body", [False, True])
def test_busy_primary_falls_back_for_text_and_tool_streams(with_functions, nested_body):
    details = {"code": "1305", "message": "该模型当前访问量过大，请您稍后再试"}
    body = {"error": details} if nested_body else details
    tool_calls = [SimpleNamespace(id="call-1", function=SimpleNamespace(name="get_time"))]
    stream = Stream([SimpleNamespace(choices=[SimpleNamespace(
        delta=SimpleNamespace(content="连接成功", tool_calls=tool_calls)
    )])])
    create = Mock(side_effect=[status_error(429, body), stream])
    provider = provider_with(create)
    messages = [{"role": "user", "content": "现在几点？"}]
    tools = [{"type": "function", "function": {"name": "get_time"}}]

    if with_functions:
        assert list(provider.response_with_functions("session", messages, tools)) == [("连接成功", tool_calls)]
    else:
        assert list(provider.response("session", messages)) == ["连接成功"]

    primary, fallback = [call.kwargs for call in create.call_args_list]
    assert primary["model"] == "glm-4.7-flash"
    assert fallback == {**primary, "model": "glm-4.5-flash"}
    assert fallback["messages"] == messages
    if with_functions:
        assert fallback["tools"] == tools
    assert provider.model_name == "glm-4.7-flash"
    assert stream.closed


@pytest.mark.parametrize("status,code,fallback", [
    (401, "1000", "glm-4.5-flash"),
    (429, "1302", "glm-4.5-flash"),
    (429, "1305", None),
    (429, "1305", "glm-4.7-flash"),
])
def test_other_errors_and_unconfigured_fallback_are_not_replayed(status, code, fallback):
    error = status_error(status, {"code": code})
    create = Mock(side_effect=error)
    provider = provider_with(create, fallback)
    with pytest.raises(openai.APIStatusError) as caught:
        list(provider.response("session", [{"role": "user", "content": "你好"}]))
    assert caught.value is error
    assert create.call_count == 1


def test_fallback_failure_is_reported_without_another_retry():
    fallback_error = status_error(429, {"code": "1305"})
    create = Mock(side_effect=[status_error(429, {"code": "1305"}), fallback_error])
    provider = provider_with(create)
    with pytest.raises(openai.APIStatusError) as caught:
        list(provider.response("session", [{"role": "user", "content": "你好"}]))
    assert caught.value is fallback_error
    assert create.call_count == 2


def test_successful_primary_does_not_call_fallback():
    stream = Stream([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="你好"))])])
    create = Mock(return_value=stream)
    assert list(provider_with(create).response("session", [{"role": "user", "content": "你好"}])) == ["你好"]
    assert create.call_count == 1
    assert stream.closed


def connection_error(cause_type):
    request = httpx.Request('POST','https://model.invalid/v1/chat/completions')
    error = openai.APIConnectionError(request=request)
    error.__cause__ = cause_type('synthetic network failure', request=request)
    return error


@pytest.mark.parametrize('enabled',[False,True])
@pytest.mark.parametrize('cause_type',[httpx.ConnectError,httpx.ReadError,httpx.WriteError,httpx.ConnectTimeout,httpx.ReadTimeout])
def test_only_opted_in_connect_failures_can_be_retried(enabled,cause_type):
    error = connection_error(cause_type)
    stream = Stream([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='完成'))])])
    create = Mock(side_effect=[error,stream])
    provider = provider_with(create)
    provider.retry_connect = enabled
    if enabled and cause_type is httpx.ConnectError:
        assert list(provider.response('session',[{'role':'user','content':'你好'}])) == ['完成']
        assert create.call_count == 2
    else:
        with pytest.raises(openai.APIConnectionError) as caught:
            list(provider.response('session',[{'role':'user','content':'你好'}]))
        assert caught.value is error and create.call_count == 1


def test_connect_failure_is_retried_at_most_once_and_busy_fallback_still_works():
    error = connection_error(httpx.ConnectError)
    create = Mock(side_effect=error)
    provider = provider_with(create)
    provider.retry_connect = True
    with pytest.raises(openai.APIConnectionError):
        list(provider.response('session',[{'role':'user','content':'你好'}]))
    assert create.call_count == 2
    stream = Stream([SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='完成'))])])
    create = Mock(side_effect=[error,status_error(429,{'code':'1305'}),stream])
    provider.client.chat.completions.create = create
    assert list(provider.response('session',[{'role':'user','content':'你好'}])) == ['完成']
    assert [call.kwargs['model'] for call in create.call_args_list] == ['glm-4.7-flash','glm-4.7-flash','glm-4.5-flash']


def test_stream_failure_after_a_token_is_never_replayed():
    class BrokenStream(Stream):
        def __iter__(self):
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content='开头'))])
            raise connection_error(httpx.ConnectError)
    create = Mock(return_value=BrokenStream([]))
    provider = provider_with(create)
    provider.retry_connect = True
    response = provider.response('session',[{'role':'user','content':'你好'}])
    assert next(response) == '开头'
    with pytest.raises(openai.APIConnectionError):
        next(response)
    assert create.call_count == 1


@pytest.mark.parametrize("with_functions", [False, True])
def test_sdk_does_not_retry_busy_primary_before_fallback(monkeypatch, with_functions):
    monkeypatch.setattr(httpx, "Client", HttpClient)
    requests = []

    def send(request):
        body = json.loads(request.content)
        requests.append(body)
        if body["model"] == "glm-4.7-flash":
            return httpx.Response(429, json={"error": {"code": "1305"}}, request=request)
        event = {"id": "test", "object": "chat.completion.chunk", "choices": [
            {"index": 0, "delta": {"content": "联调成功"}, "finish_reason": None}
        ]}
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              content=("data: " + json.dumps(event) + "\n\ndata: [DONE]\n\n").encode(),
                              request=request)

    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: SDKClient(
        **kwargs, http_client=HttpClient(transport=httpx.MockTransport(send))))
    provider = LLMProvider({"model_name": "glm-4.7-flash", "fallback_model_name": "glm-4.5-flash",
                            "api_key": "test", "base_url": "https://open.bigmodel.cn/api/paas/v4/"})
    try:
        messages = [{"role": "user", "content": "你好"}]
        if with_functions:
            result = list(provider.response_with_functions("session", messages, []))
            assert result == [("联调成功", None)]
        else:
            assert list(provider.response("session", messages)) == ["联调成功"]
        assert [body["model"] for body in requests] == ["glm-4.7-flash", "glm-4.5-flash"]
    finally:
        provider.client.close()


@pytest.mark.parametrize('configured_retries, expected_primary_calls', [(None, 1), ('invalid', 1), (1, 2)])
def test_provider_fallback_does_not_hide_sdk_retries_unless_explicitly_requested(monkeypatch, configured_retries, expected_primary_calls):
    from core.utils.llm import create_instance

    monkeypatch.setattr(httpx, 'Client', HttpClient)
    calls = []

    def send(request):
        body = json.loads(request.content)
        calls.append(body['model'])
        if body['model'] == 'primary':
            return httpx.Response(503, json={'error': {'message': 'busy'}}, request=request)
        event = {'id': 'test', 'object': 'chat.completion.chunk', 'choices': [
            {'index': 0, 'delta': {'content': '备用回复'}, 'finish_reason': None}]}
        return httpx.Response(200, headers={'Content-Type': 'text/event-stream'},
            content=('data: ' + json.dumps(event) + '\n\ndata: [DONE]\n\n').encode(), request=request)

    monkeypatch.setattr(openai, 'OpenAI', lambda **kwargs: SDKClient(
        **kwargs, http_client=HttpClient(transport=httpx.MockTransport(send))))
    settings = {'model_name': 'primary', 'api_key': 'fixture', 'base_url': 'https://primary.invalid/v1/',
        'fallback_provider': {'model_name': 'backup', 'api_key': 'fixture', 'base_url': 'https://backup.invalid/v1/'}}
    if configured_retries is not None:
        settings['max_retries'] = configured_retries
    provider = create_instance('openai', settings)
    try:
        assert list(provider.response('session', [{'role': 'user', 'content': '你好'}])) == ['备用回复']
        assert calls == ['primary'] * expected_primary_calls + ['backup']
    finally:
        provider.primary.client.close()
        provider.backup.client.close()


def test_explicit_zero_retries_fails_once_without_a_fallback(monkeypatch):
    monkeypatch.setattr(httpx, "Client", HttpClient)
    requests = []

    def send(request):
        requests.append(json.loads(request.content))
        return httpx.Response(429, json={"error": {"code": "1113"}}, request=request)

    monkeypatch.setattr(openai, "OpenAI", lambda **kwargs: SDKClient(
        **kwargs, http_client=HttpClient(transport=httpx.MockTransport(send))))
    provider = LLMProvider({"model_name": "test-model", "max_retries": 0, "api_key": "test",
                            "extra_body": {"thinking_budget": 128},
                            "base_url": "https://api.siliconflow.cn/v1/"})
    try:
        with pytest.raises(openai.APIStatusError):
            list(provider.response("session", [{"role": "user", "content": "你好"}]))
        assert len(requests) == 1
        assert requests[0]["enable_thinking"] is False
        assert requests[0]["thinking_budget"] == 128
    finally:
        provider.client.close()
