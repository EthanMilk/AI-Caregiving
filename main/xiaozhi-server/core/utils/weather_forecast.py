"""Bounded public-city forecasts; never location tracking or observations.

7Timer's current first-party usage policy permits free and paid software:
https://github.com/Yeqzids/7timer-issues/wiki/Wiki#usage (updated April 2026).
Its old 2012 documentation has older terms; retain the current source in audit.
"""
import asyncio
from collections import OrderedDict
from datetime import datetime, timedelta, timezone
import json
import math
import threading
import time
from zoneinfo import ZoneInfo
import httpx

ENDPOINT = 'https://www.7timer.info/bin/api.pl'
SOURCE = 'https://github.com/Yeqzids/7timer-issues/wiki/Wiki'
# Public city centres, rounded to about a kilometre; no home/device coordinates.
CITIES = {'北京': (39.90,116.40), '上海': (31.23,121.47), '广州': (23.13,113.26),
          '深圳': (22.54,114.06), '杭州': (30.27,120.15), '成都': (30.66,104.06),
          '武汉': (30.59,114.30), '南京': (32.06,118.80)}
CONDITIONS = {'clear':'晴','pcloudy':'少云','mcloudy':'多云','cloudy':'阴',
              'humid':'潮湿','lightrain':'小雨','oshower':'局地阵雨','ishower':'间歇阵雨',
              'lightsnow':'小雪','rain':'有雨','snow':'有雪','rainsnow':'雨夹雪',
              'ts':'雷暴','tsrain':'雷雨'}
_cache = OrderedDict()
_cache_lock = threading.Lock()


def forecast_text(body, city, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError('timezone required')
    if not isinstance(body,dict) or body.get('product') != 'civil':
        raise ValueError('unexpected forecast product')
    initialization=datetime.strptime(str(body['init']),'%Y%m%d%H').replace(tzinfo=timezone.utc)
    if not -timedelta(hours=1) <= now-initialization <= timedelta(hours=24):
        raise ValueError('forecast initialization is stale or in the future')
    series=body.get('dataseries')
    if not isinstance(series,list) or not 1 <= len(series) <= 128:
        raise ValueError('invalid forecast series')
    candidates=[]
    for entry in series:
        if not isinstance(entry,dict) or type(entry.get('timepoint')) is not int or not 0<=entry['timepoint']<=192:
            continue
        when=initialization+timedelta(hours=entry['timepoint'])
        if not -timedelta(hours=3) <= now-when <= timedelta(hours=3,minutes=30):
            continue
        condition=str(entry.get('weather','')).removesuffix('day').removesuffix('night')
        value=entry.get('temp2m')
        if condition not in CONDITIONS or type(value) not in (int,float) or not math.isfinite(value) or not -100<=value<=70:
            continue
        candidates.append((when,CONDITIONS[condition],round(value)))
    if not candidates:
        raise ValueError('no current forecast period')
    past=[item for item in candidates if item[0]<=now]
    when,condition,degrees=max(past,key=lambda item:item[0]) if past else min(candidates,key=lambda item:item[0])
    local=when.astimezone(ZoneInfo('Asia/Shanghai'))
    date='今天' if local.date()==now.astimezone(ZoneInfo('Asia/Shanghai')).date() else f'{local.month}月{local.day}日'
    return f'7Timer预报显示，{city}{date}{local.hour}点这一时段{condition}，约{degrees}摄氏度。'


async def _fetch(city):
    latitude,longitude=CITIES[city]
    # TLS setup can read a trust store: keep it off the audio event loop.
    client=await asyncio.to_thread(httpx.AsyncClient,trust_env=False,
        timeout=httpx.Timeout(9,connect=3),headers={'User-Agent':'XiaoZhiPetLocalPrototype/0.9.8'})
    async with client:
        async with client.stream('GET',ENDPOINT,params={'lat':f'{latitude:.2f}',
            'lon':f'{longitude:.2f}','product':'civil','output':'json','unit':'metric'}) as response:
            response.raise_for_status()
            raw=bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw)>131072:
                    raise ValueError('forecast response exceeds bounded size')
    return json.loads(raw)


async def public_city_forecast(city):
    city=city.removesuffix('市')
    if city not in CITIES:
        return '这个城市暂未接入天气预报，可以先查询北京、上海、广州、深圳、杭州、成都、武汉或南京。'
    clock=time.monotonic()
    with _cache_lock:
        cached=_cache.get(city)
        if cached and cached[0]>clock:
            _cache.move_to_end(city)
            body=cached[1]
        else:
            body=None
    if body is None:
        body=await asyncio.wait_for(_fetch(city),10.5)
        # Validate before publishing a response to other children/connections.
        forecast_text(body,city)
        with _cache_lock:
            _cache[city]=(time.monotonic()+600,body)
            _cache.move_to_end(city)
            while len(_cache)>len(CITIES):
                _cache.popitem(last=False)
    # Format dates again when reusing data across local midnight.
    return forecast_text(body,city)
