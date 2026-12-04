import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.utils import child_safety
from core.utils.incremental_asr import prepare_audio_while_speaking, prepared_endpoint
from core.utils.speech_input import capture_playback


@pytest.mark.asyncio
@pytest.mark.parametrize("registered_s31", [True, False])
async def test_quantified_question_can_start_audit_without_committing_an_endpoint(
    monkeypatch, registered_s31,
):
    question = "一年有几个月。"
    result = {"content": question, "event": "Speech"}

    async def review(conn, text, direction, *, owner, **kwargs):
        assert direction == "INPUT" and text == question
        return {"allowed": False, "decision": "BLOCK", "_reviewSnapshot": owner.issued}

    audit = AsyncMock(side_effect=review)
    monkeypatch.setattr(child_safety, "review", audit)
    conn = SimpleNamespace(
        asr=SimpleNamespace(recognize_prepared_audio=AsyncMock(return_value=result)),
        device_id="02:00:00:00:00:31" if registered_s31 else "unregistered",
        voice_frame_ms=20,
        welcome_msg={"features": {"urgent_barge_in": True}},
        client_have_voice=True,
        client_is_speaking=False,
        client_listen_mode="realtime",
        interruption_mode="asr",
        last_is_voice=False,
        client_voice_stop=False,
        asr_utterance_generation=1,
        audio_input_generation=2,
        session_id="unit",
        vad_silence_samples=1536,
        asr_audio=[b"\x20\0" * 6000, bytes(3072)],
        pet_settings={"bound": True, "allowed": True, "childId": "unit", "version": 1},
    )
    conn.asr_playback_snapshot = capture_playback(conn)
    prepare_audio_while_speaking(conn, bytes(640), False)
    span = conn.asr_preparation.span
    await span.task
    await asyncio.sleep(0)
    assert not conn.client_voice_stop
    assert not span.short_arithmetic

    if not registered_s31:
        assert span.input_review is None
        audit.assert_not_called()
        return

    approved = span.input_review
    assert approved is not None
    result = await approved.consume(question)
    assert result["allowed"] is False
    assert await approved.consume("一年有几个星期。") is None
    conn.pet_settings["version"] = 2
    assert await approved.consume(question) is None
    audit.assert_awaited_once()
    assert prepared_endpoint(conn, b"".join(conn.asr_audio)) is span
