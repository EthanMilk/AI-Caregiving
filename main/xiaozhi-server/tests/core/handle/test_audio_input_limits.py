import queue
from types import SimpleNamespace
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

from core.utils.audio_input import AudioInputQueue, AudioInputFrame, enqueue_audio, consume_resync, begin_capture
from core.handle.receiveAudioHandle import handleAudioMessage


def connection():
    conn = SimpleNamespace(asr_audio_queue=AudioInputQueue(max_bytes=6400, max_frames=4),
        audio_input_generation=1, asr_audio=[b'old-command'],
        client_listen_mode='realtime', client_is_speaking=False)
    conn.reset_audio_states = MagicMock(side_effect=conn.asr_audio.clear)
    return conn


def test_byte_and_packet_limits_release_budget_when_consumer_reads():
    q = AudioInputQueue(max_bytes=8, max_frames=2)
    q.put_nowait(AudioInputFrame(b'abcd', 0))
    with pytest.raises(queue.Full):
        q.put_nowait(AudioInputFrame(b'123456', 0))
    assert q.pcm_bytes == 4
    q.put_nowait(AudioInputFrame(b'12', 0))
    with pytest.raises(queue.Full):
        q.put_nowait(AudioInputFrame(b'34', 0))
    assert q.get_nowait().pcm == b'abcd' and q.pcm_bytes == 2
    q.get_nowait()
    assert q.pcm_bytes == 0


def test_overflow_invalidates_entire_command_instead_of_executing_its_suffix():
    conn = connection()
    for _ in range(5):
        enqueue_audio(conn, b'\0' * 1600)
    assert conn.asr_audio_queue.empty() and conn.asr_audio_queue.pcm_bytes == 0
    assert conn.audio_input_generation == 2 and conn.audio_input_resyncing
    assert conn.audio_input_stats['overflows'] == 1 and not conn.asr_audio
    assert consume_resync(conn, b'\0' * 32000, True)
    assert conn.audio_input_resyncing  # VAD voice must never count as quiet.
    for _ in range(19):
        assert consume_resync(conn, b'\0' * 1600, False)
    assert conn.audio_input_resyncing
    assert consume_resync(conn, b'\0' * 1600, False)
    assert not conn.audio_input_resyncing and conn.audio_input_retry_notice
    assert not consume_resync(conn, b'new whole command', True)


@pytest.mark.asyncio
async def test_resync_suppresses_asr_and_hardware_paths_until_fresh_boundary():
    conn = connection()
    conn.audio_input_resyncing = True
    conn.vad = SimpleNamespace(is_vad=MagicMock(return_value=True))
    conn.asr = SimpleNamespace(receive_audio=AsyncMock())
    await handleAudioMessage(conn, AudioInputFrame(b'\0' * 1600, 1))
    conn.asr.receive_audio.assert_not_called()
    begin_capture(conn)
    assert not conn.audio_input_resyncing


def test_sustained_producer_cannot_grow_pcm_memory():
    conn = connection()
    for _ in range(10000):
        enqueue_audio(conn, b'\0' * 1600)
        assert conn.asr_audio_queue.pcm_bytes <= 6400
        assert conn.asr_audio_queue.qsize() <= 4
    assert conn.audio_input_stats['overflows'] == 2000
