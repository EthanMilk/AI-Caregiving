"""Deterministic date and current weather replies for an authorized companion turn."""
import asyncio
from datetime import datetime
import re
from zoneinfo import ZoneInfo

import httpx


_DATE = re.compile(r'(?:请问)?(?:今天|现在)(?:是)?(?:哪一年|几几年|几月几号|几月几日|几号|星期几|周几|什么日期)')
_CLOCK = re.compile(r'(?:请问)?(?:现在|当前)(?:是)?(?:几点(?:钟)?(?:了)?|什么时间|多少点)')
_WEATHER = re.compile(
    r'(?:请)?(?:帮我)?(?:查(?:一下)?|告诉我)?'
    r'(?P<city>(?!(?:我|你|他|她|这|那|附近))[\u4e00-\u9fff]{2,8}?)?'
    r'(?:今天|现在|当前)?(?:的)?(?:天气|气温)(?:怎么样|如何|多少(?:度)?|好吗)?'
)


async def companion_fact(config, text):
    if not isinstance(text, str):
        return None
    value = text.strip().rstrip('。！？!?')
    if _CLOCK.fullmatch(value):
        now = datetime.now(ZoneInfo('Asia/Shanghai'))
        return f'按北京时间，现在是{now.hour}点{now.minute:02d}分。'
    if _DATE.fullmatch(value):
        today = datetime.now(ZoneInfo('Asia/Shanghai'))
        weekday = '一二三四五六日'[today.weekday()]
        return f'按北京时间，今天是{today.year}年{today.month}月{today.day}日，星期{weekday}。'
    match = _WEATHER.fullmatch(value)
    if not match:
        return None
    settings = config.get('plugins', {}).get('get_weather', {})
    city = match.group('city') or settings.get('default_location')
    if city in ('今天', '现在', '当前'):
        city = settings.get('default_location')
    if not isinstance(city, str) or not re.fullmatch(r'[\u4e00-\u9fff]{2,8}', city):
        return '想查哪个城市的天气？例如可以说北京今天天气怎么样。'
    host, key = settings.get('api_host', ''), settings.get('api_key')
    if not host and not key and settings.get('public_forecast',True):
        from core.utils.weather_forecast import public_city_forecast
        try:
            return await public_city_forecast(city)
        except (asyncio.TimeoutError,httpx.HTTPError,KeyError,TypeError,ValueError,AttributeError):
            return '天气预报暂时查不到，可以稍后再问。'
    if not isinstance(host, str) or not re.fullmatch(r'[a-z0-9-]+\.qweatherapi\.com', host, re.IGNORECASE) or not key:
        return '实时天气服务还没有配置。'
    try:
        return await asyncio.wait_for(_current_weather(host, key, city), timeout=4)
    except (asyncio.TimeoutError, httpx.HTTPError, KeyError, TypeError, ValueError, AttributeError):
        return '实时天气暂时查不到，可以稍后再问。'


def companion_fact_title(text):
    value = text.strip().rstrip('。！？!?') if isinstance(text, str) else ''
    return ('时间' if _CLOCK.fullmatch(value) else '日期' if _DATE.fullmatch(value)
            else '天气' if _WEATHER.fullmatch(value) else None)


async def _current_weather(host, key, city):
    async with httpx.AsyncClient(headers={'X-QW-Api-Key': key}, trust_env=False) as client:
        base = 'https://' + host
        response = await client.get(base + '/geo/v2/city/lookup',
                                    params={'location': city, 'lang': 'zh', 'range': 'cn', 'number': 5})
        response.raise_for_status()
        locations = response.json().get('location', [])
        exact = [item for item in locations if item.get('name', '').removesuffix('市') == city.removesuffix('市')]
        if len(exact) != 1:
            return '没有唯一匹配的城市，可以换一个明确的城市名称。'
        item = exact[0]
        lat, lon = float(item['lat']), float(item['lon'])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError('invalid weather coordinates')
        response = await client.get(f'{base}/weather/v1/current/{lat:.2f}/{lon:.2f}', params={'lang': 'zh'})
        response.raise_for_status()
        weather = response.json()
        condition = weather['condition']['text']
        temp = weather['temperature']
        degrees = float(temp['value'])
        if not (temp['unit'] == '°C' and -100 <= degrees <= 70
                and re.fullmatch(r'[\u4e00-\u9fff]{1,16}', condition)):
            raise ValueError('invalid current weather')
        return f'和风天气的实时数据显示，{item["name"]}{condition}，约{round(degrees)}摄氏度。'
