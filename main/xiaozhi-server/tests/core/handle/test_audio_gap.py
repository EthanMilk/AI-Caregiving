import json
import threading
from types import SimpleNamespace
from queue import Queue
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.handle.textHandler.audioGapMessageHandler import AudioGapTextMessageHandler
from core.handle.helloHandle import handleHelloMessage
from core.utils.audio_input import consume_resync


def connection():
    return SimpleNamespace(features={'audio_continuity': True}, session_id='current',
        websocket=SimpleNamespace(send=AsyncMock()), reset_audio_states=MagicMock(),
        asr_audio_queue=Queue(), recognition_dispatcher=SimpleNamespace(discard=MagicMock()),
        recognized_turn_dispatcher=SimpleNamespace(discard=MagicMock()),
        stop_event=threading.Event())


@pytest.mark.asyncio
@pytest.mark.parametrize('features,supported', [(None, False), (['invalid'], False),
    ({'audio_continuity': True}, True), ({'audio_continuity': 'true'}, False)])
async def test_continuity_is_negotiated_per_connection_without_mutating_shared_welcome(features, supported):
    shared = {'type': 'hello', 'audio_params': {}, 'features': {'existing': True}}
    conn = SimpleNamespace(welcome_msg=shared, logger=MagicMock(), websocket=SimpleNamespace(send=AsyncMock()))
    await handleHelloMessage(conn, {'features': features})
    reply = json.loads(conn.websocket.send.call_args.args[0])
    assert reply['features']['audio_continuity'] is supported
    assert reply['features']['existing'] is True
    assert shared['features'] == {'existing': True}


@pytest.mark.asyncio
async def test_gap_discards_old_decoding_routing_and_requires_quiet_before_acknowledged_audio():
    conn = connection()
    conn.asr_audio_queue.put(b'truncated command')
    message = {'session_id': 'current', 'gap_id': 1}
    await AudioGapTextMessageHandler().handle(conn, message)
    assert conn.asr_audio_queue.empty() and conn.audio_input_resyncing
    conn.recognition_dispatcher.discard.assert_called_once()
    conn.recognized_turn_dispatcher.discard.assert_called_once()
    assert json.loads(conn.websocket.send.call_args.args[0]) == {
        'type': 'audio_gap', 'state': 'accepted', 'gap_id': 1, 'session_id': 'current'}
    assert consume_resync(conn, b'\0' * 32000, True) and conn.audio_input_resyncing
    assert consume_resync(conn, b'\0' * 16000, False) and conn.audio_input_resyncing
    assert consume_resync(conn, b'\0' * 16000, False) and not conn.audio_input_resyncing
    assert conn.audio_input_retry_notice


@pytest.mark.asyncio
async def test_duplicate_gap_ack_is_idempotent_and_does_not_restart_quiet_recovery():
    conn = connection()
    handler = AudioGapTextMessageHandler()
    message = {'session_id': 'current', 'gap_id': 1}
    await handler.handle(conn, message)
    conn.audio_input_quiet_samples = 8000
    await handler.handle(conn, message)
    assert conn.audio_input_quiet_samples == 8000 and conn.audio_input_stats['captureGaps'] == 1
    assert conn.websocket.send.await_count == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['old_session', 'no_capability', 'bool_id', 'fractional', 'oversize', 'stale'])
async def test_invalid_or_old_gap_cannot_reset_new_conversation(change):
    conn = connection()
    message = {'session_id': 'current', 'gap_id': 2}
    if change == 'old_session': message['session_id'] = 'previous'
    elif change == 'no_capability': conn.features = {}
    elif change == 'bool_id': message['gap_id'] = True
    elif change == 'fractional': message['gap_id'] = 1.5
    elif change == 'oversize': message['gap_id'] = 2**32
    else: conn.audio_capture_gap_id = 3
    await AudioGapTextMessageHandler().handle(conn, message)
    conn.reset_audio_states.assert_not_called()
    conn.websocket.send.assert_not_awaited()
