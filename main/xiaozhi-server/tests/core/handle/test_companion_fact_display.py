import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest
from core.handle import companionFactHandle as facts


@pytest.mark.asyncio
@pytest.mark.parametrize('policy',[{'record':False,'forcedReply':'请先开始'},
    {'record':True,'deviceAction':{'kind':'STOP'}},{'record':True,'silent':True}])
async def test_fact_cannot_replace_consent_stop_or_silent_policy(policy,monkeypatch):
    display=AsyncMock();monkeypatch.setattr(facts,'_rpc',display)
    c=SimpleNamespace(pet_input_generation=1,stop_event=asyncio.Event())
    assert await facts.present_companion_fact(c,'现在几点了？','现在是17点。',policy,1)==policy
    display.assert_not_awaited()


@pytest.mark.asyncio
async def test_lcd_failure_is_not_reported_as_success_and_lesson_position_is_preserved(monkeypatch):
    c=SimpleNamespace(pet_input_generation=1,stop_event=asyncio.Event(),education_mode={'kind':'lesson','runId':'run','stepIndex':1})
    before=c.education_mode.copy();display=AsyncMock(return_value=False)
    monkeypatch.setattr(facts,'_rpc',display);monkeypatch.setattr(facts.learning_trace,'record',AsyncMock())
    result=await facts.present_companion_fact(c,'现在几点了？','现在是17点。',{'record':True},1)
    assert result['forcedReply']=='现在是17点。这次屏幕没有确认显示。'
    assert c.education_mode==before
    assert json.loads(display.call_args.args[2]['card'])['title']=='时间'


@pytest.mark.asyncio
async def test_cancelled_or_superseded_fact_does_not_speak_late(monkeypatch):
    c=SimpleNamespace(pet_input_generation=1,stop_event=asyncio.Event())
    async def changed(*args):
        c.pet_input_generation=2
        return True
    monkeypatch.setattr(facts,'_rpc',changed);trace=AsyncMock();monkeypatch.setattr(facts.learning_trace,'record',trace)
    result=await facts.present_companion_fact(c,'现在几点了？','现在是17点。',{'record':True},1)
    assert result['superseded'] and result['silent'] and 'forcedReply' not in result
    trace.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(('query','title'),[('现在几点了？','时间'),('今天是几月几号？','日期'),('北京今天天气怎么样？','天气')])
async def test_fact_payload_contains_renderable_pages_and_preserves_full_reply(query,title,monkeypatch):
    c=SimpleNamespace(pet_input_generation=1,stop_event=asyncio.Event(),education_mode={})
    fact='实时结果。'*35
    async def render(_conn,name,args):
        assert name=='self.education.show_card'
        card=json.loads(args['card'])
        # These are the required text-card fields consumed by LearningView::Show.
        assert card['id'] and card['title']==title and isinstance(card['strokeData'],str)
        assert 1<=len(card['pages'])<=8 and all(0<len(page.encode('utf8'))<=400 for page in card['pages'])
        assert ''.join(card['pages'])==fact
        return True
    monkeypatch.setattr(facts,'_rpc',render)
    monkeypatch.setattr(facts.learning_trace,'record',AsyncMock())
    result=await facts.present_companion_fact(c,query,fact,{'record':True},1)
    assert result['forcedReply']==fact
