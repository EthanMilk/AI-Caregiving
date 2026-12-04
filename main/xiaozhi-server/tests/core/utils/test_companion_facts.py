import httpx
import pytest
from datetime import datetime

from core.utils import companion_facts


@pytest.mark.asyncio
async def test_clock_uses_shanghai_time_without_a_model_or_weather_service(monkeypatch):
    class Clock:
        @staticmethod
        def now(zone):
            assert str(zone)=='Asia/Shanghai'
            return datetime(2026,11,14,17,8)
    monkeypatch.setattr(companion_facts,'datetime',Clock)
    assert await companion_facts.companion_fact({},'现在几点了？')=='按北京时间，现在是17点08分。'
    assert companion_facts.companion_fact_title('现在几点了？')=='时间'
    assert await companion_facts.companion_fact({},'故事里的小猫几点回家？') is None


@pytest.mark.asyncio
async def test_date_and_unnamed_city_require_no_provider(monkeypatch):
    def unexpected_client(**kwargs):
        pytest.fail('no HTTP request expected')

    monkeypatch.setattr(companion_facts.httpx, 'AsyncClient', unexpected_client)
    assert '北京时间' in await companion_facts.companion_fact({}, '今天是哪一年？')
    assert '哪个城市' in await companion_facts.companion_fact({}, '今天天气怎么样')
    assert await companion_facts.companion_fact({}, '我想知道为什么会有天气变化') is None


@pytest.mark.asyncio
async def test_current_weather_requests_only_named_city_and_bounded_coordinates(monkeypatch):
    calls = []

    def provider(request):
        calls.append(request)
        assert request.headers['X-QW-Api-Key'] == 'fixture-key'
        if len(calls) == 1:
            assert request.url.params['location'] == '北京'
            return httpx.Response(200, json={'location': [
                {'name': '东城区', 'lat': '39.928', 'lon': '116.416'},
                {'name': '北京市', 'lat': '39.902', 'lon': '116.409'},
            ]})
        assert request.url.path == '/weather/v1/current/39.90/116.41'
        return httpx.Response(200, json={'condition': {'text': '少云'}, 'temperature': {'value': 21.7, 'unit': '°C'}})

    # The suite's global network shim replaces the public constructor. This
    # test needs the real client only with its explicit in-memory transport;
    # no DNS lookup or external connection is permitted or needed.
    from httpx._client import AsyncClient as client
    monkeypatch.setattr(companion_facts.httpx, 'AsyncClient',
                        lambda **kwargs: client(transport=httpx.MockTransport(provider), **kwargs))
    config = {'plugins': {'get_weather': {'api_host': 'example.qweatherapi.com', 'api_key': 'fixture-key'}}}
    result = await companion_facts.companion_fact(config, '北京今天天气怎么样')
    assert '北京市少云' in result and '22摄氏度' in result
    assert len(calls) == 2
