import asyncio
import threading
from types import SimpleNamespace

from aiohttp import web
import numpy as np
import pytest

from core.providers.tts.siliconflow import TTSProvider
from core.providers.tts.dto.dto import SentenceType
from core.utils import child_safety


def test_diana_digit_recording_uses_only_its_approved_active_sentence():
    model = "FunAudioLLM/CosyVoice2-0.5B"
    tts = TTSProvider({"model": model, "voice": f"{model}:diana"}, True)
    c = tts.conn = SimpleNamespace(
        device_id="02:00:00:00:00:31", session_id="one", sentence_id="current",
        client_abort=False, stop_event=threading.Event(), sample_rate=24000, voice_frame_ms=20,
        interruption_mode="asr", client_listen_mode="realtime",
        features={"audio_stop_ack": True}, welcome_msg={"features": {"playback_started_ack": True}},
    )
    scope = child_safety.snapshot(c)
    args = ("current", scope, tts.voice, "七。", "七。", tts.handle_opus)
    assert not tts._play_cached_arithmetic(*args) and tts.tts_audio_queue.empty()
    c.approved_arithmetic_audio = ("current", "七。", scope)
    assert tts._play_cached_arithmetic(*args)
    packets = list(tts.tts_audio_queue.queue)
    assert packets[0] == (SentenceType.FIRST, None, "七。", "current")
    assert packets[1:] and all(p[0] == SentenceType.MIDDLE and p[1] and p[3] == "current"
                               for p in packets[1:])
    c.client_abort = True
    assert not tts._play_cached_arithmetic(*args) and tts.tts_audio_queue.qsize() == len(packets)


def test_review_outage_only_speaks_the_scoped_safe_notice(monkeypatch):
    from core.handle.monitorHandle import chat_with_monitor
    from core.providers.tts.dto.dto import ContentType
    from tests.core.handle.test_reviewed_response_pipeline import connection, policy
    c = connection()
    c.tts = TTSProvider({"model":"FunAudioLLM/CosyVoice2-0.5B"}, True)
    monkeypatch.setattr(child_safety, "review_sync", lambda *args, **kwargs: {
        "allowed": False, "decision":"UNAVAILABLE", "category":"TIMEOUT", "reply":child_safety.UNAVAILABLE})
    chat_with_monitor(c, policy(), 1)
    units = [msg for msg in c.tts.tts_text_queue.queue if msg.content_type == ContentType.REVIEWED_TEXT]
    assert [(u.content_detail,u.review_snapshot) for u in units] == [(child_safety.UNAVAILABLE,child_safety.snapshot(c))]
    c.llm.response.assert_not_called()


@pytest.mark.asyncio
async def test_live_voice_per_pet_approved_pcm_before_eof_and_abort(monkeypatch):
    model = "FunAudioLLM/CosyVoice2-0.5B"
    choices = {"pet-a": "claire", "pet-b": "alex"}
    requests = []
    finish = asyncio.Event()
    first_packet = asyncio.Event()
    samples = np.full(640, 500, dtype="<i2").tobytes()

    async def selection(request):
        voice = choices[request.query["macAddress"]]
        return web.json_response({"code": 0, "data": {"modelId": "cosy",
            "voice": f"{model}:{voice}" if voice else "", "voiceRevision": voice}})

    async def speech(request):
        data = await request.json()
        assert data["stream"] and data["sample_rate"] == 16000 and data["response_format"] == "pcm"
        requests.append((data["voice"].split(":")[-1], data["input"]))
        response = web.StreamResponse(headers={"Content-Type": "audio/pcm"})
        await response.prepare(request)
        # Split inside a sample and keep the first sentence open until after audible Opus arrives.
        await response.write(samples[:1])
        await response.write(samples[1:])
        if data["input"] == "苹果含有水分。":
            await finish.wait()
        return response

    app = web.Application()
    app.router.add_get("/config/agent-voice", selection)
    app.router.add_post("/speech", speech)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = "http://127.0.0.1:" + str(runner.addresses[0][1])
    loop = asyncio.get_running_loop()

    def create(pet):
        provider = TTSProvider(dict(model=model, access_token="stub", correct_words=["苹果|未经审核的替换"]), True)
        provider.conn = SimpleNamespace(loop=loop, device_id=pet, session_id=pet, client_abort=False,
            read_config_from_api=True, stop_event=threading.Event(), pet_settings={"bound": True},
            sentence_id="one", sample_rate=16000, voice_frame_ms=20,
            config={"manager-api":{"url":url,"secret":"local"}, "selected_module":{"TTS":"cosy"}})
        provider.api_url = url + "/speech"
        provider._session = provider._client()
        return provider

    a, b = create("pet-a"), create("pet-b")
    heard = []
    def receive(packet):
        heard.append(packet)
        loop.call_soon_threadsafe(first_packet.set)

    async def speak(provider, text, reviewed=True):
        scope = child_safety.snapshot(provider.conn) if reviewed else None
        await asyncio.to_thread(provider.to_tts_stream, text, receive, review_snapshot=scope)

    try:
        pending = asyncio.create_task(speak(a, "苹果含有水分。"))
        await asyncio.wait_for(first_packet.wait(), 3)
        assert not pending.done()
        choices["pet-a"] = "diana"
        # Choices are frozen within a turn, including later units serialized on its worker.
        assert a.voice.endswith(":claire")
        a.conn.sentence_id = "two"
        a.detach_response("one")
        await asyncio.wait_for(pending, 2)
        count = len(heard)
        finish.set()
        await speak(b, "月球绕地球运行。")
        await speak(a, "水能结成冰。")
        assert requests == [("claire", "苹果含有水分。"), ("alex", "月球绕地球运行。"), ("diana", "水能结成冰。")]
        assert a.voice_revision == "diana"
        assert len(heard) == count + 4
        monkeypatch.setattr(child_safety, "review_sync", lambda *args: {"allowed":False})
        await speak(a, "未经审核的新内容", reviewed=False)
        assert len(requests) == 3
        a.conn.sentence_id = "three"
        choices["pet-a"] = ""
        await speak(a, "缺少音色。")
        assert a._failed_turn == "three" and len(requests) == 3
    finally:
        finish.set()
        await a.close()
        await b.close()
        await runner.cleanup()


@pytest.mark.asyncio
@pytest.mark.parametrize("queued,volume,receipt,attempts", (
    (False, 60, True, 2), (True, 60, True, 1), (False, 0, True, 1), (False, 60, False, 1)))
async def test_recover_only_undelivered_control_speech(monkeypatch, queued, volume, receipt, attempts):
    from core.providers.tts.siliconflow import TemporarySpeechError
    p = TTSProvider({"model": "FunAudioLLM/CosyVoice2-0.5B"}, True)
    p.conn = SimpleNamespace(confirmed_control_receipt=("turn", "表情已切换。") if receipt else None,
                             confirmed_speaker_volume=volume)
    seen = []
    async def stream(sentence, scope, voice, spoken, caption, handler, packet_queued):
        seen.append(caption)
        if len(seen) == 1:
            if queued:
                packet_queued.set()
            raise TemporarySpeechError("upstream")
    monkeypatch.setattr(p, "_current", lambda *args: True)
    monkeypatch.setattr(p, "_stream", stream)
    try:
        call = p._synthesize_unit("turn", (), "diana", "表情已切换。", "表情已切换。", None)
        if attempts == 2:
            await call
        else:
            with pytest.raises(TemporarySpeechError):
                await call
        assert seen == ["表情已切换。"] * attempts
    finally:
        p._manager.close()
