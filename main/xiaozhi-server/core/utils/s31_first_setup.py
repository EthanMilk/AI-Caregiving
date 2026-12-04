"""Capture the explicitly authorized S31 owner's sample in memory."""

import asyncio
from collections import deque
from dataclasses import dataclass, field
import re
import time
from urllib.parse import urlsplit

import httpx
import numpy as np

from core.utils.s31_setup_screen import SetupScreen


SAMPLE_BYTES = 192000  # Six seconds of mono PCM16 at 16 kHz.
FRAME_BYTES = 640
LEADING_QUIET_FRAMES = 10
TRAILING_QUIET_FRAMES = 12
SPEECH_WAIT_SECONDS = 100
MAX_PROMPT_TAKES = 3
PROMPT_PREFIX = "我是主人"
DIGIT_NAMES = "零一二三四五六七八九"
TRANSCRIPT = str.maketrans(DIGIT_NAMES + "〇两幺０１２３４５６７８９", "0123456789" + "0210123456789")


@dataclass
class SpeechWindow:
    """Keep a short lead-in only while waiting for a speech onset."""

    leading_frames: deque = field(default_factory=lambda: deque(maxlen=24))
    pcm: bytearray = field(default_factory=bytearray)

    def add(self, conn, frame):
        if self.pcm:
            self.pcm.extend(frame)
            return
        heard_voice = conn.vad.is_vad(conn, frame)
        self.leading_frames.append(frame)
        if heard_voice and len(self.leading_frames) == self.leading_frames.maxlen:
            self.pcm.extend(b"".join(self.leading_frames))
            self.leading_frames.clear()

    def clear(self):
        self.leading_frames.clear()
        self.pcm.clear()


@dataclass
class Capture:
    generation: int
    started: float = float("inf")
    sample_end: int | None = None
    invalid: bool = False
    display_receipt: dict | None = None
    wake_reset: bool = False
    submitting: bool = False
    speech: SpeechWindow = field(default_factory=SpeechWindow)
    heard_voice: asyncio.Event = field(default_factory=asyncio.Event)
    done: asyncio.Event = field(default_factory=asyncio.Event)


def spoken_digits(text, digits):
    if isinstance(text, dict):
        if text.get("_asrStatus") or text.get("event") in {"Noise", "Music", "BGM"}:
            return False
        text = text.get("content")
    if not isinstance(text, str):
        return False
    normalized = re.sub(r"[\s，。！？、；：,.!?:;]", "", text).translate(TRANSCRIPT)
    return normalized == PROMPT_PREFIX + digits


def speech_activity(raw):
    """Return frame offsets with usable energy above the lead-in noise."""
    if not raw or len(raw) % FRAME_BYTES:
        return None
    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32).reshape(-1, FRAME_BYTES // 2)
    if np.mean(np.abs(samples) >= 32000) > .003:
        return None
    levels = np.sqrt(np.mean(samples * samples, axis=1))
    noise = max(50.0, float(np.median(levels[:LEADING_QUIET_FRAMES])))
    return np.flatnonzero(levels > max(160, noise * 3.2))


def usable_sample(raw, expected_bytes=SAMPLE_BYTES):
    """Trim quiet edges and reject short, clipped or poorly separated speech."""
    if len(raw) != expected_bytes:
        return None
    active = speech_activity(raw)
    if (active is None or len(active) < 40 or active[0] < LEADING_QUIET_FRAMES
            or active[-1] >= len(raw) // FRAME_BYTES - TRAILING_QUIET_FRAMES):
        return None
    if active[-1] - active[0] + 1 < 50:
        return None
    start = (active[0] - 8) * FRAME_BYTES
    end = (active[-1] + 9) * FRAME_BYTES
    return bytes(raw[start:end])


def _settings(conn):
    revision = getattr(conn, "device_credential_revision", "")
    transport = getattr(conn.websocket, "transport", None)
    settings = conn.config.get("manager-api", {})
    base = settings.get("url", "").rstrip("/")
    try:
        origin = urlsplit(base)
    except ValueError:
        return None
    trusted_manager = ((origin.scheme == "https" and origin.hostname)
                       or (origin.scheme == "http" and origin.hostname in {"127.0.0.1", "::1"}))
    if (not re.fullmatch(r"[0-9a-f]{64}", revision)
            or not re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}", conn.device_id or "")
            or transport is None
            or transport.get_extra_info("ssl_object") is None or not trusted_manager
            or origin.username or origin.password or origin.query or origin.fragment or not settings.get("secret")):
        return None
    return base + "/config/s31-first-setup/" + conn.device_id, {
        "Authorization": "Bearer " + settings["secret"], "Device-Revision": revision
    }


def _current(conn, capture):
    return (getattr(conn, "s31_first_setup_capture", None) is capture
            and conn.audio_input_generation == capture.generation and not conn.stop_event.is_set()
            and not conn.client_is_speaking)


def restart_take_after_wake(conn):
    """Keep an already displayed challenge when a listening device wakes again."""
    capture = getattr(conn, "s31_first_setup_capture", None)
    if (capture is None or capture.display_receipt is None or capture.submitting
            or not _current(conn, capture)):
        return False
    capture.wake_reset = True
    capture.heard_voice.set()
    capture.done.set()
    return True


def _arm_take(conn, capture, delay):
    conn.reset_audio_states()
    capture.speech.clear()
    capture.sample_end = None
    capture.invalid = False
    capture.wake_reset = False
    capture.heard_voice.clear()
    capture.done.clear()
    capture.started = time.perf_counter() + delay


async def _notify(conn, text):
    from core.handle.sendAudioHandle import send_display_message
    try:
        await send_display_message(conn, text)
    except Exception:
        pass


async def capture_audio(conn, frame):
    capture = getattr(conn, "s31_first_setup_capture", None)
    if capture is None:
        if not getattr(conn, "s31_first_setup_available", False) or frame is None:
            return False
        wake = getattr(conn, "s31_first_setup_wake", None)
        if wake is None or not 0 <= time.perf_counter() - wake <= 12 or conn.client_is_speaking:
            return False
        conn.s31_first_setup_available = False
        settings = _settings(conn)
        if settings is None or type(conn.asr).__module__ != "core.providers.asr.fun_local":
            await _notify(conn, "声纹登记需要安全语音连接和本地识别")
            return False
        capture = Capture(frame.generation)
        conn.s31_first_setup_capture = capture
        conn.s31_first_setup_task = asyncio.create_task(_record(conn, capture, *settings))
        return True

    if capture.done.is_set():
        return True
    if not _current(conn, capture):
        capture.invalid = True
        capture.heard_voice.set()
        capture.done.set()
        return True
    if frame is None or frame.acquired_at is None or frame.acquired_at < capture.started:
        return True
    if (frame.sample_end is None or len(frame.pcm) != FRAME_BYTES
            or (capture.sample_end is not None and frame.sample_end != capture.sample_end + FRAME_BYTES // 2)
            or getattr(frame.playback, "client_is_speaking", False)):
        capture.invalid = True
        capture.heard_voice.set()
        capture.done.set()
        return True
    capture.sample_end = frame.sample_end
    capture.speech.add(conn, frame.pcm)
    if capture.speech.pcm:
        capture.heard_voice.set()
    if len(capture.speech.pcm) == SAMPLE_BYTES:
        capture.done.set()
    return True


async def _record(conn, capture, base, headers):
    from core.providers.asr.base import ASRProviderBase
    from core.utils.audio_input import begin_capture

    attempt = None
    completed = False
    report = None
    screen = SetupScreen(conn)
    async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=1), trust_env=False) as client:
        try:
            response = await client.post(base + "/claim", headers=headers, timeout=2)
            if response.status_code == 204:
                return
            response.raise_for_status()
            challenge = response.json()
            if not isinstance(challenge, dict):
                return
            supplied = challenge.get("attempt")
            if not isinstance(supplied, str) or not re.fullmatch(r"[0-9a-f]{32}", supplied):
                return
            attempt = supplied
            headers = {**headers, "Enrollment-Attempt": attempt}
            digits = challenge.get("digits")
            if not isinstance(digits, str) or not re.fullmatch(r"[0-9]{4}", digits) or not _current(conn, capture):
                return
            report = "声纹未登记，请在安静处重新授权后再试"
            prompt = PROMPT_PREFIX + "\n" + " ".join(digits)
            receipt = await screen.present("请读", prompt, 115000)
            if receipt is None or not _current(conn, capture):
                return
            capture.display_receipt = receipt
            loop = asyncio.get_running_loop()
            end = loop.time() + SPEECH_WAIT_SECONDS
            _arm_take(conn, capture, .25)
            for _ in range(MAX_PROMPT_TAKES):
                await asyncio.wait_for(capture.heard_voice.wait(), max(0, end - loop.time()))
                await asyncio.wait_for(capture.done.wait(), min(8, max(0, end - loop.time())))
                if not _current(conn, capture):
                    return
                sample = None if capture.invalid or capture.wake_reset else usable_sample(capture.speech.pcm)
                if sample is not None:
                    frames = [sample]
                    artifacts = ASRProviderBase.AudioArtifacts(pcm_frames=frames, pcm_bytes=sample,
                                                               file_path=None, temp_path=None)
                    text, _ = await asyncio.wait_for(conn.asr.speech_to_text(frames, conn.session_id, artifacts),
                                                     min(7, max(0, end - loop.time())))
                    if not _current(conn, capture):
                        return
                    if spoken_digits(text, digits) and not capture.wake_reset:
                        break
                # Discard unrelated audio while retaining the same display and backend challenge.
                _arm_take(conn, capture, .65 if capture.wake_reset else .25)
            else:
                return
            capture.submitting = True
            response = await client.post(base + "/voice", content=sample,
                                         headers={**headers, "Content-Type": "application/octet-stream"})
            completed = response.status_code == 204
            if completed:
                report = "主人声纹已登记"
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, TypeError):
            if report is None:
                report = "暂时无法开始主人声纹登记"
        finally:
            capture.speech.clear()
            await screen.clear()
            if attempt and not completed and not conn.stop_event.is_set():
                try:
                    await client.post(base + "/cancel", headers=headers, timeout=2)
                except httpx.HTTPError:
                    pass
            if getattr(conn, "s31_first_setup_capture", None) is capture:
                if not conn.stop_event.is_set():
                    begin_capture(conn)
                    if report:
                        await _notify(conn, report)
                conn.s31_first_setup_capture = None
