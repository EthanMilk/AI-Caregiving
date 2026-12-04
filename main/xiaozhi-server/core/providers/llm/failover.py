"""Switch cloud providers only before a response has produced any content."""
import threading
import time

import openai

from config.logger import setup_logging

logger = setup_logging()


class ModelCoolingDown(RuntimeError):
    status_code = 429

    def __init__(self, retry_after_seconds):
        self.retry_after_seconds = max(1, min(300, float(retry_after_seconds)))
        super().__init__('Model rate limit cooldown is active')


class CapturedStreams:
    def __init__(self, streams):
        self.streams = streams

    def close(self):
        for stream in self.streams:
            try:
                stream.close()
            except Exception:
                pass


class FailoverLLM:
    def __init__(self, primary, backup=None, cooldown=90):
        self.primary, self.backup = primary, backup
        self.cooldown = max(5, min(300, float(cooldown)))
        self.retry_at = 0
        self.lock = threading.Lock()
        self.probing = False
        self.requests = {}
        self.failure_revision = 0

    def __getattr__(self, name):
        return getattr(self.primary, name)

    @staticmethod
    def transient(error):
        return isinstance(error, openai.APIConnectionError) or (
            isinstance(error, openai.APIStatusError)
            and (error.status_code == 429 or 500 <= error.status_code < 600)
        )

    def _response(self, method, session_id, dialogue, *args, **kwargs):
        cancelled = threading.Event()
        with self.lock:
            previous = self.requests.get(session_id)
            if previous is not None:
                previous.set()
            self.requests[session_id] = cancelled
            failure_revision = self.failure_revision
            primary = time.monotonic() >= self.retry_at and not self.probing
            probe = primary and self.retry_at > 0
            if probe:
                self.probing = True
        stream = None
        emitted = False
        provider_kwargs = {**kwargs, "_cancel_event": cancelled}
        try:
            if cancelled.is_set():
                return
            if not primary and self.backup is None:
                raise ModelCoolingDown(self.retry_at - time.monotonic())
            selected = self.primary if primary else self.backup
            stream = getattr(selected, method)(session_id, dialogue, *args, **provider_kwargs)
            for part in stream:
                if cancelled.is_set():
                    return
                # Tool deltas are content too: never replay an action on backup.
                if part and (not isinstance(part, (tuple, list)) or any(part)):
                    emitted = True
                yield part
            if primary:
                with self.lock:
                    # An older healthy request says nothing about a more
                    # recent busy/failed request from another device.
                    if not cancelled.is_set() and failure_revision == self.failure_revision:
                        self.retry_at = 0
        except Exception as error:
            if cancelled.is_set():
                return
            if not primary or not self.transient(error):
                raise
            # Without a configured backup, only a real upstream 429 starts
            # this circuit. Auth failures and ordinary timeouts stay visible.
            if self.backup is None and getattr(error, 'status_code', None) != 429:
                raise
            with self.lock:
                if cancelled.is_set():
                    return
                self.failure_revision += 1
                self.retry_at = time.monotonic() + self.cooldown
            if emitted:
                raise
            if self.backup is None:
                raise ModelCoolingDown(self.cooldown) from error
            logger.bind(tag=__name__).warning(
                f"主模型首字前暂不可用，切换备用模型；原因={type(error).__name__}"
            )
            if cancelled.is_set():
                return
            backup_stream = getattr(self.backup, method)(session_id, dialogue, *args, **provider_kwargs)
            try:
                for part in backup_stream:
                    if cancelled.is_set():
                        return
                    yield part
            finally:
                if hasattr(backup_stream, "close"):
                    backup_stream.close()
        finally:
            with self.lock:
                if self.requests.get(session_id) is cancelled:
                    self.requests.pop(session_id, None)
            if stream is not None and hasattr(stream, "close"):
                stream.close()
            if probe:
                with self.lock:
                    self.probing = False

    def response(self, session_id, dialogue, **kwargs):
        return self._response("response", session_id, dialogue, **kwargs)

    def response_with_functions(self, session_id, dialogue, functions=None, **kwargs):
        return self._response("response_with_functions", session_id, dialogue, functions, **kwargs)

    def detach_response(self, session_id):
        with self.lock:
            cancelled = self.requests.pop(session_id, None)
            if cancelled is not None:
                cancelled.set()
            # Both providers only detach an in-memory ownership lease here.
            # Keep replacement registration out until both old leases are
            # captured; closing their sockets still happens outside this lock.
            streams = [p.detach_response(session_id) for p in (self.primary, self.backup) if p is not None]
        streams = [s for s in streams if s is not None]
        return CapturedStreams(streams) if streams or cancelled is not None else None

    def cancel_response(self, session_id):
        streams = self.detach_response(session_id)
        if streams is not None:
            streams.close()
            return True
        return False

    def prewarm_http(self):
        primary = self.primary.prewarm_http()
        backup = self.backup.prewarm_http() if self.backup is not None else False
        return primary or backup
