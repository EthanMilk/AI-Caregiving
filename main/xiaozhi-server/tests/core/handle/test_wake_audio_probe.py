import asyncio
import json
import queue
import wave
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.utils.audio_input import enqueue_audio
from core.utils.wake_audio_probe import WakeAudioProbe
from core.handle.textHandler.listenMessageHandler import ListenTextMessageHandler

MAC = "30:ed:a0:2b:76:d0"
ID = "a" * 32


class Clock:
    now = 1000.

    def __call__(self):
        return self.now


def arm(path, clock, **updates):
    body = {"capture_id": ID, "device_id": MAC, "phrase": "元仔在吗",
            "armed_at": clock.now, "expires_at": clock.now + 60}
    body.update(updates)
    (path / "arm.json").write_text(json.dumps(body), encoding="utf-8")
    return body


def connection(**updates):
    values = dict(device_id=MAC, read_config_from_api=True, need_bind=False,
                  audio_capture_ready=False, audio_input_generation=0,
                  asr_audio_queue=queue.Queue(), asr_audio=[], logger=MagicMock(),
                  config={"wakeup_words": ["元仔在吗"]})
    values.update(updates)
    result = SimpleNamespace(**values)
    result.reset_audio_states = MagicMock(side_effect=result.asr_audio.clear)
    return result


def test_disabled_probe_performs_no_file_io_or_recording(tmp_path, monkeypatch):
    probe = WakeAudioProbe()
    conn = connection()
    monkeypatch.setattr(probe, "_control", lambda: pytest.fail("disabled probe touched control file"))
    probe.observe(conn, b"\x01\x00" * 960)
    assert not hasattr(conn, "_wake_audio_probe_buffer")
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
async def test_existing_wake_cache_is_saved_without_entering_asr_or_reports(tmp_path, monkeypatch):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock)
    monkeypatch.setattr("core.utils.audio_input.wake_audio_probe", probe)
    monkeypatch.setattr("core.handle.textHandler.listenMessageHandler.wake_audio_probe", probe)
    conn = connection()
    frames = [bytes([i, 0]) * 960 for i in range(33)]
    for frame in frames:
        enqueue_audio(conn, frame)
    assert conn.asr_audio_queue.empty()  # Existing pre-wake ASR exclusion remains.
    with patch("core.handle.textHandler.listenMessageHandler.prepare_monitor_turn", new_callable=AsyncMock, return_value={"protected": True}), \
         patch("core.handle.textHandler.listenMessageHandler.startToChat", new_callable=AsyncMock):
        await ListenTextMessageHandler().handle(conn, {"state": "detect", "mode": "realtime", "text": "元仔在吗"})
    await conn.wake_audio_probe_task
    assert conn.asr_audio_queue.empty() and conn.asr_audio == []
    with wave.open(str(tmp_path / (ID + ".wav")), "rb") as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)
        assert audio.readframes(audio.getnframes()) == b"".join(frames)
    metadata = json.loads((tmp_path / (ID + ".json")).read_text(encoding="utf-8"))
    assert metadata["pcm_bytes"] == 63360 and metadata["duration_ms"] == 1980
    assert metadata["kind"] == "EXISTING_DEVICE_WAKE_CACHE"
    assert metadata["diagnostic_network_requests"] == 0
    # A new ordinary sentence still follows the original ASR queue contract.
    enqueue_audio(conn, b"\x18\x00" * 960)
    assert conn.asr_audio_queue.get_nowait().pcm == b"\x18\x00" * 960
    assert not hasattr(conn, "_wake_audio_probe_buffer")


@pytest.mark.asyncio
async def test_ring_is_bounded_and_preserves_newest_pcm_without_mutating_input(tmp_path):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock); conn = connection()
    frames = [bytes([i % 256, 0]) * 960 for i in range(200)]
    original = list(frames)
    for frame in frames:
        probe.observe(conn, frame)
        assert conn._wake_audio_probe_buffer["size"] <= 96000
    await probe.boundary(conn, "detect", "元仔在吗")
    await conn.wake_audio_probe_task
    with wave.open(str(tmp_path / (ID + ".wav")), "rb") as audio:
        assert audio.readframes(audio.getnframes()) == b"".join(frames)[-96000:]
    assert frames == original


@pytest.mark.parametrize("updates", [{"device_id": "00:00:00:00:00:00"},
                                    {"read_config_from_api": False}, {"need_bind": True}])
@pytest.mark.asyncio
async def test_other_devices_and_unbound_or_standalone_connections_do_not_record(tmp_path, updates):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock); conn = connection(**updates)
    probe.observe(conn, b"\x01\x00" * 960)
    await probe.boundary(conn, "detect", "元仔在吗")
    assert not list(tmp_path.glob("*.wav")) and not (tmp_path / (ID + ".json")).exists()


@pytest.mark.asyncio
async def test_normal_listening_cannot_later_be_relabelled_as_a_wake_cache(tmp_path):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock); conn = connection()
    await probe.boundary(conn, "start")
    probe.observe(conn, b"\x01\x00" * 960)
    await probe.boundary(conn, "detect", "元仔在吗")
    assert not list(tmp_path.glob("*.wav"))
    await conn.wake_audio_probe_task
    metadata = json.loads((tmp_path / (ID + ".json")).read_text(encoding="utf-8"))
    assert metadata["outcome"] == "NO_WAKE_PCM" and metadata["pcm_bytes"] == 0


@pytest.mark.asyncio
async def test_wrong_phrase_does_not_save_or_consume_the_arm(tmp_path):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock); conn = connection()
    probe.observe(conn, b"\x01\x00" * 960)
    await probe.boundary(conn, "detect", "打开摄像头")
    assert not list(tmp_path.glob("*.wav")) and not probe._consumed


@pytest.mark.asyncio
async def test_one_arm_is_consumed_once_across_connections_and_process_restarts(tmp_path):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock)
    for conn in [connection(), connection()]:
        probe.observe(conn, b"\x01\x00" * 960)
        await probe.boundary(conn, "detect", "元仔在吗")
        if hasattr(conn, 'wake_audio_probe_task'):
            await conn.wake_audio_probe_task
    before = (tmp_path / (ID + ".wav")).read_bytes()
    new_process = WakeAudioProbe(tmp_path, clock); conn = connection()
    new_process.observe(conn, b"\x02\x00" * 960)
    await new_process.boundary(conn, "detect", "元仔在吗")
    assert (tmp_path / (ID + ".wav")).read_bytes() == before
    assert len(list(tmp_path.glob("*.wav"))) == 1


@pytest.mark.parametrize("updates", [{"capture_id": "../escape"}, {"expires_at": 999},
    {"expires_at": 1600}, {"armed_at": 1010}, {"device_id": "invalid"},
    {"expires_at": float("nan")}, {"armed_at": 10 ** 1500}, {"phrase": ""}])
@pytest.mark.asyncio
async def test_invalid_paths_and_unbounded_or_expired_controls_fail_closed(tmp_path, updates):
    clock = Clock(); arm(tmp_path, clock, **updates)
    probe = WakeAudioProbe(tmp_path, clock); conn = connection()
    probe.observe(conn, b"\x01\x00" * 960)
    await probe.boundary(conn, "detect", "元仔在吗")
    assert not list(tmp_path.glob("*.wav")) and not hasattr(conn, "_wake_audio_probe_buffer")


@pytest.mark.asyncio
async def test_expiry_clears_unsaved_frames(tmp_path):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock); conn = connection()
    probe.observe(conn, b"\x01\x00" * 960)
    clock.now += 61
    probe.observe(conn, b"\x01\x00" * 960)
    await probe.boundary(conn, "detect", "元仔在吗")
    assert not hasattr(conn, "_wake_audio_probe_buffer") and not list(tmp_path.glob("*.wav"))


@pytest.mark.asyncio
async def test_diagnostic_disk_failure_does_not_fail_the_wake_boundary(tmp_path, monkeypatch):
    clock = Clock(); arm(tmp_path, clock)
    probe = WakeAudioProbe(tmp_path, clock); conn = connection()
    probe.observe(conn, b"\x01\x00" * 960)
    def fail(*args):
        raise PermissionError("test directory unavailable")
    monkeypatch.setattr(probe, "_write", fail)
    await probe.boundary(conn, "detect", "元仔在吗")
    assert not hasattr(conn, "_wake_audio_probe_buffer") and ID in probe._consumed
    await conn.wake_audio_probe_task


@pytest.mark.asyncio
async def test_slow_diagnostic_writes_do_not_delay_the_following_capture_ack(tmp_path, monkeypatch):
    import threading
    from core.handle.textHandler.audioGapMessageHandler import AudioGapTextMessageHandler
    clock=Clock();arm(tmp_path,clock)
    probe=WakeAudioProbe(tmp_path,clock)
    release=threading.Event()
    original=probe._write
    def slow_write(*args):
        assert release.wait(3)
        original(*args)
    async def slow_trace(*args):
        await asyncio.to_thread(release.wait,3)
    monkeypatch.setattr(probe,'_write',slow_write)
    monkeypatch.setattr('core.handle.textHandler.listenMessageHandler.wake_audio_probe',probe)
    monkeypatch.setattr('core.handle.textHandler.listenMessageHandler.learning_trace.record',slow_trace)
    conn=connection(config={'enable_greeting':False,'wakeup_words':['元仔在吗']},
        features={'audio_continuity':True},session_id='session',websocket=SimpleNamespace(send=AsyncMock()))
    probe.observe(conn,b'\x01\0'*960)
    try:
        with patch('core.handle.textHandler.listenMessageHandler.prepare_monitor_turn',new_callable=AsyncMock):
            await asyncio.wait_for(ListenTextMessageHandler().handle(conn,
                {'state':'detect','mode':'realtime','text':'元仔在吗'}),.25)
            await AudioGapTextMessageHandler().handle(conn,
                {'session_id':'session','gap_id':1})
            conn.websocket.send.assert_awaited_once()
            assert not release.is_set() and not conn.wake_audio_probe_task.done()
    finally:
        release.set()
        for name in ('wake_audio_probe_task','wake_trace_task','monitor_wake_task'):
            if hasattr(conn,name):await getattr(conn,name)
    assert (tmp_path/(ID+'.wav')).is_file()
