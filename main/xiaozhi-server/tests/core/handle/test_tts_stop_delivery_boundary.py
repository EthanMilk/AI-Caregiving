"""Speaking state follows delivery of this exact reply's STOP."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.handle.sendAudioHandle import send_tts_message


def connection(monkeypatch):
    from core.handle import sendAudioHandle
    monkeypatch.setattr(sendAudioHandle, '_wait_for_audio_completion', AsyncMock())
    conn = SimpleNamespace(sentence_id='old', session_id='session', client_is_speaking=True,
        config={}, websocket=SimpleNamespace(send=AsyncMock()))
    conn.clearSpeakStatus = MagicMock(side_effect=lambda: setattr(conn, 'client_is_speaking', False))
    return conn


@pytest.mark.asyncio
async def test_speaking_state_stays_active_until_stop_is_actually_sent(monkeypatch):
    conn = connection(monkeypatch); entered = asyncio.Event(); release = asyncio.Event()
    async def send(_):
        entered.set(); await release.wait()
    conn.websocket.send.side_effect = send
    task = asyncio.create_task(send_tts_message(conn, 'stop', sentence_id='old'))
    await entered.wait()
    try:
        assert conn.client_is_speaking
        conn.clearSpeakStatus.assert_not_called()
        assert not hasattr(conn, 'playback_stopped_at')
    finally:
        release.set(); await task
    assert not conn.client_is_speaking
    conn.clearSpeakStatus.assert_called_once_with()
    assert conn.playback_stopped_at > 0


@pytest.mark.asyncio
async def test_failed_stop_delivery_does_not_claim_playback_has_stopped(monkeypatch):
    conn = connection(monkeypatch)
    conn.websocket.send.side_effect = OSError('synthetic transport failure')
    with pytest.raises(OSError):
        await send_tts_message(conn, 'stop', sentence_id='old')
    assert conn.client_is_speaking
    conn.clearSpeakStatus.assert_not_called()
    assert not hasattr(conn, 'playback_stopped_at')


@pytest.mark.asyncio
async def test_old_stop_completion_does_not_clear_a_new_reply(monkeypatch):
    conn = connection(monkeypatch)
    async def send(_):
        conn.sentence_id = 'new'
    conn.websocket.send.side_effect = send
    await send_tts_message(conn, 'stop', sentence_id='old')
    assert conn.client_is_speaking
    conn.clearSpeakStatus.assert_not_called()
    assert not hasattr(conn, 'playback_stopped_at')
