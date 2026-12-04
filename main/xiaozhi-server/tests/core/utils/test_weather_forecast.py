from copy import deepcopy
from datetime import datetime, timezone
import httpx
import pytest
from core.utils import weather_forecast as weather
from core.utils import companion_facts

NOW=datetime(2026,11,14,13,45,tzinfo=timezone.utc)

def payload():
    return {'product':'civil','init':'2026111406','dataseries':[
        {'timepoint':3,'temp2m':12,'weather':'clearday'},
        {'timepoint':6,'temp2m':10,'weather':'clearnight'},
        {'timepoint':9,'temp2m':8,'weather':'pcloudynight'}]}


def test_forecast_has_source_and_period_and_never_claims_to_be_observed_weather():
    text=weather.forecast_text(payload(),'北京',NOW)
    assert '7Timer预报' in text and '北京今天20点' in text and '晴' in text and '10摄氏度' in text
    assert '实时' not in text


@pytest.mark.parametrize('initialization',['2026111200','2026111518','not-a-date'])
def test_stale_or_future_model_runs_cannot_be_presented_as_current(initialization):
    data=payload();data['init']=initialization
    with pytest.raises(ValueError):weather.forecast_text(data,'北京',NOW)


@pytest.mark.parametrize('entry',[
    {'timepoint':True,'temp2m':10,'weather':'clear'},
    {'timepoint':999,'temp2m':10,'weather':'clear'},
    {'timepoint':-1,'temp2m':10,'weather':'clear'},
    {'timepoint':6,'temp2m':True,'weather':'clear'},
    {'timepoint':6,'temp2m':float('nan'),'weather':'clear'},
    {'timepoint':6,'temp2m':1000,'weather':'clear'},
    {'timepoint':6,'temp2m':10,'weather':'<script>do something</script>'},
])
def test_malformed_values_and_remote_text_never_reach_child_reply(entry):
    data=payload();data['dataseries']=[entry]
    with pytest.raises(ValueError):weather.forecast_text(data,'北京',NOW)


def test_cached_forecast_keeps_its_date_across_local_midnight():
    text=weather.forecast_text(payload(),'北京',datetime(2026,11,14,16,5,tzinfo=timezone.utc))
    assert '11月14日23点' in text and '今天23点' not in text


@pytest.mark.asyncio
async def test_only_public_city_coordinates_are_sent_and_identical_requests_use_cache(monkeypatch):
    requests=[]
    def provider(request):
        requests.append(request)
        assert request.url.host=='www.7timer.info' and request.url.scheme=='https'
        assert set(request.url.params)=={'lat','lon','product','output','unit'}
        assert request.url.params['lat']=='39.90' and request.url.params['lon']=='116.40'
        assert 'Authorization' not in request.headers
        return httpx.Response(200,json=payload())
    from httpx._client import AsyncClient as client
    monkeypatch.setattr(weather.httpx,'AsyncClient',lambda **kwargs:client(transport=httpx.MockTransport(provider),**kwargs))
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return NOW.astimezone(tz) if tz else NOW
    monkeypatch.setattr(weather,'datetime',Clock)
    with weather._cache_lock:weather._cache.clear()
    try:
        one=await companion_facts.companion_fact({},'北京今天天气怎么样')
        two=await companion_facts.companion_fact({},'北京市今天天气怎么样')
        assert one==two and '7Timer预报' in one and len(requests)==1
    finally:
        with weather._cache_lock:weather._cache.clear()


@pytest.mark.asyncio
async def test_unknown_city_or_disabled_public_provider_cannot_make_external_requests(monkeypatch):
    async def unexpected(*args,**kwargs):pytest.fail('No network request expected')
    monkeypatch.setattr(weather,'_fetch',unexpected)
    assert '暂未接入' in await weather.public_city_forecast('未配置城市')
    disabled={'plugins':{'get_weather':{'public_forecast':False}}}
    assert '没有配置' in await companion_facts.companion_fact(disabled,'北京今天天气怎么样')


@pytest.mark.asyncio
async def test_failed_forecast_is_explained_without_inventing_conditions(monkeypatch):
    with weather._cache_lock:weather._cache.clear()
    async def fail(*args,**kwargs):raise httpx.ConnectTimeout('unavailable')
    monkeypatch.setattr(weather,'_fetch',fail)
    text=await companion_facts.companion_fact({},'北京今天天气怎么样')
    assert text=='天气预报暂时查不到，可以稍后再问。'
    assert not weather._cache
