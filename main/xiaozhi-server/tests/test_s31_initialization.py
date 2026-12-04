import asyncio
import time
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core.utils import s31_initialization as setup


FakeLocalRecognizer = type("FakeLocalRecognizer", (), {"__module__": "core.providers.asr.fun_local"})
VOICED_PCM = b"\xe8\x03" * (setup.FRAME_BYTES // 2)


def session():
    return SimpleNamespace(
        monitor_protected=True, need_bind=False, device_id="01:02:03:04:05:06",
        device_credential_revision="a" * 64, websocket=SimpleNamespace(remote_address=("127.0.0.1", 1000)),
        config={"manager-api": {"url": "http://127.0.0.1:8004/xiaozhi", "secret": "fixture"}},
        audio_input_generation=4, client_is_speaking=False, client_have_voice=False,
        stop_event=asyncio.Event(), reset_audio_states=Mock(),
        vad=SimpleNamespace(is_vad=Mock(return_value=True)), asr=FakeLocalRecognizer(),
    )


def frame(end, generation=4, acquired=None, pcm=None):
    return SimpleNamespace(sample_end=end, generation=generation,
                           acquired_at=time.perf_counter() if acquired is None else acquired,
                           pcm=bytes(setup.FRAME_BYTES) if pcm is None else pcm)


class InitializationTests(unittest.IsolatedAsyncioTestCase):
    async def test_ordinary_frames_do_not_wait_for_manager_or_become_a_sample(self):
        conn = session()
        checking = asyncio.Event()

        async def wait(*args):
            await checking.wait()

        with patch.object(setup, "_check", wait):
            self.assertFalse(await setup.capture_audio(conn, frame(320)))
            pending = conn.s31_initialization_task
            self.assertFalse(await setup.capture_audio(conn, frame(640)))
            self.assertIs(pending, conn.s31_initialization_task)
            checking.set()
            await pending
        self.assertIsNone(getattr(conn, "s31_initialization_capture", None))

    async def test_requires_authenticated_loopback_route_for_protected_voice(self):
        conn = session()
        conn.websocket.remote_address = ("192.168.0.33", 1000)
        self.assertFalse(await setup.capture_audio(conn, frame(320)))
        conn.websocket.remote_address = ("127.0.0.1", 1000)
        conn.device_credential_revision = ""
        self.assertFalse(await setup.capture_audio(conn, frame(320)))
        self.assertIsNone(getattr(conn, "s31_initialization_task", None))

    async def test_reads_only_after_display_and_releases_to_chat_after_owner_match(self):
        conn = session()
        seen = []
        speaker_claim = "a" * 32
        confirmed = asyncio.Event()

        async def post(url, **kwargs):
            action = url.rsplit("/", 1)[-1]
            seen.append(action)
            if action == "claim":
                return SimpleNamespace(status_code=200, json=lambda: {"attempt": speaker_claim, "petName": "小影"},
                                       raise_for_status=lambda: None)
            self.assertEqual(kwargs["headers"]["Setup-Attempt"], speaker_claim)
            if action == "ready":
                self.assertEqual(kwargs["json"]["petName"], "小影")
                confirmed.set()
            if action == "voice":
                self.assertEqual(kwargs["content"], transcribe.await_args.args[1])
                self.assertLess(len(kwargs["content"]), setup.SAMPLE_BYTES)
            return SimpleNamespace(status_code=204)

        client = AsyncMock()
        client.__aenter__.return_value.post = post
        screen = Mock()
        screen.present = AsyncMock(return_value={"cardId": "s31-voice-" + "1" * 20, "cardRevision": 1,
                                                 "presentedRevision": 1, "lcdFlushCount": 1})
        screen.clear = AsyncMock()
        recognizing = asyncio.Event()
        release = asyncio.Event()

        async def recognize(_conn, _sample):
            if recognizing.is_set():
                return "matched"
            recognizing.set()
            await release.wait()
            return "other-utterance"

        transcribe = AsyncMock(side_effect=recognize)
        conn.vad.is_vad.side_effect = lambda _conn, packet: bool(any(packet))
        with (
            patch.object(setup.httpx, "AsyncClient", return_value=client),
            patch.object(setup, "SetupScreen", return_value=screen),
            patch.object(setup, "_heard_prompt", transcribe),
        ):
            await setup.capture_audio(conn, frame(320))
            task = conn.s31_initialization_task
            await asyncio.wait_for(confirmed.wait(), 2)
            capture = conn.s31_initialization_capture
            self.assertTrue(await setup.capture_audio(conn, frame(320, acquired=capture.start - 1)))
            self.assertEqual(len(capture.speech.pcm), 0)
            for index in range(1, 201):
                voice = VOICED_PCM if 33 <= index < 133 else None
                self.assertTrue(await setup.capture_audio(conn, frame(index * 320, acquired=capture.start + 1, pcm=voice)))
            await asyncio.wait_for(recognizing.wait(), 2)
            for index in range(201, 401):
                voice = VOICED_PCM if 232 <= index < 332 else None
                self.assertTrue(await setup.capture_audio(conn, frame(index * 320, acquired=capture.start + 1, pcm=voice)))
            self.assertEqual(seen, ["claim", "ready"])
            self.assertEqual(len(capture.takes), 1)
            release.set()
            await asyncio.wait_for(task, 2)
            self.assertIsNone(conn.s31_initialization_capture)
            self.assertEqual(len(capture.speech.pcm), 0)
            self.assertFalse(await setup.capture_audio(conn, frame(251 * 320)))
        self.assertEqual(seen, ["claim", "ready", "voice"])
        self.assertIn("小影", screen.present.await_args.args[0])
        self.assertEqual(screen.present.await_args.args[1], setup.PROMPT)
        self.assertEqual(transcribe.await_count, 2)
        screen.clear.assert_awaited_once()
        self.assertTrue(conn.monitor_protected)

    async def test_frame_loss_discards_partial_sample(self):
        conn = session()
        conn.s31_initialization_capture = setup.Capture(4, start=0)
        capture = conn.s31_initialization_capture
        self.assertTrue(await setup.capture_audio(conn, frame(320)))
        self.assertTrue(await setup.capture_audio(conn, frame(960)))
        self.assertTrue(capture.invalid)
        self.assertTrue(capture.done.is_set())

    async def test_retries_busy_recognizer_on_the_same_qualified_take(self):
        conn = session()
        capture = setup.Capture(conn.audio_input_generation)
        selected = bytes(setup.SAMPLE_BYTES)
        capture.takes.append(selected)
        capture.done.set()
        take = bytes(64000)
        transcribe = AsyncMock(side_effect=["recognizer-busy", "matched"])
        with (patch.object(setup, "usable_sample", return_value=take),
              patch.object(setup, "_heard_prompt", transcribe)):
            self.assertEqual(await setup._read_sample(conn, capture), (take, None))
        self.assertEqual(transcribe.await_count, 2)
        self.assertTrue(all(call.args == (conn, take) for call in transcribe.await_args_list))
        conn.reset_audio_states.assert_not_called()

    def test_overlong_utterance_is_discarded_until_quiet(self):
        conn = session()
        conn.vad.is_vad.side_effect = lambda _conn, packet: bool(any(packet))
        capture = setup.Capture(conn.audio_input_generation)
        silence = bytes(setup.FRAME_BYTES)
        for packet in [silence] * 32 + [VOICED_PCM] * 315:
            capture.add(conn, packet)
        self.assertTrue(capture.discarding)
        self.assertFalse(capture.takes)
        for packet in [silence] * setup.END_QUIET_FRAMES + [VOICED_PCM] * 90 + [silence] * setup.END_QUIET_FRAMES:
            capture.add(conn, packet)
        self.assertEqual(len(capture.takes), 1)
        raw = capture.takes[0]
        self.assertIsNotNone(setup.usable_sample(raw, len(raw)))

    async def test_rejects_unrelated_or_partial_utterance(self):
        self.assertEqual(setup._prompt_result("藍天白雲，請確認一下是我。"), "matched")
        self.assertEqual(setup._prompt_result({"event": "Speech", "content": setup.PROMPT}), "matched")
        self.assertEqual(setup._prompt_result({"event": "Noise", "content": setup.PROMPT}), "non-speech")
        self.assertEqual(setup._prompt_result({"event": "Speech", "_asrStatus": "BUSY"}), "recognizer-busy")
        self.assertEqual(setup._prompt_result("蓝天白云。"), "other-utterance")
        self.assertEqual(setup._prompt_result("小影，我想问你一个问题。"), "other-utterance")
        self.assertEqual(setup._prompt_result(setup.PROMPT + " A"), "other-utterance")
