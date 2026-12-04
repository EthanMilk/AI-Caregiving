"""Regression coverage for the physical S31 display gate."""
import asyncio
import json
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

from core.utils import s31_first_setup as enrollment
from core.utils.s31_setup_screen import SetupScreen


class ScreenTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.rpc = AsyncMock()
        self.conn = SimpleNamespace(server=SimpleNamespace(device_control=SimpleNamespace(rpc=self.rpc)),
                                    mcp_client=SimpleNamespace(is_ready=AsyncMock(return_value=True)),
                                    stop_event=asyncio.Event())
        self.screen = SetupScreen(self.conn)

    @staticmethod
    def response(data):
        return {"content": [{"type": "text", "text": json.dumps(data)}]}

    def status(self, **changes):
        status = {"accepted": True, "cardId": self.screen.card_id, "lcdReady": False,
                  "visualKind": "text", "cardRevision": 42, "presentedRevision": 41,
                  "lcdFlushCount": 3, "coveredByPet": False}
        return self.response(dict(status, **changes))

    async def test_waits_for_this_card_to_reach_lcd_then_clears_only_this_card(self):
        self.rpc.side_effect = [self.response({"accepted": False}), self.status(),
                                self.status(lcdReady=True, presentedRevision=42),
                                self.status(lcdReady=True, presentedRevision=42),
                                self.response(True)]
        receipt = await self.screen.present("请读", "我是主人\n0 1 2 3", 115000)
        self.assertEqual(receipt, {"cardId": self.screen.card_id, "cardRevision": 42,
                                   "presentedRevision": 42, "lcdFlushCount": 3})
        args = [call.args[2] for call in self.rpc.call_args_list]
        self.assertEqual([arg["name"].split(".")[-1] for arg in args],
                         ["get_card_status", "show_card", "get_card_status"])
        card = json.loads(args[1]["arguments"]["card"])
        self.assertEqual(card["pages"], ["我是主人\n0 1 2 3"])
        self.assertNotIn("0 1 2 3", repr(receipt))
        await self.screen.clear()
        self.assertEqual(self.rpc.call_args.args[2]["name"], "self.education.clear_card")

    async def test_does_not_accept_or_clear_a_replacement_card(self):
        self.rpc.side_effect = [self.response({"accepted": False}), self.status(),
                                self.status(cardId="another", lcdReady=True),
                                self.status(cardId="another", lcdReady=True)]
        self.assertIsNone(await self.screen.present("请读", "测试", 115000))
        await self.screen.clear()
        self.assertNotIn("self.education.clear_card", [call.args[2]["name"] for call in self.rpc.call_args_list])

    async def test_preserves_existing_screen(self):
        self.rpc.return_value = self.status(cardId="existing", lcdReady=True)
        self.assertIsNone(await self.screen.present("请读", "测试", 115000))
        await self.screen.clear()
        self.assertEqual(self.rpc.call_count, 1)


class RecordingGateTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_frames_reach_enrollment_before_the_acknowledged_prompt(self):
        conn = SimpleNamespace(audio_input_generation=7, stop_event=asyncio.Event(), client_is_speaking=False,
                               vad=SimpleNamespace(is_vad=lambda _conn, pcm: any(pcm)),
                               reset_audio_states=Mock())
        capture = enrollment.Capture(7)
        conn.s31_first_setup_capture = capture
        self.assertIsNone(capture.display_receipt)
        packet = SimpleNamespace(generation=7, acquired_at=0.0, pcm=b"\x01" * 640,
                                 sample_end=320, playback=None)
        for _ in range(40):
            self.assertTrue(await enrollment.capture_audio(conn, packet))
        self.assertFalse(capture.speech.leading_frames)
        self.assertFalse(capture.heard_voice.is_set())
        self.assertFalse(capture.speech.pcm)

        # Use the same task and transition used by Manager's one-use challenge.
        shown = asyncio.Event()
        release = asyncio.Event()

        async def present(*_args):
            shown.set()
            await release.wait()
            return {"cardId": "fixture", "cardRevision": 3, "presentedRevision": 3, "lcdFlushCount": 8}

        screen = SimpleNamespace(present=present, clear=AsyncMock())
        challenge = SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                                    json=lambda: {"attempt": "f" * 32, "digits": "0123"})
        http = SimpleNamespace(post=AsyncMock(return_value=challenge))
        with patch.object(enrollment, "SetupScreen", return_value=screen), \
             patch.object(enrollment.httpx, "AsyncClient") as context, \
             patch.object(enrollment, "_notify", new=AsyncMock()), \
             patch.dict(sys.modules, {
                 "core.providers.asr.base": SimpleNamespace(ASRProviderBase=object),
                 "core.utils.audio_input": SimpleNamespace(begin_capture=lambda _conn: None),
             }):
            context.return_value.__aenter__.return_value = http
            task = asyncio.create_task(enrollment._record(conn, capture, "http://localhost", {}))
            try:
                await asyncio.wait_for(shown.wait(), 2)
                self.assertTrue(await enrollment.capture_audio(conn, packet))
                self.assertFalse(capture.speech.leading_frames)
                release.set()
                await asyncio.sleep(0)
                self.assertIsNotNone(capture.display_receipt)
                for index in range(32):
                    voiced = index >= 25
                    frame = SimpleNamespace(generation=7, acquired_at=capture.started + index * .02,
                                            pcm=bytes([int(voiced)]) * 640,
                                            sample_end=(index + 1) * 320, playback=None)
                    await enrollment.capture_audio(conn, frame)
                self.assertTrue(capture.heard_voice.is_set())
                self.assertEqual(len(capture.speech.pcm), 30 * 640)
                self.assertTrue(all(value == 0 for value in capture.speech.pcm[:20 * 640]))
                self.assertEqual([call.args[0] for call in http.post.call_args_list], ["http://localhost/claim"])
            finally:
                conn.stop_event.set()
                capture.heard_voice.set()
                capture.done.set()
                await asyncio.wait_for(task, 2)
            self.assertFalse(capture.speech.pcm)
            screen.clear.assert_awaited_once()

    async def test_wake_and_nonmatching_speech_keep_one_challenge_until_the_matching_read(self):
        conn = SimpleNamespace(audio_input_generation=7, stop_event=asyncio.Event(), client_is_speaking=False,
                               session_id="fixture", reset_audio_states=Mock(),
                               asr=SimpleNamespace(speech_to_text=AsyncMock(
                                   side_effect=[("元仔在吗", None), ("我是主人零一二三", None)])))
        capture = enrollment.Capture(7)
        conn.s31_first_setup_capture = capture
        self.assertFalse(enrollment.restart_take_after_wake(conn))
        screen = SimpleNamespace(present=AsyncMock(return_value={"cardId": "same-prompt"}), clear=AsyncMock())
        challenge = SimpleNamespace(status_code=200, raise_for_status=lambda: None,
                                    json=lambda: {"attempt": "a" * 32, "digits": "0123"})
        http = SimpleNamespace(post=AsyncMock(side_effect=[challenge, SimpleNamespace(status_code=204)]))
        with patch.object(enrollment, "SetupScreen", return_value=screen), \
             patch.object(enrollment.httpx, "AsyncClient") as context, \
             patch.object(enrollment, "_notify", new=AsyncMock()), \
             patch.object(enrollment, "usable_sample", side_effect=[b"discard", b"accepted"]), \
             patch.dict(sys.modules, {
                 "core.providers.asr.base": SimpleNamespace(ASRProviderBase=SimpleNamespace(AudioArtifacts=SimpleNamespace)),
                 "core.utils.audio_input": SimpleNamespace(begin_capture=lambda _conn: None),
             }):
            context.return_value.__aenter__.return_value = http
            task = asyncio.create_task(enrollment._record(conn, capture, "http://localhost", {}))

            async def armed(takes):
                while conn.reset_audio_states.call_count < takes:
                    await asyncio.sleep(.01)

            try:
                await asyncio.wait_for(armed(1), 2)
                self.assertTrue(enrollment.restart_take_after_wake(conn))
                await asyncio.wait_for(armed(2), 2)
                capture.heard_voice.set()
                capture.done.set()
                await asyncio.wait_for(armed(3), 2)
                self.assertFalse(screen.clear.called)
                self.assertEqual(http.post.call_count, 1)
                capture.heard_voice.set()
                capture.done.set()
                await asyncio.wait_for(task, 2)
            finally:
                if not task.done():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
            self.assertEqual([call.args[0] for call in http.post.call_args_list],
                             ["http://localhost/claim", "http://localhost/voice"])
            self.assertEqual(http.post.call_args.kwargs["content"], b"accepted")
            screen.present.assert_awaited_once()
            screen.clear.assert_awaited_once()
