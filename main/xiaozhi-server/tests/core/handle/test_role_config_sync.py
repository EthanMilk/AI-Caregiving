import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from core.utils import role_config_sync as sync
from core.utils.util import check_vad_update


def connection():
    return SimpleNamespace(
        device_id="02:00:00:00:00:02", tts=SimpleNamespace(begin_speech_turn=lambda _: None),
        _device_role_config={"versionNo": 12},
        config={"selected_module": {"TTS": "TTS_EdgeTTS"},
                "manager-api": {"url": "http://manager.invalid/xiaozhi", "secret": "test"}},
        diagnostics=SimpleNamespace(voice_config_recorded=True, turn=None),
        stop_event=threading.Event(), websocket=SimpleNamespace(close=AsyncMock()), logger=Mock(),
    )


def test_only_a_new_non_voice_revision_or_unsupported_provider_rotates():
    conn = connection()
    assert not sync.needs_new_session(conn, {"versionNo": 12})
    assert not sync.needs_new_session(conn, {"versionNo": 13, "voiceOnly": True, "modelId": "TTS_EdgeTTS"})
    assert sync.needs_new_session(conn, {"versionNo": 13, "voiceOnly": False, "modelId": "TTS_EdgeTTS"})
    assert sync.needs_new_session(conn, {"versionNo": 13, "voiceOnly": True, "modelId": "different"})
    conn.tts = SimpleNamespace()
    assert sync.needs_new_session(conn, {"versionNo": 13, "voiceOnly": True, "modelId": "TTS_EdgeTTS"})


@pytest.mark.asyncio
async def test_close_waits_for_the_active_turn_and_two_stable_idle_checks(monkeypatch):
    conn = connection()
    reads = []
    get_client = httpx.AsyncClient

    def selection(request):
        assert request.url.params["loadedVersion"] == "12"
        return httpx.Response(200, json={
            "code": 0, "data": {"versionNo": 13, "voiceOnly": False, "modelId": "TTS_EdgeTTS"},
        })

    monkeypatch.setattr(sync.httpx, "AsyncClient",
                        lambda **kwargs: get_client(transport=httpx.MockTransport(selection), **kwargs))

    def idle(_):
        reads.append(len(reads))
        conn.websocket.close.assert_not_awaited()
        if len(reads) < 3:
            return None
        return 1, 2 if len(reads) < 4 else 3

    monkeypatch.setattr(sync, "_idle_utterance", idle)
    await asyncio.wait_for(sync.watch_role_config(conn, check_interval=0.01), timeout=1)
    assert len(reads) >= 5
    conn.websocket.close.assert_awaited_once_with(code=1000, reason="role configuration updated")


def test_vad_model_id_is_respected_even_when_the_type_is_unchanged():
    before = {"selected_module": {"VAD": "old"}, "VAD": {"old": {"type": "silero"}}}
    after = {"selected_module": {"VAD": "new"}, "VAD": {"new": {"type": "silero"}}}
    assert check_vad_update(before, after)
    assert not check_vad_update(before, before)


@pytest.mark.asyncio
async def test_new_role_with_a_failed_provider_cannot_publish_a_loaded_version(monkeypatch):
    from core import connection as connections

    old_voice = object()
    conn = SimpleNamespace(
        read_config_from_api=True, config={"selected_module": {}}, common_config={},
        headers={"device-id": "02:00:00:00:00:02"}, loop=asyncio.get_running_loop(),
        logger=Mock(), tts=old_voice, _device_role_config=None,
    )
    monkeypatch.setattr(connections, "get_private_config_from_api", AsyncMock(return_value={
        "selected_module": {"TTS": "TTS_EdgeTTS"},
        "TTS": {"TTS_EdgeTTS": {"type": "edge"}},
        "device_role_config": {"versionNo": 13},
    }))
    monkeypatch.setattr(connections, "initialize_modules", Mock(return_value={}))
    with pytest.raises(RuntimeError, match="Saved role modules"):
        await connections.ConnectionHandler._initialize_private_config_async(conn)
    assert conn.tts is old_voice
    assert conn._device_role_config is None


@pytest.mark.asyncio
async def test_failed_audio_open_does_not_mark_a_saved_role_ready(monkeypatch):
    from core import connection as connections

    loop = asyncio.get_running_loop()
    diag = Mock()
    conn = SimpleNamespace(
        stop_event=threading.Event(), need_bind=False, loop=loop, _device_role_config={"versionNo": 13},
        config={"selected_module": {}}, logger=Mock(), diagnostics=diag, vad=object(),
        tts=SimpleNamespace(open_audio_channels=AsyncMock()),
        asr=SimpleNamespace(open_audio_channels=AsyncMock(side_effect=RuntimeError("ASR open failed"))),
    )
    for name in ("_initialize_voiceprint", "_initialize_memory", "_initialize_intent", "_init_report_threads",
                 "_init_prompt_enhancement", "_inject_tool_call_fewshot"):
        setattr(conn, name, Mock())
    monkeypatch.setattr(connections, "create_connection_logger", lambda _: Mock())
    with pytest.raises(RuntimeError, match="ASR open failed"):
        await loop.run_in_executor(None, connections.ConnectionHandler._initialize_components, conn)
    diag.ready.assert_not_called()
