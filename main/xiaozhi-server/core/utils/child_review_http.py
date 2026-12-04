"""One bounded review transport per service loop; no credentials or decisions cached."""
import asyncio
from contextlib import asynccontextmanager
from http.cookiejar import CookieJar, DefaultCookiePolicy
import threading
import time
import weakref

import httpx

_LOOP_SLOT = '_xiaozhi_child_review_http'
_S31_WORKER_SLOT = '_xiaozhi_s31_review_exchange'


class _NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie, request):
        return False

    def return_ok(self, cookie, request):
        return False

    def domain_return_ok(self, domain, request):
        return False


def _new_client(timeout_seconds):
    return httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=1),
        limits=httpx.Limits(max_connections=4, max_keepalive_connections=4,
                            keepalive_expiry=20), trust_env=False,
        cookies=CookieJar(policy=_NoCookies()))


class _LoopPool:
    def __init__(self, loop, timeout_seconds):
        self.loop = weakref.ref(loop)
        self.timeout_seconds = timeout_seconds
        self.slots = asyncio.Semaphore(4)
        self.users = set()
        self.client = None
        self.creating = None
        self.closing = threading.Event()
        self.close_task = None

    def _construct(self):
        # Trust-store loading remains off the audio/capture event loop. If
        # shutdown wins, this never-used client has no owner-loop connections.
        client = _new_client(self.timeout_seconds)
        if self.closing.is_set():
            asyncio.run(client.aclose())
            raise RuntimeError('REVIEW_HTTP_CLOSED')
        return client

    async def _client(self, deadline):
        if self.closing.is_set():
            raise RuntimeError('REVIEW_HTTP_CLOSED')
        if self.client is None:
            if self.creating is None:
                self.creating = asyncio.create_task(asyncio.to_thread(self._construct))
                # A timed-out requester must not orphan a late construction error.
                self.creating.add_done_callback(lambda t: None if t.cancelled() else t.exception())
            try:
                self.client = await asyncio.wait_for(asyncio.shield(self.creating),
                    timeout=max(0, deadline - time.monotonic()))
            except Exception:
                if self.creating.done() and not self.closing.is_set():
                    self.creating = None  # A later request may retry initialization.
                raise
        if self.closing.is_set():
            raise RuntimeError('REVIEW_HTTP_CLOSED')
        return self.client

    @asynccontextmanager
    async def lease(self, deadline):
        if self.loop() is not asyncio.get_running_loop() or self.closing.is_set():
            raise RuntimeError('REVIEW_HTTP_OWNER_OR_CLOSED')
        await asyncio.wait_for(self.slots.acquire(), max(0, deadline-time.monotonic()))
        task = asyncio.current_task()
        self.users.add(task)
        try:
            yield await self._client(deadline)
        finally:
            self.users.discard(task)
            self.slots.release()

    async def close(self, timeout):
        if self.loop() is not asyncio.get_running_loop():
            raise RuntimeError('REVIEW_HTTP_OWNER')
        if self.close_task is None:
            self.closing.set()  # New leases fail before the shutdown task yields.
            self.close_task = asyncio.create_task(self._finish_close(timeout))
        return await asyncio.shield(self.close_task)

    async def _finish_close(self, timeout):
        deadline = time.monotonic() + max(.1, timeout)
        users = [task for task in self.users if task is not asyncio.current_task()]
        for task in users:
            task.cancel()
        if users:
            await asyncio.wait(users, timeout=min(.5, max(0, deadline-time.monotonic())))
        client = self.client
        if client is None and self.creating is not None:
            try:
                client = await asyncio.wait_for(asyncio.shield(self.creating),
                    timeout=max(0, deadline-time.monotonic()))
            except (Exception, asyncio.CancelledError):
                # _construct closes a late, never-used client in its worker.
                return self.creating.done()
        if client is not None:
            try:
                await asyncio.wait_for(client.aclose(), max(0, deadline-time.monotonic()))
            except Exception:
                return False
        return True


@asynccontextmanager
async def lease_review_client(deadline, owner_loop=None, timeout_seconds=28):
    loop = asyncio.get_running_loop()
    if owner_loop is not None and owner_loop is not loop:
        raise RuntimeError('REVIEW_HTTP_OWNER')
    pool = getattr(loop, _LOOP_SLOT, None)
    if pool is None:
        pool = _LoopPool(loop, timeout_seconds)
        setattr(loop, _LOOP_SLOT, pool)
    async with pool.lease(deadline) as client:
        yield client


class _ReviewExchange:
    """Keep signed-device HTTP reads independent of the audio event loop."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.stopping = False
        self.worker = threading.Thread(target=self._run, name='s31-review-http', daemon=True)
        self.worker.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        try:
            self.loop.run_forever()
        finally:
            async def finish():
                pool = getattr(self.loop, _LOOP_SLOT, None)
                if pool is not None:
                    await pool.close(.8)
            self.loop.run_until_complete(finish())
            self.loop.close()

    async def _post(self, url, headers, payload, deadline):
        started = time.monotonic()
        header_epoch_ms = None

        async def trace(event, _info):
            nonlocal header_epoch_ms
            if event.endswith('.receive_response_headers.complete'):
                header_epoch_ms = time.time_ns() // 1_000_000

        async with lease_review_client(deadline, timeout_seconds=6) as client:
            sending = time.monotonic()
            remaining = deadline - sending
            if remaining <= 0:
                raise asyncio.TimeoutError
            async with client.stream('POST', url, headers=headers, json=payload,
                                     extensions={'trace': trace},
                                     timeout=httpx.Timeout(remaining, connect=min(1., remaining))) as response:
                arrived = time.monotonic()
                if header_epoch_ms is None:
                    header_epoch_ms = time.time_ns() // 1_000_000
                await response.aread()
                finished = time.monotonic()
                return response, sending, arrived, finished, started, header_epoch_ms

    async def post(self, url, headers, payload, deadline):
        if self.stopping:
            raise RuntimeError('REVIEW_HTTP_CLOSED')
        job = asyncio.run_coroutine_threadsafe(self._post(url, headers, payload, deadline), self.loop)
        return await asyncio.wrap_future(job)

    async def close(self, timeout):
        if not self.stopping:
            self.stopping = True
            self.loop.call_soon_threadsafe(self.loop.stop)
        await asyncio.to_thread(self.worker.join, timeout)
        return not self.worker.is_alive()


async def s31_review_exchange(url, headers, payload, deadline):
    loop = asyncio.get_running_loop()
    exchange = getattr(loop, _S31_WORKER_SLOT, None)
    if exchange is None:
        exchange = _ReviewExchange()
        setattr(loop, _S31_WORKER_SLOT, exchange)
    response, sending, arrived, finished, started, header_epoch = await exchange.post(url, headers, payload, deadline)
    metrics = {'reviewIoQueueMs': round((sending - started) * 1000),
               'reviewHeaderMs': round((arrived - sending) * 1000),
               'reviewBodyMs': round((finished - arrived) * 1000),
               'reviewResumeMs': round((time.monotonic() - finished) * 1000)}
    try:
        decision = int(response.headers['X-S31-Review-Decision-Ms'])
        ready = int(response.headers['X-S31-Review-Ready-Ms'])
        log = int(response.headers['X-S31-Review-Log-Ms'])
    except (KeyError, ValueError):
        return response, metrics
    if 0 <= log <= 30_000 and 0 <= ready - decision <= 30_000 and 0 <= header_epoch - ready <= 30_000:
        metrics.update(reviewManagerLogMs=log, reviewManagerDecisionToReadyMs=ready - decision,
                       reviewManagerReadyToHeaderMs=header_epoch - ready)
    return response, metrics


async def close_review_client(timeout=2):
    """Call while the service loop is alive, after closing its WebSocket server."""
    loop = asyncio.get_running_loop()
    pool = getattr(loop, _LOOP_SLOT, None)
    exchange = getattr(loop, _S31_WORKER_SLOT, None)
    jobs = []
    if pool is not None:
        jobs.append(pool.close(timeout))
    if exchange is not None:
        jobs.append(exchange.close(timeout))
    return all(await asyncio.gather(*jobs))
