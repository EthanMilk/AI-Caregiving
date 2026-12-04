"""Install request-scoped cancellation on a single GPT-SoVITS pipeline."""
import asyncio
from collections import OrderedDict
import contextvars
import re
import sys
import time

REQUEST_ID = contextvars.ContextVar("sovits_request_id", default=None)


class SynthesisOwnership:
    def __init__(self, pipeline, shield=asyncio.shield):
        self.pipeline, self.shield = pipeline, shield
        self.lock = asyncio.Lock()
        self.active = None
        self.cancelled = OrderedDict()

    def cancel(self, request_id):
        if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
            return False
        self.cancelled[request_id] = time.monotonic()
        while len(self.cancelled) > 128:
            self.cancelled.popitem(last=False)
        if self.active == request_id:
            self.pipeline.stop()
            return True
        return False

    async def run(self, handle, request_id, req, raw_streaming_mode=None):
        await self.lock.acquire()
        self.active = request_id
        owns_response = False
        cleanup_task = None

        async def cleanup(iterator=None, background=None):
            nonlocal cleanup_task
            if cleanup_task is None:
                async def close_and_release():
                    try:
                        try:
                            if iterator is not None and hasattr(iterator, "aclose"):
                                await iterator.aclose()
                        finally:
                            if background is not None:
                                await background()
                    finally:
                        self.active = None
                        self.lock.release()
                cleanup_task = asyncio.create_task(close_and_release())
            await self.shield(cleanup_task)

        try:
            # A disconnect can arrive before the queued request gets the GPU.
            at = self.cancelled.pop(request_id, None)
            if at is not None and time.monotonic() - at < 120:
                from starlette.responses import JSONResponse
                return JSONResponse({"error": "SYNTHESIS_CANCELLED"}, status_code=409)
            response = await handle(req, raw_streaming_mode=raw_streaming_mode)
            original = getattr(response, "body_iterator", None)
            if original is not None:
                from starlette.background import BackgroundTask
                background = getattr(response, "background", None)
                async def stream():
                    try:
                        async for chunk in original:
                            yield chunk
                    finally:
                        await cleanup(original, background)
                response.body_iterator = stream()
                response.background = BackgroundTask(cleanup, original, background)
                owns_response = True
            return response
        finally:
            if not owns_response:
                await cleanup()


class SynthesisConsole:
    """Vendor preprocessing prints normalized text in worker threads. One GPU
    owner spans the entire response iterator, including its background cleanup.
    """
    def __init__(self, stream, owner):
        self.stream, self.owner = stream, owner

    def write(self, value):
        if self.owner.active is not None:
            return len(value)
        return self.stream.write(value)

    def writelines(self, values):
        for value in values:
            self.write(value)

    def __getattr__(self, name):
        return getattr(self.stream, name)


class RequestIdentityMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        request_id = None
        if scope["type"] == "http" and scope.get("path") == "/tts":
            headers = dict(scope.get("headers", ()))
            value = headers.get(b"x-synthesis-id", b"").decode("ascii", "ignore")
            request_id = value if re.fullmatch(r"[0-9a-f]{32}", value) else None
        token = REQUEST_ID.set(request_id)
        try:
            await self.app(scope, receive, send)
        finally:
            REQUEST_ID.reset(token)


def install(api):
    from fastapi import Request
    from starlette.responses import JSONResponse
    owner = SynthesisOwnership(api.tts_pipeline, api._await_shielded)
    original = api.tts_handle
    # This install runs only in the dedicated local synthesis process. Access
    # logs, startup output, and the voice server's classified audit stay intact.
    sys.stdout = SynthesisConsole(sys.stdout, owner)
    sys.stderr = SynthesisConsole(sys.stderr, owner)

    async def handle(req, raw_streaming_mode=None):
        return await owner.run(original, REQUEST_ID.get(), req, raw_streaming_mode)
    api.tts_handle = handle
    api.APP.add_middleware(RequestIdentityMiddleware)

    @api.APP.get("/tts/diagnostics-capabilities")
    async def diagnostics_capabilities():
        return {"ownedSynthesisContentSuppressed": True}

    @api.APP.post("/tts/cancel")
    async def cancel(request: Request):
        body = await request.json()
        request_id = body.get("request_id") if isinstance(body, dict) else None
        if not isinstance(request_id, str) or not re.fullmatch(r"[0-9a-f]{32}", request_id):
            return JSONResponse({"error": "INVALID_REQUEST_ID"}, status_code=400)
        return {"cancelled": owner.cancel(request_id)}
    return owner
