import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
import requests

from core.providers.tts import edge
from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import SentenceType
from core.utils.util import pcm_to_data_stream


def create_provider():
    provider = edge.TTSProvider({"voice": "zh-CN-XiaoxiaoNeural", "private_voice": "zh-TW-HsiaoYuNeural"}, True)
    connection = SimpleNamespace(
        device_id="02:00:00:00:00:02", diagnostics=Mock(), read_config_from_api=True,
        _device_role_config={"versionNo": 12, "ttsId": "TTS_EdgeTTS"},
        config={"manager-api": {"url": "http://manager.invalid/xiaozhi", "secret": "test"},
                "selected_module": {"TTS": "TTS_EdgeTTS"}},
    )
    provider.conn = connection
    provider._manager.close()
    provider._manager = Mock()
    return provider, connection


def selected(code, version, voice_only=True, model="TTS_EdgeTTS"):
    context = MagicMock()
    context.__enter__.return_value.json.return_value = {
        "code": 0, "data": {"voice": code, "versionNo": version, "voiceOnly": voice_only, "modelId": model},
    }
    return context


def wire_to_fake_edge(monkeypatch):
    requests_seen = []

    class Speech:
        def __init__(self, text, voice, **_):
            requests_seen.append((text, voice))

        async def stream(self):
            yield {"type": "audio", "data": b"test"}

    def render(provider, text, handler):
        handler(asyncio.run(provider.text_to_speak(text, None)))

    monkeypatch.setattr(edge.edge_tts, "Communicate", Speech)
    monkeypatch.setattr(TTSProviderBase, "to_tts_stream", render)
    return requests_seen


def render_turn(provider, sentence, text):
    provider.current_sentence_id = sentence
    provider.to_tts_stream(text, lambda _: None)


def test_voice_refresh_is_once_per_turn_and_receipt_matches_edge_request(monkeypatch):
    provider, connection = create_provider()
    heard = wire_to_fake_edge(monkeypatch)
    provider._manager.get.side_effect = [
        selected("zh-TW-HsiaoYuNeural", 12), selected("zh-CN-XiaoyiNeural", 13),
    ]
    provider.begin_speech_turn("first")
    render_turn(provider, "first", "one")
    render_turn(provider, "first", "still first")
    render_turn(provider, "next", "two")
    assert heard == [
        ("one", "zh-TW-HsiaoYuNeural"), ("still first", "zh-TW-HsiaoYuNeural"), ("two", "zh-CN-XiaoyiNeural"),
    ]
    assert provider._manager.get.call_count == 2
    assert provider._manager.get.call_args.kwargs["params"]["loadedVersion"] == 12
    connection.diagnostics.audio_source.assert_called_with("next", "CLOUD_TTS", "zh-CN-XiaoyiNeural")


def test_mixed_config_keeps_the_same_voice_until_the_new_session(monkeypatch):
    provider, _ = create_provider()
    heard = wire_to_fake_edge(monkeypatch)
    provider._manager.get.return_value = selected("zh-CN-XiaoyiNeural", 14, voice_only=False)
    render_turn(provider, "old-session", "one")
    assert heard == [("one", "zh-TW-HsiaoYuNeural")]


@pytest.mark.parametrize("rejected", [
    selected("other", 14, voice_only=False, model="TTS_Offline"),
    requests.Timeout(),
])
def test_provider_change_or_failed_lookup_does_not_send_text_to_the_stale_provider(monkeypatch, rejected):
    provider, connection = create_provider()
    heard = wire_to_fake_edge(monkeypatch)
    provider._manager.get.side_effect = [rejected, selected("zh-CN-XiaoyiNeural", 13)]
    render_turn(provider, "rejected", "private")
    render_turn(provider, "rejected", "still private")
    connection.diagnostics.fault.assert_called_once_with("TTS_VOICE_SELECTION_FAILED")
    assert heard == []
    render_turn(provider, "recovered", "two")
    assert heard == [("two", "zh-CN-XiaoyiNeural")]


def test_standalone_provider_keeps_its_configured_voice(monkeypatch):
    provider, connection = create_provider()
    heard = wire_to_fake_edge(monkeypatch)
    connection.read_config_from_api = False
    render_turn(provider, "standalone", "one")
    provider._manager.get.assert_not_called()
    assert heard == [("one", "zh-TW-HsiaoYuNeural")]


def streaming_provider(monkeypatch):
    provider, conn = create_provider()
    conn.read_config_from_api = False
    conn.device_id = edge.S31
    conn.voice_frame_ms = 20
    conn.loop = asyncio.get_running_loop()
    conn.stop_event = threading.Event()
    conn.client_abort = False
    conn.sentence_id = provider.current_sentence_id = "old"
    conn.diagnostics.turn = {"sentence": "old", "replyKind": "MODEL"}
    conn.pet_settings = {"bound": True, "childId": "test", "version": 1}
    monkeypatch.setattr(edge.shutil, "which", lambda _: "ffmpeg")
    return provider, conn


@pytest.mark.asyncio
async def test_preconnect_is_once_per_audio_epoch_and_does_not_synthesize(monkeypatch):
    provider, conn = streaming_provider(monkeypatch)
    prepared = []
    cancelled = []
    selected_transport = object()

    class Warm:
        async def prepare(self):
            prepared.append(self)
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.append(self)
                raise

        def take(self):
            return selected_transport

    requests = MagicMock()
    monkeypatch.setattr(edge, "EdgePreconnect", Warm)
    monkeypatch.setattr(edge, "EdgeWebsocketPreconnect", Warm)
    monkeypatch.setattr(provider, "_communicate", requests)
    conn.audio_input_generation = 1
    conn.asr_utterance_generation = 2
    provider.preconnect_http()
    provider.preconnect_http()
    await asyncio.sleep(0)
    assert len(prepared) == 1
    requests.assert_not_called()

    conn.asr_utterance_generation = 3
    provider.preconnect_http()
    await asyncio.sleep(0)
    assert len(prepared) == 2
    assert cancelled == prepared[:1]
    assert provider._take_preconnect() is selected_transport
    assert provider._take_preconnect() is None
    await asyncio.sleep(0)
    assert cancelled == prepared


@pytest.mark.asyncio
async def test_unready_preconnect_falls_back_without_waiting(monkeypatch):
    provider, conn = streaming_provider(monkeypatch)
    wait_for_network = asyncio.Event()

    class Warm:
        async def prepare(self):
            await wait_for_network.wait()

        def take(self):
            return None

    monkeypatch.setattr(edge, "EdgePreconnect", Warm)
    provider.preconnect_http()
    await asyncio.sleep(0)
    assert provider._take_preconnect() is None
    await asyncio.sleep(0)
    conn.asr_utterance_generation = 1
    provider._preconnect_enabled = False
    provider.preconnect_http()
    assert provider._preconnect is None


@pytest.mark.asyncio
async def test_stream_queues_original_caption_and_all_packets_with_the_selected_voice(monkeypatch):
    provider, conn = streaming_provider(monkeypatch)

    async def synth(spoken, voice, decoder, current, emit, sentence):
        assert current() and (spoken, voice, sentence) == ("第一句。", provider.voice, "old")
        emit(b"head")
        emit(b"tail")

    monkeypatch.setattr(provider, "_synthesize_stream", synth)
    await asyncio.to_thread(provider.to_tts_stream, "第一句。", provider.handle_opus)
    assert provider.tts_audio_queue.get_nowait() == (SentenceType.FIRST, None, "第一句。", "old")
    assert provider.tts_audio_queue.get_nowait() == (SentenceType.MIDDLE, b"head", None, "old")
    assert provider.tts_audio_queue.get_nowait() == (SentenceType.MIDDLE, b"tail", None, "old")
    assert provider.tts_audio_queue.empty()
    conn.diagnostics.audio_source.assert_called_once_with("old", "CLOUD_TTS", provider.voice)


@pytest.mark.asyncio
async def test_abort_wakes_text_worker_and_drops_old_packets_after_next_turn(monkeypatch):
    provider, conn = streaming_provider(monkeypatch)
    queued = asyncio.Event()
    closed = asyncio.Event()

    async def synth(spoken, voice, decoder, current, emit, sentence):
        emit(b"head")
        queued.set()
        try:
            await asyncio.Event().wait()
        finally:
            emit(b"late-old-packet")
            closed.set()

    monkeypatch.setattr(provider, "_synthesize_stream", synth)
    running = asyncio.create_task(asyncio.to_thread(provider.to_tts_stream, "第一句。", provider.handle_opus))
    await asyncio.wait_for(queued.wait(), 2)
    conn.sentence_id = "new"
    provider.detach_response("old")
    await asyncio.wait_for(running, 2)
    await asyncio.wait_for(closed.wait(), 2)
    assert provider.tts_audio_queue.get_nowait()[0] == SentenceType.FIRST
    assert provider.tts_audio_queue.get_nowait()[1] == b"head"
    assert provider.tts_audio_queue.empty()


@pytest.mark.asyncio
@pytest.mark.parametrize("after_packet", [False, True])
async def test_stream_retry_cannot_repeat_partially_played_words(monkeypatch, after_packet):
    provider, _ = streaming_provider(monkeypatch)
    legacy = Mock()

    async def fail(spoken, voice, decoder, current, emit, sentence):
        if after_packet:
            emit(b"head")
        raise RuntimeError("test cloud failure")

    monkeypatch.setattr(provider, "_synthesize_stream", fail)
    monkeypatch.setattr(TTSProviderBase, "to_tts_stream", legacy)
    if after_packet:
        with pytest.raises(RuntimeError, match="test cloud failure"):
            await asyncio.to_thread(provider.to_tts_stream, "第一句。", provider.handle_opus)
        legacy.assert_not_called()
    else:
        await asyncio.to_thread(provider.to_tts_stream, "第一句。", provider.handle_opus)
        legacy.assert_called_once()


@pytest.mark.asyncio
async def test_changed_child_review_scope_stops_the_already_approved_stream(monkeypatch):
    provider, conn = streaming_provider(monkeypatch)

    async def synth(spoken, voice, decoder, current, emit, sentence):
        emit(b"head")
        conn.pet_settings["version"] = 2
        emit(b"stale")
        assert not current()

    monkeypatch.setattr(provider, "_synthesize_stream", synth)
    await asyncio.to_thread(provider.to_tts_stream, "第一句。", provider.handle_opus)
    assert provider.tts_audio_queue.get_nowait()[0] == SentenceType.FIRST
    assert provider.tts_audio_queue.get_nowait()[1] == b"head"
    assert provider.tts_audio_queue.empty()


@pytest.mark.asyncio
async def test_stream_matches_buffered_opus_across_two_units_including_padding(monkeypatch):
    provider, conn = streaming_provider(monkeypatch)
    conn.sample_rate = 24000
    units = [
        b"".join((sample % 137 - 68).to_bytes(2, "little", signed=True) for sample in range(length))
        for length in (1861, 3927)
    ]
    remaining = iter(units)

    async def decoded(chunks, executable, rate):
        pcm = next(remaining)
        for index in range(0, len(pcm), 275):
            yield pcm[index:index + 275]

    monkeypatch.setattr(edge, "decode_mp3", decoded)
    buffered = edge.OpusEncoderUtils(24000, 1, 20)
    legacy_packets, packets = [], []
    for pcm in units:
        pcm_to_data_stream(pcm, True, legacy_packets.append, 24000, buffered)
        await provider._synthesize_stream("一段。", provider.voice, "ffmpeg", lambda: True, packets.append, "old")
        assert packets == legacy_packets
