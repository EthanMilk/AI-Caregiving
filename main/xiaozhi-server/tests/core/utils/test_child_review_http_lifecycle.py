import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from core.utils import child_review_http as pool
from core.utils import child_safety as safety


def connection():
    return SimpleNamespace(loop=asyncio.get_running_loop(),
        config={'manager-api': {'url': 'http://manager.invalid', 'secret': 'first'}},
        device_id='02:00:00:00:00:81', session_id='synthetic', pet_input_generation=1,
        monitor_generation=1, stop_event=asyncio.Event(),
        pet_settings={'bound': True, 'childId': 'synthetic', 'version': '1:2:3'})


def approved(request):
    return httpx.Response(200, request=request, json={'code': 0, 'data': {
        'allowed': True, 'decision': 'ALLOW', 'category': 'SAFE',
        'help': False, 'clarify': False, 'version': '1:2:3', 'reviewSource': 'MODEL'}})


def install(monkeypatch, handler):
    clients = []
    actual_client = httpx.AsyncClient
    def create(**kwargs):
        client = actual_client(transport=httpx.MockTransport(handler), **kwargs)
        clients.append(client)
        return client
    monkeypatch.setattr(pool.httpx, 'AsyncClient', create)
    from core.utils.learning_trace import learning_trace
    monkeypatch.setattr(learning_trace, 'record', AsyncMock())
    return clients


@pytest.mark.asyncio
async def test_async_and_sync_requests_reuse_transport_but_rotate_credentials(monkeypatch):
    headers = []
    def handle(request):
        headers.append((request.headers['Authorization'],request.headers.get('Cookie')))
        response = approved(request)
        response.headers['Set-Cookie'] = 'session=synthetic; Path=/'
        return response
    clients = install(monkeypatch, handle)
    conn = connection()
    try:
        assert (await safety.review(conn, '普通问题'))['allowed'] is True
        conn.config['manager-api']['secret'] = 'rotated'
        conn.pet_settings['childId'] = 'another-synthetic-child'
        assert (await asyncio.to_thread(safety.review_sync, conn, '普通回答'))['allowed'] is True
        assert headers == [('Bearer first',None), ('Bearer rotated',None)]
        assert len(clients) == 1
        assert len(clients[0].cookies) == 0
    finally:
        assert await pool.close_review_client(.5)
    assert clients[0].is_closed


@pytest.mark.asyncio
async def test_foreign_loop_and_closed_pool_fail_without_cross_loop_http(monkeypatch):
    calls = []
    clients = install(monkeypatch, lambda request: (calls.append(1), approved(request))[1])
    conn = connection()
    assert (await safety.review(conn, '先核对'))['allowed'] is True
    async def foreign():
        return await safety.review(conn, '跨循环调用')
    result = await asyncio.to_thread(lambda: asyncio.run(foreign()))
    assert result['allowed'] is False
    assert len(calls) == 1 and len(clients) == 1
    assert await pool.close_review_client(.5)
    assert (await safety.review(conn, '关闭后请求'))['allowed'] is False
    assert len(calls) == 1 and clients[0].is_closed


@pytest.mark.asyncio
async def test_shutdown_cancels_inflight_review_and_closes_actual_client(monkeypatch):
    entered = asyncio.Event()
    async def handle(request):
        entered.set()
        await asyncio.Event().wait()
    clients = install(monkeypatch, handle)
    task = asyncio.create_task(safety.review(connection(), '在途请求'))
    await asyncio.wait_for(entered.wait(), .5)
    assert await pool.close_review_client(.5)
    with pytest.raises(asyncio.CancelledError):
        await task
    assert clients[0].is_closed


@pytest.mark.asyncio
async def test_transport_failure_and_stale_approval_remain_fail_closed(monkeypatch):
    conn = connection()
    count = 0
    def handle(request):
        nonlocal count
        count += 1
        if count == 1:
            raise httpx.ReadTimeout('synthetic failure')
        conn.pet_input_generation += 1
        return approved(request)
    clients = install(monkeypatch, handle)
    try:
        assert (await safety.review(conn, '请求失败'))['allowed'] is False
        stale = await safety.review(conn, '旧版本结果')
        assert stale['allowed'] is False and stale['superseded'] is True
        assert len(clients) == 1
    finally:
        assert await pool.close_review_client(.5)
    assert clients[0].is_closed
