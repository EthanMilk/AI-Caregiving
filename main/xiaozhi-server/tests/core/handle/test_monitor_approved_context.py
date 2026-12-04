"""Authoritative reviewed history replaces stale local copies, without services."""
import asyncio
import queue
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from core.handle.monitorHandle import chat_with_monitor
from core.providers.tts.dto.dto import ContentType
from core.utils import child_safety as safety


@pytest.fixture
def approved_context(monkeypatch):
    c=SimpleNamespace(config={'manager-api': {'url': 'http://manager.invalid', 'secret': 'fixture'}},
        device_id='02:00:00:00:00:81', session_id='context-session', monitor_generation=1,
        pet_input_generation=1, client_abort=False, stop_event=asyncio.Event(), loop=None,
        pet_settings={'bound': True, 'childId': 'child', 'version': '21:3'},
        tts=SimpleNamespace(tts_text_queue=queue.Queue(), store_tts_text=MagicMock()),
        llm=MagicMock(), logger=MagicMock())
    key=('child',3,c.session_id,'21:3')
    c.monitor_context_key=key;c.monitor_review_filtered_key=key
    c.monitor_history=[{'role':'user','content':'REMOVED_PRIVATE_FACT'},
                       {'role':'assistant','content':'REMOVED_PRIVATE_RESPONSE'}]
    c.child_safety_key=safety.snapshot(c)[:3]
    c.child_safety_context=list(c.monitor_history)
    c.pet_knowledge_reference=(c.child_safety_key,'REMOVED_PRIVATE_RESPONSE')
    c.llm.response.side_effect=lambda *args,**kwargs:iter(['冰吸收热量后会融化成水。'])
    monkeypatch.setattr('core.handle.monitorHandle._save_reply',MagicMock())
    return c


def test_empty_authoritative_history_removes_excluded_fact_before_input_review(approved_context,monkeypatch):
    c=approved_context
    def review(conn,text,direction='OUTPUT'):
        assert 'REMOVED_PRIVATE' not in str(safety.context(conn))
        assert safety.knowledge_reference(conn)==''
        return {'allowed':True}
    monkeypatch.setattr(safety,'review_sync',review)
    chat_with_monitor(c,{'prompt':'child','inputText':'冰为什么会融化','record':True,
        'childId':'child','version':3,'eventId':'a'*32,'history':[],
        'historyReviewApprovedOnly':True},1)
    assert 'REMOVED_PRIVATE' not in str(c.llm.response.call_args.args[1])
    assert 'REMOVED_PRIVATE' not in str(c.monitor_history)


def test_authoritative_pairs_are_the_only_restored_semantic_and_model_context(approved_context,monkeypatch):
    c=approved_context
    history=[{'role':'user','content':'APPROVED_QUESTION'},
             {'role':'assistant','content':'APPROVED_ANSWER'}]
    seen=[]
    def review(conn,text,direction='OUTPUT'):
        if direction=='INPUT':seen.extend(safety.context(conn))
        return {'allowed':True}
    monkeypatch.setattr(safety,'review_sync',review)
    chat_with_monitor(c,{'prompt':'child','inputText':'冰为什么会融化','record':True,
        'childId':'child','version':3,'eventId':'b'*32,'history':history,
        'historyReviewApprovedOnly':True},1)
    assert seen==history
    messages=c.llm.response.call_args.args[1]
    assert history[0] in messages and history[1] in messages
    assert 'REMOVED_PRIVATE' not in str(messages)


@pytest.mark.parametrize('flag',['true',1])
def test_non_boolean_history_claim_cannot_override_local_rejection_filter(approved_context,monkeypatch,flag):
    c=approved_context
    c.monitor_history=[{'role':'user','content':'APPROVED_LOCAL'},
                       {'role':'assistant','content':'APPROVED_LOCAL_REPLY'}]
    monkeypatch.setattr(safety,'review_sync',lambda *args,**kwargs:{'allowed':True})
    chat_with_monitor(c,{'prompt':'child','inputText':'冰为什么会融化','record':True,
        'childId':'child','version':3,'eventId':'c'*32,
        'history':[{'role':'user','content':'UNTRUSTED_SERVER_HISTORY'}],
        'historyReviewApprovedOnly':flag},1)
    messages=c.llm.response.call_args.args[1]
    assert 'UNTRUSTED_SERVER_HISTORY' not in str(messages)
    assert 'APPROVED_LOCAL' in str(messages)


@pytest.mark.parametrize('history',[[],[{'role':'user','content':'NEW_APPROVED_QUESTION'},
                                      {'role':'assistant','content':'NEW_APPROVED_RESPONSE'}]])
def test_removed_or_superseded_reply_cannot_be_replayed(approved_context,monkeypatch,history):
    c=approved_context
    c.monitor_replay=(c.monitor_context_key,('REMOVED_PRIVATE_RESPONSE',))
    monkeypatch.setattr(safety,'review_sync',lambda *args,**kwargs:{'allowed':True})
    chat_with_monitor(c,{'prompt':'child','inputText':'再说一遍','record':True,
        'childId':'child','version':3,'eventId':'d'*32,'history':history,
        'historyReviewApprovedOnly':True},1)
    spoken=[item.content_detail for item in c.tts.tts_text_queue.queue if item.content_type==ContentType.TEXT]
    assert 'REMOVED_PRIVATE_RESPONSE' not in str(spoken)
    assert c.monitor_replay is None
