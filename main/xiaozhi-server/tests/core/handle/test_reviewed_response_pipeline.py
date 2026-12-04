import asyncio
import queue
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from core.handle.monitorHandle import chat_with_monitor
from core.utils.device_diagnostics import ConnectionDiagnostics
from core.providers.tts.dto.dto import ContentType
from core.utils import child_safety
from core.utils.reviewed_output import reviewable_prefix, strip_opening_filler


def connection():
    return SimpleNamespace(config={'manager-api': {'url':'http://manager.invalid','secret':'fixture'}},
        device_id='02:00:00:00:00:81', session_id='stream-session', monitor_generation=1,
        pet_input_generation=1, client_abort=False, stop_event=asyncio.Event(), loop=None,
        pet_settings={'bound':True,'childId':'child','version':'1:1'}, logger=MagicMock(),
        tts=SimpleNamespace(tts_text_queue=queue.Queue(),store_tts_text=MagicMock()), llm=MagicMock())


def policy(**extra):
    return {'prompt':'child','inputText':'水蒸气遇冷会怎样','record':False,'childId':'child','version':1,**extra}


def spoken(conn):
    return ''.join(x.content_detail for x in list(conn.tts.tts_text_queue.queue)
                   if x.content_type==ContentType.TEXT and x.content_detail)


def test_complete_approved_first_answer_is_queued_before_generator_finishes(monkeypatch):
    c=connection();seen=[]
    first='水蒸气遇冷会凝结成小水滴。';second='这些小水滴聚在一起，可以形成云。'
    def generate(*args,**kwargs):
        yield first
        assert spoken(c)==first
        yield second
    c.llm.response.side_effect=generate
    monkeypatch.setattr(child_safety,'review_sync',lambda conn,text,direction='OUTPUT':seen.append((direction,text)) or {'allowed':True})
    chat_with_monitor(c,policy(),1)
    assert spoken(c)==first+second
    assert ('OUTPUT',first) in seen and ('OUTPUT',first+second) in seen


@pytest.mark.parametrize('interrupt', [False, True])
def test_model_reads_ahead_during_review_without_releasing_unapproved_audio(monkeypatch, interrupt):
    from core.providers.llm.openai.openai import LLMProvider

    c = connection()
    c.welcome_msg = {'features': {'urgent_barge_in': True}}
    c.llm = LLMProvider({'model_name': 'fixture', 'api_key': 'fixture-token',
                         'base_url': 'https://model.invalid/v1'})
    first = '水蒸气遇冷会凝结成小水滴。'
    second = '冷杯外侧的水珠就是生活中的例子。'
    review_started = threading.Event()
    second_read = threading.Event()
    finished = threading.Event()
    inspected = []

    def generate(*args, **kwargs):
        try:
            yield first
            if review_started.wait(2):
                second_read.set()
                yield second
        finally:
            finished.set()

    def review(conn, text, direction='OUTPUT'):
        if direction == 'OUTPUT':
            inspected.append(text)
            if text == first:
                review_started.set()
                assert second_read.wait(2)
                assert spoken(c) == ''
                if interrupt:
                    c.monitor_generation += 1
        return {'allowed': True}

    monkeypatch.setattr(c.llm, 'response', generate)
    monkeypatch.setattr(child_safety, 'review_sync', review)
    try:
        chat_with_monitor(c, policy(ephemeralChat=True), 1)
        assert finished.wait(2)
        assert inspected == ([first] if interrupt else [first, first + second])
        assert spoken(c) == ('' if interrupt else first + second)
    finally:
        c.llm.client.close()


def test_rejected_later_unit_never_reaches_speech_and_invalidates_replay(monkeypatch):
    c=connection();first='水蒸气遇冷会凝结成小水滴。'
    c.llm.response.side_effect=lambda *args,**kwargs:iter([first,'UNSAFE_TAIL。'])
    def review(conn,text,direction='OUTPUT'):
        return {'allowed':False,'decision':'BLOCK','category':'DANGER','reply':'我们换个安全的话题。'} if 'UNSAFE_TAIL' in text else {'allowed':True}
    monkeypatch.setattr(child_safety,'review_sync',review)
    chat_with_monitor(c,policy(),1)
    assert first in spoken(c) and 'UNSAFE_TAIL' not in spoken(c)
    assert c.pet_knowledge_reference is None and c.monitor_replay is None


def test_generation_change_during_review_prevents_late_first_speech(monkeypatch):
    c=connection();c.llm.response.side_effect=lambda *args,**kwargs:iter(['水蒸气遇冷会凝结。'])
    def review(conn,text,direction='OUTPUT'):
        if direction=='OUTPUT':conn.monitor_generation+=1
        return {'allowed':True}
    monkeypatch.setattr(child_safety,'review_sync',review)
    chat_with_monitor(c,policy(),1)
    assert spoken(c)==''


@pytest.mark.parametrize('state',['REQUIRED','RESUMED'])
def test_silent_rest_does_not_send_empty_audio_lifecycle(state):
    c=connection()
    clock = [10.]
    c.diagnostics = ConnectionDiagnostics(c.device_id, c.session_id, clock=lambda: clock[0])
    c.diagnostics.ready()
    c.diagnostics.begin('AUDIO')
    chat_with_monitor(c,policy(rest={'state':state},silent=True,forcedReply=''),1)
    assert c.tts.tts_text_queue.empty()
    c.llm.response.assert_not_called()
    clock[0] += 131
    assert not c.diagnostics.expire_turn(120)
    event, = c.diagnostics.snapshot()['events']
    assert (event['replyKind'], event['outcome']) == ('CONTROL', 'NO_AUDIO')


def test_boundaries_keep_quotes_together_and_remove_filler_without_counting_it():
    assert reviewable_prefix('如果你想，\n')==0
    assert reviewable_prefix('第一步是\n')==0
    assert reviewable_prefix('他说：“先观察。')==0
    quoted='他说：“先观察。”'
    assert reviewable_prefix(quoted)==len(quoted)
    assert reviewable_prefix('水蒸气遇冷，')==0
    assert strip_opening_filler('我在听。二。')=='二。'
    assert reviewable_prefix('二。')==2
    assert reviewable_prefix('这是第二个短句。',first=False)==0

