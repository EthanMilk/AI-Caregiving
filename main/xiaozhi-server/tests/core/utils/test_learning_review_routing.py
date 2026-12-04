import asyncio
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.utils.recognized_turns import RecognizedTurnDispatcher


def connection():
    return SimpleNamespace(stop_event=asyncio.Event(), logger=MagicMock(), audio_input_stats={})


@pytest.mark.asyncio
async def test_confirmed_slow_review_finishes_after_the_normal_route_budget():
    c=connection();completed=[]
    dispatcher=RecognizedTurnDispatcher(c,timeout=.02,review_timeout=.15)
    async def route(conn,text):
        asyncio.current_task()._xiaozhi_safety_deadline=time.monotonic()+.12
        await asyncio.sleep(.06)
        completed.append(text)
    dispatcher.submit('讲简单一点',route)
    await asyncio.wait_for(dispatcher.task,.5)
    assert completed==['讲简单一点'] and c.audio_input_stats.get('routingTimeouts',0)==0


@pytest.mark.asyncio
async def test_unrelated_stalled_work_keeps_the_normal_timeout():
    c=connection();cancelled=asyncio.Event()
    dispatcher=RecognizedTurnDispatcher(c,timeout=.02,review_timeout=.15)
    async def route(conn,text):
        try:await asyncio.sleep(10)
        finally:cancelled.set()
    dispatcher.submit('普通问题',route)
    await asyncio.wait_for(dispatcher.task,.3)
    assert cancelled.is_set() and c.audio_input_stats['routingTimeouts']==1


@pytest.mark.asyncio
async def test_review_finishing_near_the_deadline_keeps_time_for_confirmed_display():
    c=connection();displayed=[]
    dispatcher=RecognizedTurnDispatcher(c,timeout=.05,review_timeout=.15)
    async def route(conn,text):
        task=asyncio.current_task();task._xiaozhi_safety_deadline=time.monotonic()+.12
        await asyncio.sleep(.035)
        task._xiaozhi_safety_deadline=None;task._xiaozhi_safety_finished=time.monotonic()
        await asyncio.sleep(.035)
        displayed.append(text)
    dispatcher.submit('开始今天的课程',route)
    await asyncio.wait_for(dispatcher.task,.4)
    assert displayed==['开始今天的课程'] and c.audio_input_stats.get('routingTimeouts',0)==0


@pytest.mark.asyncio
async def test_review_marker_still_has_a_whole_route_ceiling():
    c=connection();cancelled=asyncio.Event()
    dispatcher=RecognizedTurnDispatcher(c,timeout=.02,review_timeout=.08)
    async def route(conn,text):
        asyncio.current_task()._xiaozhi_safety_deadline=time.monotonic()+1000
        try:await asyncio.sleep(10)
        finally:cancelled.set()
    dispatcher.submit('讲简单一点',route)
    await asyncio.wait_for(dispatcher.task,.3)
    assert cancelled.is_set() and c.audio_input_stats['routingTimeouts']==1


@pytest.mark.asyncio
async def test_spoken_stop_cancels_a_review_without_waiting_for_its_extended_budget():
    c=connection();started=asyncio.Event();cancelled=asyncio.Event();spoken=[]
    dispatcher=RecognizedTurnDispatcher(c,timeout=.02,review_timeout=.2)
    async def review(conn,text):
        asyncio.current_task()._xiaozhi_safety_deadline=time.monotonic()+.2
        started.set()
        try:
            await asyncio.sleep(10)
            spoken.append('过时课程')
        finally:cancelled.set()
    async def stop(conn,text):spoken.append(text)
    dispatcher.submit('讲简单一点',review)
    await started.wait()
    dispatcher.submit('停止播报',stop)
    await asyncio.wait_for(dispatcher.task,.3)
    assert cancelled.is_set() and spoken==['停止播报']
