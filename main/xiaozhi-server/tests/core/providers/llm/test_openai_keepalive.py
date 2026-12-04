import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
import time

import pytest
import httpx
from httpx._client import Client as RealClient

from core.providers.llm.openai.openai import LLMProvider, _prepare_keepalive_response


@pytest.mark.parametrize('version,headers', [
    (b'HTTP/2', {'Content-Length':'14'}),
    (b'HTTP/1.1', {'Transfer-Encoding':'chunked'}),
    (b'HTTP/1.1', {'Content-Length':'999'}),
])
def test_terminal_answer_is_forwarded_before_delayed_transport_tail(version,headers):
    class TailWait(httpx.SyncByteStream):
        pulled_tail=False
        closed=False
        def __iter__(self):
            yield b'data: [DONE]\n\n'
            self.pulled_tail=True
            raise AssertionError('Completed model output must not wait for a delayed HTTP tail')
        def close(self):self.closed=True
    raw=TailWait()
    response=httpx.Response(200,headers={'Content-Type':'text/event-stream',**headers},
        stream=raw,extensions={'http_version':version})
    _prepare_keepalive_response(response)
    iterator=iter(response.stream)
    try:
        assert next(iterator)==b'data: [DONE]\n\n'
        assert not raw.pulled_tail
    finally:
        iterator.close();response.close()
    assert raw.closed


@pytest.mark.parametrize('expiry,connection_count,warmup,http2', [
    (0.02, 2, False, False), (0.5, 1, False, False), (0.5, 1, True, False),
    (0.5, 1, True, True),  # Opting into HTTP/2 still supports an HTTP/1.1 endpoint.
])
def test_chat_reuses_connections_until_the_configured_expiry(monkeypatch, expiry, connection_count, warmup, http2):
    """Exercise real HTTP pooling across two streamed SDK requests."""
    monkeypatch.setenv('NO_PROXY', '127.0.0.1')
    # conftest replaces public clients to block external calls. This test uses
    # the real transport solely against its own loopback HTTP server.
    monkeypatch.setattr(httpx, 'Client', RealClient)
    addresses = []
    first_token_seen = threading.Event()
    token_was_streamed = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers['Content-Length']))
            addresses.append(self.client_address)
            event = {'id': 'local', 'object': 'chat.completion.chunk', 'created': 0,
                     'model': 'test', 'choices': [{'index': 0, 'delta': {'content': 'ok'},
                                                 'finish_reason': None}]}
            first = ('data: ' + json.dumps(event) + '\n\n').encode()
            last = b'data: [DONE]\n\n'
            self.send_response(200)
            self.send_header('Content-Type', 'text/event-stream')
            self.send_header('Content-Length', str(len(first) + len(last)))
            self.end_headers()
            self.wfile.write(first)
            self.wfile.flush()
            token_was_streamed.append(first_token_seen.wait(timeout=2))
            self.wfile.write(last)
            self.wfile.flush()

        def do_GET(self):
            addresses.append(self.client_address)
            body = b'{"object":"list","data":[]}'
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    worker = threading.Thread(target=lambda: server.serve_forever(poll_interval=0.01), daemon=True)
    worker.start()
    provider = LLMProvider({'model_name': 'test', 'api_key': 'local-test-key',
                            'base_url': f'http://127.0.0.1:{server.server_port}/v1',
                            'max_retries': 0, 'timeout': 5, 'http_keepalive_expiry': expiry,
                            'http_warmup': warmup, 'http2': http2})
    try:
        if warmup:
            assert provider._http_warmup_done.wait(timeout=2)
        for request in range(2):
            first_token_seen.clear()
            response = provider.response('local', [{'role': 'user', 'content': 'test'}])
            assert next(response) == 'ok'
            first_token_seen.set()
            assert list(response) == []
            if request == 0:
                time.sleep(0.08)
        assert len(addresses) == (3 if warmup else 2)
        assert token_was_streamed == [True, True]
        assert len(set(addresses)) == connection_count
    finally:
        provider.client.close()
        server.shutdown()
        server.server_close()
        worker.join(timeout=2)


def test_voice_prewarm_after_idle_is_nonblocking_and_does_not_generate_a_reply(monkeypatch):
    from unittest.mock import MagicMock
    provider=object.__new__(LLMProvider)
    provider.client=MagicMock()
    provider._http_warmup_enabled=True
    provider._http_warmup_interval=45
    provider._last_http_activity=0
    provider._http_warmup_lock=threading.Lock()
    provider._http_warmup_done=threading.Event()
    entered=threading.Event();release=threading.Event()
    def metadata():
        entered.set();assert release.wait(timeout=2)
    metadata_client=MagicMock();metadata_client.models.list.side_effect=metadata
    monkeypatch.setattr(provider.client,'with_options',lambda **kw:metadata_client)
    provider._http_warmup_enabled=True
    try:
        assert provider.prewarm_http()
        assert entered.wait(timeout=1)
        assert not provider.prewarm_http()  # No second HTTP warmup during ASR.
        assert not provider._http_warmup_done.is_set()
        release.set();assert provider._http_warmup_done.wait(timeout=1)
        assert not provider.prewarm_http()  # Recent traffic keeps the connection warm.
        provider._last_http_activity-=60
        assert provider.prewarm_http()
        assert provider._http_warmup_done.wait(timeout=1)
        assert metadata_client.models.list.call_count==2
        metadata_client.chat.completions.create.assert_not_called()
    finally:
        release.set();provider.client.close()
