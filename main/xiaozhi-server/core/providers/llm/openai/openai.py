import httpx
import math
import re
import threading
import time
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from hashlib import sha256
from queue import Empty, Full, Queue
import openai
from openai.types import CompletionUsage
from config.logger import setup_logging
from core.utils.util import check_model_key
from core.providers.llm.base import LLMProviderBase
from urllib.parse import urlparse

TAG = __name__
logger = setup_logging()

# 需要禁用思考模式的平台域名及其对应参数（默认关闭思考模式）
THINKING_DISABLED_DOMAINS = {
    "aliyuncs.com": {"enable_thinking": False},
    "deepseek.com": {"thinking": {"type": "disabled"}},
    "bigmodel.cn": {"thinking": {"type": "disabled"}},
    "moonshot.cn": {"thinking": {"type": "disabled"}},
    "volces.com": {"thinking": {"type": "disabled"}},
    "siliconflow.cn": {"enable_thinking": False},
}

_voice_transport = ContextVar('s31_model_transport', default=None)


class _VoiceTransport:
    phases = frozenset(('connect_tcp', 'start_tls', 'send_request_headers',
                        'send_request_body', 'receive_response_headers'))

    def __init__(self):
        self.attempts = 0
        self.marks = {}
        self.protocol = None
        self.request_id = None

    def trace(self, event, _):
        parts = event.rsplit('.', 2)
        if len(parts) != 3:
            return
        _, phase, state = parts
        if phase in self.phases and state in ('started', 'complete'):
            self.marks[phase, state] = time.perf_counter()

    def duration(self, first, last):
        if first in self.marks and last in self.marks:
            return round((self.marks[last] - self.marks[first]) * 1000)
        return None

    def report(self):
        log = logger.bind(tag=TAG)
        log.info('S31_MODEL_TRANSPORT attempts={} protocol={} newTcp={} tcpMs={} tlsMs={} '
                 'uploadMs={} writeToHeadersMs={} requestId={}',
                 self.attempts, self.protocol,
                 ('connect_tcp', 'started') in self.marks if self.marks else None,
                 self.duration(('connect_tcp', 'started'), ('connect_tcp', 'complete')),
                 self.duration(('start_tls', 'started'), ('start_tls', 'complete')),
                 self.duration(('send_request_headers', 'started'), ('send_request_body', 'complete')),
                 self.duration(('send_request_body', 'complete'), ('receive_response_headers', 'complete')),
                 self.request_id)


def _attach_voice_transport(request):
    trace = _voice_transport.get()
    if trace is None or request.method != 'POST' or not request.url.path.endswith('/chat/completions'):
        return
    trace.attempts += 1
    trace.marks.clear()
    request.extensions['trace'] = trace.trace
    request.extensions['s31_model_transport'] = trace


def _voice_transport_headers(response):
    trace = response.request.extensions.get('s31_model_transport')
    if trace is not None:
        trace.protocol = response.http_version
        identity = response.headers.get('x-request-id') or response.headers.get('x-tt-logid', '')
        trace.request_id = identity if re.fullmatch(r'[A-Za-z0-9._:-]{1,128}', identity) else None


class _CompletionLease:
    """Cancelable ownership exists before a blocking HTTP header wait begins."""
    def __init__(self, cancel_event=None):
        self.cancelled = threading.Event()
        self.parent_cancelled = cancel_event
        self.lock = threading.Lock()
        self.stream = None

    def is_cancelled(self):
        return self.cancelled.is_set() or (
            self.parent_cancelled is not None and self.parent_cancelled.is_set()
        )

    def bind(self, stream):
        with self.lock:
            self.stream = stream
        if self.is_cancelled():
            self.close()

    def __iter__(self):
        with self.lock:
            stream = self.stream
        if stream is None or self.is_cancelled():
            return
        for chunk in stream:
            if self.is_cancelled():
                return
            yield chunk

    def close(self):
        self.cancelled.set()
        with self.lock:
            stream, self.stream = self.stream, None
        if stream is not None:
            stream.close()


class _TurnCancellation(threading.Event):
    def __init__(self, is_current):
        super().__init__()
        self.is_current = is_current

    def is_set(self):
        return super().is_set() or not self.is_current()


class _KeepAliveSSEStream(httpx.SyncByteStream):
    """Reuse complete HTTP/1 bodies without delaying a terminal SSE event."""

    def __init__(self, stream, complete_http1_length=None):
        self.stream = stream
        self.complete_http1_length = complete_http1_length

    def __iter__(self):
        tail = b""
        received = 0
        iterator = iter(self.stream)
        for chunk in iterator:
            received += len(chunk)
            if re.search(rb"(?:^|\n)data:\s*\[DONE\](?:\r?\n|$)", tail + chunk):
                # HTTP/1 with its entire declared body already read can finish
                # the parser immediately, retaining connection pooling. HTTP/2
                # END_STREAM and chunked trailers may arrive much later: never
                # withhold the completed answer while waiting for them.
                trailing = (list(iterator) if received == self.complete_http1_length
                            else iterator)
                yield chunk
                yield from trailing
                return
            tail = (tail + chunk)[-32:]
            yield chunk

    def close(self):
        self.stream.close()


def _prepare_keepalive_response(response):
    if (
        response.headers.get("content-type", "").lower().startswith("text/event-stream")
        and ("content-length" in response.headers or "chunked" in response.headers.get("transfer-encoding", ""))
    ):
        length = None
        if response.http_version == 'HTTP/1.1':
            try:
                candidate = int(response.headers.get('content-length', ''))
                if candidate >= 0:
                    length = candidate
            except ValueError:
                pass
        response.stream = _KeepAliveSSEStream(response.stream, length)


class LLMProvider(LLMProviderBase):
    supports_voice_prefix_cache = True

    def __init__(self, config):
        self._active_streams = {}
        self._active_streams_lock = threading.Lock()
        self._buffer_slots = threading.BoundedSemaphore(2)
        self.model_name = config.get("model_name")
        self.fallback_model_name = config.get("fallback_model_name")
        self.extra_body = config.get("extra_body") if isinstance(config.get("extra_body"), dict) else {}
        self.retry_connect = str(config.get("retry_connect", False)).lower() in ("true", "1", "yes")
        self.api_key = config.get("api_key")
        if "base_url" in config:
            self.base_url = config.get("base_url")
        else:
            self.base_url = config.get("url")
        host = (urlparse(self.base_url).hostname or '').lower()
        self.ark_seed = (host.endswith('.volces.com')
                         and str(self.model_name).startswith(('doubao-seed-2-', 'doubao-seed-2.')))

        timeout_config = config.get("timeout")
        if isinstance(timeout_config, dict):
            # 细粒度超时配置
            custom_timeout = httpx.Timeout(
                pool=timeout_config.get("pool", 2.0),
                connect=timeout_config.get("connect", 3.0),
                write=timeout_config.get("write", 5.0),
                read=timeout_config.get("read", 60.0)
            )
        elif isinstance(timeout_config, (int, float)) and timeout_config > 0:
            # 兼容旧的单一超时配置（整数或浮点数）
            custom_timeout = httpx.Timeout(timeout_config)
        else:
            # 未配置或配置无效，使用默认值
            custom_timeout = httpx.Timeout(300)

        param_defaults = {
            "max_tokens": int,
            "temperature": lambda x: round(float(x), 1),
            "top_p": lambda x: round(float(x), 1),
            "frequency_penalty": lambda x: round(float(x), 1),
        }

        for param, converter in param_defaults.items():
            value = config.get(param)
            try:
                setattr(
                    self,
                    param,
                    converter(value) if value not in (None, "") else None,
                )
            except (ValueError, TypeError):
                setattr(self, param, None)

        logger.debug(
            f"意图识别参数初始化: {self.temperature}, {self.max_tokens}, {self.top_p}, {self.frequency_penalty}"
        )

        model_key_msg = check_model_key("LLM", self.api_key)
        if model_key_msg:
            logger.bind(tag=TAG).error(model_key_msg)
        # Voice requests should reach a configured fallback on the first busy
        # response, rather than waiting for the SDK's hidden HTTP retries.
        has_fallback = (
            (self.fallback_model_name and self.fallback_model_name != self.model_name)
            or isinstance(config.get("fallback_provider"), dict)
        )
        default_retries = 0 if has_fallback else 2
        try:
            max_retries = int(config.get("max_retries", default_retries))
            if max_retries < 0:
                max_retries = default_retries
        except (TypeError, ValueError):
            max_retries = default_retries
        client_options = {}
        keepalive_expiry = config.get("http_keepalive_expiry", 25 if self.ark_seed else None)
        http2_enabled = str(config.get("http2", self.ark_seed)).lower() in ("true", "1", "yes")
        if http2_enabled:
            from importlib.util import find_spec
            http2_enabled = find_spec('h2') is not None
        if keepalive_expiry not in (None, ""):
            keepalive_expiry = float(keepalive_expiry)
            if not math.isfinite(keepalive_expiry) or keepalive_expiry <= 0:
                raise ValueError("http_keepalive_expiry must be a positive finite number")
        if http2_enabled or keepalive_expiry not in (None, ""):
            # HTTP/2 can cancel one SSE stream without discarding its TLS
            # connection. Opt in per model; endpoints may negotiate HTTP/1.1.
            client_options["http_client"] = httpx.Client(
                timeout=custom_timeout, follow_redirects=True, http2=http2_enabled,
                event_hooks={"request": [_attach_voice_transport],
                             "response": [_prepare_keepalive_response, _voice_transport_headers]},
                limits=httpx.Limits(
                    max_connections=100, max_keepalive_connections=20,
                    keepalive_expiry=keepalive_expiry if keepalive_expiry not in (None, "") else 5.0,
                ),
            )
        self.client = openai.OpenAI(
            api_key=self.api_key, base_url=self.base_url,
            timeout=custom_timeout, max_retries=max_retries,
            **client_options,
        )
        self.log_latency = str(config.get("log_latency", False)).lower() in ("true", "1", "yes")
        self._http_warmup_done = threading.Event()
        self._http_warmup_lock = threading.Lock()
        self._http_warmup_enabled = str(config.get("http_warmup", False)).lower() in ("true", "1", "yes")
        self._last_http_activity = 0.0
        self._http_warmup_interval = min(45.0, float(keepalive_expiry or 120) / 2)
        if self._http_warmup_enabled:
            self.prewarm_http(force=True)
        else:
            self._http_warmup_done.set()

    def prewarm_http(self, force=False, *, voice_reply=False):
        """Overlap idle TLS re-establishment with speech capture, never block ASR."""
        if not (self._http_warmup_enabled or voice_reply):
            return False
        if not force and time.monotonic() - self._last_http_activity < self._http_warmup_interval:
            return False
        if not self._http_warmup_lock.acquire(blocking=False):
            return False
        self._last_http_activity = time.monotonic()
        self._http_warmup_done.clear()
        threading.Thread(target=self._warm_http_connection, name="llm-http-warmup", daemon=True).start()
        return True

    def prewarm_voice(self):
        return self.prewarm_http(voice_reply=self.ark_seed)

    def _warm_http_connection(self):
        try:
            # Metadata GET opens TLS while device initialization / greeting runs.
            # It does not generate a chat completion or add anything to dialogue.
            self.client.with_options(timeout=5.0, max_retries=0).models.list()
        except Exception as error:
            logger.bind(tag=TAG).warning(f"LLM 连接预热未完成: {type(error).__name__}")
        finally:
            self._last_http_activity = time.monotonic()
            self._http_warmup_done.set()
            self._http_warmup_lock.release()

    @staticmethod
    def normalize_dialogue(dialogue):
        """自动修复 dialogue 中缺失 content 的消息"""
        for msg in dialogue:
            if "role" in msg and "content" not in msg:
                msg["content"] = ""
        return dialogue

    def _apply_thinking_disabled(self, request_params: dict):
        """根据域名自动禁用思考模式"""
        if getattr(self, "extra_body", None):
            request_params.setdefault("extra_body", {}).update(self.extra_body)
        host = (urlparse(self.base_url).hostname or '').lower()
        for disabled_domain, params in THINKING_DISABLED_DOMAINS.items():
            if host == disabled_domain or host.endswith('.' + disabled_domain):
                extra = request_params.setdefault("extra_body", {})
                for option in ("thinking", "enable_thinking", "thinking_budget", "reasoning_effort"):
                    extra.pop(option, None)
                extra.update(params)
                break

    def _create_with_connect_retry(self, request_params, cancelled=None):
        if cancelled is not None and cancelled():
            return None
        try:
            return self.client.chat.completions.create(**request_params)
        except openai.APIConnectionError as error:
            if cancelled is not None and cancelled():
                return None
            # ConnectError occurs before the HTTP request is sent. Retry once
            # without replaying read/write failures or any streamed content.
            if not getattr(self, "retry_connect", False) or not isinstance(error.__cause__, httpx.ConnectError):
                raise
            logger.bind(tag=TAG).warning("模型建连失败，立即重建一次连接")
            return self.client.chat.completions.create(**request_params)

    def _create_completion(self, request_params, cancelled=None):
        try:
            return self._create_with_connect_retry(request_params, cancelled)
        except openai.APIStatusError as error:
            if cancelled is not None and cancelled():
                return None
            body = error.body if isinstance(error.body, dict) else {}
            details = body.get("error", body)
            busy_code = details.get("code") if isinstance(details, dict) else None
            if (
                error.status_code != 429
                or str(busy_code) != "1305"
                or not self.fallback_model_name
                or self.fallback_model_name == request_params["model"]
            ):
                raise
            logger.bind(tag=TAG).warning(
                f"模型 {request_params['model']} 访问量过大，切换到 {self.fallback_model_name}"
            )
            return self._create_with_connect_retry({**request_params, "model": self.fallback_model_name}, cancelled)

    def detach_response(self, session_id, *, owner=None):
        """Capture the old stream before a new request can replace it."""
        with self._active_streams_lock:
            if owner is not None and getattr(self._active_streams.get(session_id), 'parent_cancelled', None) is not owner:
                return None
            return self._active_streams.pop(session_id, None)

    @contextmanager
    def _tracked_completion(self, session_id, request_params, cancel_event=None, transport_trace=None):
        lease = _CompletionLease(cancel_event)
        with self._active_streams_lock:
            # Failover may have been canceled before its lazy provider
            # generator started. It must not replace a newer active lease.
            if not lease.is_cancelled():
                previous = self._active_streams.get(session_id)
                self._active_streams[session_id] = lease
                if isinstance(previous, _CompletionLease):
                    # The old owner closes it when its read unwinds.
                    previous.cancelled.set()
        try:
            if not lease.is_cancelled():
                trace_token = _voice_transport.set(transport_trace)
                try:
                    lease.bind(self._create_completion(request_params, lease.is_cancelled))
                finally:
                    _voice_transport.reset(trace_token)
            yield lease
        finally:
            with self._active_streams_lock:
                if self._active_streams.get(session_id) is lease:
                    self._active_streams.pop(session_id, None)
            lease.close()
            self._last_http_activity = time.monotonic()

    def cancel_response(self, session_id):
        """Close just this session's HTTP stream; never cancel another device."""
        stream = self.detach_response(session_id)
        if stream is not None:
            stream.close()
            return True
        return False

    def buffered_response(self, session_id, dialogue, *, is_current, **kwargs):
        """Read the SSE stream independently of the caller's output review."""
        cancel = _TurnCancellation(is_current)
        if cancel.is_set():
            return
        if not self._buffer_slots.acquire(blocking=False):
            yield from self.response(session_id, dialogue, _cancel_event=cancel, **kwargs)
            return

        chunks = Queue(maxsize=32)
        finished = object()

        def enqueue(value):
            while not cancel.is_set():
                try:
                    chunks.put(value, timeout=.05)
                    return True
                except Full:
                    continue
            return False

        def read():
            response = None
            try:
                response = self.response(session_id, dialogue, _cancel_event=cancel, **kwargs)
                for chunk in response:
                    if not enqueue(chunk):
                        break
            except Exception as error:
                enqueue(error)
            finally:
                try:
                    close = getattr(response, 'close', None)
                    if close is not None:
                        with suppress(Exception):
                            close()
                    enqueue(finished)
                finally:
                    self._buffer_slots.release()

        reader = threading.Thread(target=read, name="openai-voice-reader", daemon=True)
        try:
            reader.start()
        except RuntimeError:
            self._buffer_slots.release()
            raise
        try:
            while not cancel.is_set():
                try:
                    item = chunks.get(timeout=.05)
                except Empty:
                    continue
                if item is finished or cancel.is_set():
                    return
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            cancel.set()
            old = self.detach_response(session_id, owner=cancel)
            if old is not None:
                with suppress(Exception):
                    old.close()

    def response(self, session_id, dialogue, **kwargs):
        started = time.perf_counter()
        first_content = True
        last_content_at = None
        longest_gap = 0
        content_chars = 0
        dialogue = self.normalize_dialogue(dialogue)

        request_params = {
            "model": self.model_name,
            "messages": dialogue,
            "stream": True,
        }

        # 添加可选参数,只有当参数不为None时才添加
        optional_params = {
            "max_tokens": kwargs.get("max_tokens", self.max_tokens),
            "temperature": kwargs.get("temperature", self.temperature),
            "top_p": kwargs.get("top_p", self.top_p),
            "frequency_penalty": kwargs.get("frequency_penalty", self.frequency_penalty),
        }

        for key, value in optional_params.items():
            if value is not None:
                request_params[key] = value

        # 禁用思考模式
        self._apply_thinking_disabled(request_params)

        voice_cache = kwargs.get('voice_prefix_cache') is True and getattr(self, 'ark_seed', False)
        cached_tokens = None
        prompt_tokens = None
        transport_trace = _VoiceTransport() if voice_cache else None
        if voice_cache:
            cache_scope = kwargs.get('voice_prefix_scope') or session_id
            scope = f'{self.model_name}:{cache_scope}'.encode()
            request_params.setdefault('extra_body', {}).setdefault(
                'prompt_cache_key', 's31-' + sha256(scope).hexdigest()[:32])
            request_params['stream_options'] = {'include_usage': True}

        with self._tracked_completion(session_id, request_params, kwargs.get("_cancel_event"),
                                      transport_trace) as responses:
            headers_ms = round((time.perf_counter() - started) * 1000)
            is_active = True
            try:
                for chunk in responses:
                    if voice_cache and getattr(chunk, 'usage', None):
                        usage = chunk.usage
                        prompt_tokens = getattr(usage, 'prompt_tokens', None)
                        cached_tokens = getattr(getattr(usage, 'prompt_tokens_details', None), 'cached_tokens', None)
                    try:
                        delta = chunk.choices[0].delta if getattr(chunk, "choices", None) else None
                        content = getattr(delta, "content", "") if delta else ""
                    except IndexError:
                        content = ""
                    if content:
                        now = time.perf_counter()
                        if last_content_at is not None:
                            longest_gap = max(longest_gap, now - last_content_at)
                        last_content_at = now
                        content_chars += len(content)
                        if "<think>" in content:
                            is_active = False
                            content = content.split("<think>")[0]
                        if "</think>" in content:
                            is_active = True
                            content = content.split("</think>")[-1]
                        if is_active:
                            if first_content and content.strip():
                                first_content = False
                                if voice_cache:
                                    logger.bind(tag=TAG).info('S31_MODEL_FIRST headersMs={} textMs={}',
                                                              headers_ms, round((now - started) * 1000))
                                    transport_trace.report()
                                elif getattr(self, "log_latency", False):
                                    logger.bind(tag=TAG).info(f"LLM 首字耗时: {time.perf_counter() - started:.3f}s")
                            yield content
            finally:
                if voice_cache and cached_tokens is not None:
                    logger.bind(tag=TAG).info('S31_MODEL_PREFIX cachedTokens={} promptTokens={}',
                                              cached_tokens, prompt_tokens)
                if getattr(self, "log_latency", False):
                    logger.bind(tag=TAG).info(
                        f"LLM 流式统计: chars={content_chars}, totalMs={round((time.perf_counter()-started)*1000)}, "
                        f"maxContentGapMs={round(longest_gap*1000)}"
                    )

    def response_with_functions(self, session_id, dialogue, functions=None, **kwargs):
        dialogue = self.normalize_dialogue(dialogue)

        request_params = {
            "model": self.model_name,
            "messages": dialogue,
            "stream": True,
            "tools": functions,
        }

        optional_params = {
            "max_tokens": kwargs.get("max_tokens", self.max_tokens),
            "temperature": kwargs.get("temperature", self.temperature),
            "top_p": kwargs.get("top_p", self.top_p),
            "frequency_penalty": kwargs.get("frequency_penalty", self.frequency_penalty),
        }

        for key, value in optional_params.items():
            if value is not None:
                request_params[key] = value

        # 禁用思考模式
        self._apply_thinking_disabled(request_params)

        with self._tracked_completion(session_id, request_params, kwargs.get("_cancel_event")) as stream:
            for chunk in stream:
                if getattr(chunk, "choices", None):
                    delta = chunk.choices[0].delta
                    content = getattr(delta, "content", "")
                    tool_calls = getattr(delta, "tool_calls", None)
                    yield content, tool_calls
                elif isinstance(getattr(chunk, "usage", None), CompletionUsage):
                    usage_info = getattr(chunk, "usage", None)
                    logger.bind(tag=TAG).info(
                        f"Token 消耗：输入 {getattr(usage_info, 'prompt_tokens', '未知')}，"
                        f"输出 {getattr(usage_info, 'completion_tokens', '未知')}，"
                        f"共计 {getattr(usage_info, 'total_tokens', '未知')}"
                    )
