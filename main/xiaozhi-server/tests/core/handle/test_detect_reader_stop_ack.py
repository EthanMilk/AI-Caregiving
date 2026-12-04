"""A sequential WebSocket reader can receive ACK while detected text routes."""
import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from core.handle.textMessageProcessor import TextMessageProcessor
from core.handle.textHandler.listenMessageHandler import ListenTextMessageHandler
from core.handle.textHandler.ttsAckMessageHandler import TtsAckMessageHandler
from core.utils.playback_receipts import register_stop, before_new_playback, cancel_receipts


def connection():
    c = SimpleNamespace(config={'wakeup_words': ['元仔']}, logger=MagicMock(),
        client_listen_mode='realtime', client_have_voice=False,
        audio_input_generation=1, asr_utterance_generation=0, session_id='fixture-session',
        sentence_id='a'*32, read_config_from_api=True, recognized_turn_dispatcher=None,
        stop_event=threading.Event(), reset_audio_states=MagicMock(),
        features={'audio_stop_ack': True}, client_abort=False, close=AsyncMock())
    return c


def processor():
    handlers = {'listen': ListenTextMessageHandler(), 'tts_ack': TtsAckMessageHandler()}
    return TextMessageProcessor(SimpleNamespace(get_handler=handlers.get))


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['给我讲一个故事', '[device_call]这是一条设备文字请求'])
async def test_same_reader_can_process_stop_ack_before_detect_business_finishes(text):
    c, p = connection(), processor()
    entered, finished = asyncio.Event(), asyncio.Event()
    request = {}
    async def chat(conn, value, policy):
        assert conn is c and value == text and policy['protected']
        request.update(register_stop(c, c.sentence_id, True))
        entered.set()
        await before_new_playback(c)
        finished.set()
    with patch('core.handle.textHandler.listenMessageHandler.wake_audio_probe.boundary', new_callable=AsyncMock), \
         patch('core.handle.petHandle.prepare_pet_turn', new_callable=AsyncMock, return_value=None), \
         patch('core.handle.petHandle.standalone_policy', return_value=None), \
         patch('core.handle.textHandler.listenMessageHandler.prepare_education_turn', new_callable=AsyncMock, return_value=None), \
         patch('core.handle.textHandler.listenMessageHandler.prepare_monitor_turn', new_callable=AsyncMock, return_value={'protected': True}) as gate, \
         patch('core.handle.textHandler.listenMessageHandler.startToChat', side_effect=chat):
        # These are deliberately sequential calls from the SAME reader task.
        await p.process_message(c, json.dumps({'type':'listen','state':'detect','text':text}))
        await asyncio.wait_for(entered.wait(), .2)
        assert not finished.is_set()
        await p.process_message(c, json.dumps({'type':'tts_ack', **request,
            'session_id':c.session_id, 'state':'queues_cleared', 'playback_generation':2,
            'output_in_flight':False, 'audio_idle':True, 'acoustic_silence_confirmed':False,
            'queues_cleared':True,'decode_in_flight':False,'listening_restored':False}))
        await asyncio.wait_for(c.recognized_turn_dispatcher.task, .2)
    assert finished.is_set() and not c.client_abort
    c.close.assert_not_awaited()
    gate.assert_awaited_once_with(c, text)  # Device text still needs authorization.
    cancel_receipts(c)


@pytest.mark.asyncio
async def test_late_detect_policy_cannot_reply_after_capture_changes():
    c, p = connection(), processor()
    entered, release = asyncio.Event(), asyncio.Event()
    async def pet(*_): entered.set(); await release.wait(); return {'protected':True}
    with patch('core.handle.textHandler.listenMessageHandler.wake_audio_probe.boundary', new_callable=AsyncMock), \
         patch('core.handle.petHandle.prepare_pet_turn', side_effect=pet), \
         patch('core.handle.textHandler.listenMessageHandler.startToChat', new_callable=AsyncMock) as chat:
        await p.process_message(c, json.dumps({'type':'listen','state':'detect','text':'给我讲故事'}))
        await asyncio.wait_for(entered.wait(), .2)
        c.audio_input_generation += 1
        release.set()
        await asyncio.wait_for(c.recognized_turn_dispatcher.task, .2)
    chat.assert_not_awaited()
