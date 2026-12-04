"""Apply saved role configurations at voice-session boundaries."""

import asyncio
import time

import httpx


def loaded_version(conn):
    receipt = getattr(conn, "_device_role_config", None)
    return receipt.get("versionNo") if isinstance(receipt, dict) else None


def voice_selection_request(conn):
    config = conn.config["manager-api"]
    params = {"macAddress": conn.device_id}
    version = loaded_version(conn)
    if type(version) is int:
        params["loadedVersion"] = version
    return (config["url"].rstrip("/") + "/config/agent-voice",
            {"params": params, "headers": {"Authorization": "Bearer " + config["secret"]}})


def voice_selection(response):
    response.raise_for_status()
    result = response.json()
    selection = result.get("data") if isinstance(result, dict) else None
    if not isinstance(selection, dict) or result.get("code") != 0:
        raise ValueError("Manager did not return the current voice selection")
    return selection


def newer_version(conn, selection):
    loaded = loaded_version(conn)
    saved = selection.get("versionNo")
    if type(loaded) is int and type(saved) is int and saved > loaded:
        return saved
    return None


def needs_new_session(conn, selection):
    if newer_version(conn, selection) is None:
        return False
    return (selection.get("voiceOnly") is not True
            or not callable(getattr(conn.tts, "begin_speech_turn", None))
            or selection.get("modelId") != conn.config["selected_module"]["TTS"])


def _idle_utterance(conn):
    from core.utils.audio_input import audio_input_snapshot

    state = audio_input_snapshot(conn)
    activity = (
        "activeSpeech", "speaking", "wakeGuard", "recognitionActive", "recognitionPending",
        "routingActive", "routingPending", "monitorWorkers", "monitorPending", "resyncing", "queuedFrames",
    )
    if (state["dialogueInputPhase"] not in ("listening", "idle")
            or any(state.get(key) for key in activity) or getattr(conn, "education_mode", None)):
        return None
    if (getattr(conn, "close_after_chat", False) or getattr(conn, "camera_preview_task", None)
            or getattr(getattr(conn, "diagnostics", None), "turn", None)):
        return None
    for name in ("tts_text_queue", "tts_audio_queue"):
        queue = getattr(conn.tts, name, None)
        if queue is not None and not queue.empty():
            return None
    output_empty = getattr(getattr(conn, "audio_rate_controller", None), "queue_empty_event", None)
    if output_empty is not None and not output_empty.is_set():
        return None
    return state["captureGeneration"], state["voiceFrames"]


async def watch_role_config(conn, check_interval=2.0):
    """Close an idle old connection so the next one loads the whole saved role."""
    idle = None
    async with httpx.AsyncClient(timeout=httpx.Timeout(1.0, connect=0.4), trust_env=False) as manager:
        while not conn.stop_event.is_set():
            await asyncio.sleep(check_interval)
            if (conn.stop_event.is_set()
                    or not getattr(getattr(conn, "diagnostics", None), "voice_config_recorded", False)):
                continue
            try:
                url, request = voice_selection_request(conn)
                selection = voice_selection(await manager.get(url, **request))
            except (httpx.HTTPError, KeyError, TypeError, ValueError):
                idle = None
                continue
            if conn.stop_event.is_set() or not needs_new_session(conn, selection):
                idle = None
                continue
            quiet = _idle_utterance(conn)
            if quiet is None:
                idle = None
                continue
            saved = newer_version(conn, selection)
            current = saved, quiet
            now = time.monotonic()
            if idle is None or idle[0] != current:
                idle = current, now
                continue
            if now - idle[1] >= check_interval:
                conn.diagnostic_close_reason = "NORMAL_CLOSE"
                conn.logger.bind(tag=__name__).info("Reloading saved role version {} after idle", saved)
                await conn.websocket.close(code=1000, reason="role configuration updated")
                return
