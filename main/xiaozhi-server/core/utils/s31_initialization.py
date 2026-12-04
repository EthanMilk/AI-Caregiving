"""A one-time S31 owner check, armed from the authenticated initialization page."""

import asyncio
from collections import deque
from dataclasses import dataclass, field
import logging
import re
import time
from urllib.parse import urlsplit

import httpx
import numpy as np

from core.utils.s31_first_setup import (
    FRAME_BYTES,
    LEADING_QUIET_FRAMES,
    SpeechWindow,
    usable_sample,
)
from core.utils.s31_setup_screen import SetupScreen


SAMPLE_BYTES = 160000
CAPTURE_BYTES = 192000
POLL_SECONDS = 5
PROMPT = "蓝天白云，请确认是我"
READ_SECONDS = 45
END_QUIET_FRAMES = 36  # 720 ms at the board's 20 ms PCM frame size.
_LOG = logging.getLogger(__name__)
_PROMPT_TEXT = re.compile(r"蓝天白云请?确认(?:一下)?是我[啊呀哦]?")
_CHINESE = str.maketrans("藍雲請確認", "蓝云请确认")


@dataclass
class Capture:
    generation: int
    start: float = float("inf")
    last_end: int | None = None
    invalid: bool = False
    done: asyncio.Event = field(default_factory=asyncio.Event)
    speech: SpeechWindow = field(default_factory=SpeechWindow)
    takes: deque = field(default_factory=lambda: deque(maxlen=2))
    silence: int = 0
    noise_floor: float = 160
    discarding: bool = False

    def add(self, conn, pcm):
        raw = self.speech.pcm
        if not raw and not self.discarding:
            self.speech.add(conn, pcm)
            if raw:
                lead = np.frombuffer(raw, dtype="<i2", count=LEADING_QUIET_FRAMES * FRAME_BYTES // 2)
                levels = np.sqrt(np.mean(lead.astype(np.float32).reshape(LEADING_QUIET_FRAMES, -1) ** 2, axis=1))
                self.noise_floor = max(160, float(np.median(levels)) * 3.2)
            return

        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32)
        loud = np.sqrt(np.mean(samples * samples)) > self.noise_floor
        self.silence = 0 if loud else self.silence + 1
        if self.discarding:
            self.speech.leading_frames.append(pcm)
        else:
            raw.extend(pcm)

        if self.silence == END_QUIET_FRAMES:
            if not self.discarding:
                self.takes.append(bytes(raw))
                self.done.set()
                self.speech.leading_frames.extend(
                    bytes(raw[i:i + FRAME_BYTES])
                    for i in range(len(raw) - END_QUIET_FRAMES * FRAME_BYTES, len(raw), FRAME_BYTES)
                )
                raw.clear()
            self.discarding = False
            self.silence = 0
            conn.reset_audio_states()
        elif len(raw) >= CAPTURE_BYTES:
            raw.clear()
            self.discarding = True

    def clear(self):
        self.speech.clear()
        self.takes.clear()


def _settings(conn):
    if not getattr(conn, "monitor_protected", False) or getattr(conn, "need_bind", True):
        return None
    revision = getattr(conn, "device_credential_revision", "")
    mac = getattr(conn, "device_id", "")
    peer = getattr(getattr(conn, "websocket", None), "remote_address", None)
    manager = conn.config.get("manager-api", {})
    base = manager.get("url", "").rstrip("/")
    try:
        origin = urlsplit(base)
    except ValueError:
        return None
    if (not re.fullmatch(r"[0-9a-f]{64}", revision or "")
            or not re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}", mac or "")
            or not peer or peer[0] not in {"127.0.0.1", "::1"}
            or origin.scheme != "http" or origin.hostname != "127.0.0.1"
            or origin.username or origin.password or origin.query or origin.fragment
            or not manager.get("secret")):
        return None
    return base + "/config/s31-initialization/" + mac, {
        "Authorization": "Bearer " + manager["secret"], "Device-Revision": revision,
    }


def _current(conn, generation):
    return (not conn.stop_event.is_set() and conn.audio_input_generation == generation
            and getattr(conn, "dialogue_input_phase", "listening") == "listening"
            and not conn.client_is_speaking)


def _quiet(conn, generation):
    return (_current(conn, generation) and not getattr(conn, "client_have_voice", False)
            and not getattr(getattr(conn, "recognition_dispatcher", None), "active", None)
            and not getattr(getattr(conn, "recognized_turn_dispatcher", None), "active", None))


def _prompt_result(text):
    if isinstance(text, dict):
        status = text.get("_asrStatus")
        if status:
            return "recognizer-busy" if status == "BUSY" else "recognizer-unavailable"
        if text.get("event") in {"Noise", "Music", "BGM"}:
            return "non-speech"
        text = text.get("content")
    if not isinstance(text, str):
        return "recognizer-unavailable"
    spoken = re.sub(r"[\W_]", "", text.translate(_CHINESE))
    if not spoken:
        return "empty-transcript"
    return "matched" if _PROMPT_TEXT.fullmatch(spoken) else "other-utterance"


async def _heard_prompt(conn, pcm):
    from core.providers.asr.base import ASRProviderBase

    frames = [pcm]
    audio = ASRProviderBase.AudioArtifacts(pcm_frames=frames, pcm_bytes=pcm, file_path=None, temp_path=None)
    text, _ = await conn.asr.speech_to_text(frames, conn.session_id, audio)
    return _prompt_result(text)


async def _read_sample(conn, capture, *, hear_prompt=_heard_prompt):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + READ_SECONDS
    failure = "read_not_heard"
    while loop.time() < deadline:
        try:
            await asyncio.wait_for(capture.done.wait(), max(0, deadline - loop.time()))
        except asyncio.TimeoutError:
            _LOG.info("S31 initialization read window expired")
            break
        if capture.invalid or not _current(conn, capture.generation):
            return None, "read_interrupted"
        take = capture.takes.popleft()
        if not capture.takes:
            capture.done.clear()
        sample = usable_sample(take, len(take))
        reason = "unusable-sample"
        if sample is not None and len(sample) <= SAMPLE_BYTES:
            recognition_deadline = min(deadline, loop.time() + 7)
            for attempt in range(2):
                try:
                    reason = await asyncio.wait_for(hear_prompt(conn, sample),
                                                    max(0, recognition_deadline - loop.time()))
                except asyncio.TimeoutError:
                    reason = "recognizer-timeout"
                if capture.invalid or not _current(conn, capture.generation):
                    return None, "read_interrupted"
                if reason != "recognizer-busy" or attempt == 1:
                    break
                await asyncio.sleep(.15)
            if reason == "matched":
                # Enrollment embeds the same speech segment that passed the read check.
                return sample, None
            if reason == "other-utterance":
                failure = "read_prompt_unmatched"
            elif failure != "read_prompt_unmatched" and reason in {
                "recognizer-busy", "recognizer-unavailable", "recognizer-timeout",
            }:
                failure = "read_service_unavailable"
        _LOG.info("S31 initialization is still waiting for the displayed sentence (%s, qualified_ms=%d)",
                  reason, len(sample) // 32 if sample is not None else 0)
    return None, failure


async def capture_audio(conn, frame):
    capture = getattr(conn, "s31_initialization_capture", None)
    if capture is None:
        if (frame is None or frame.sample_end is None
                or not getattr(conn, "monitor_protected", False)
                or getattr(conn, "s31_initialization_task", None) is not None):
            return False
        now = time.monotonic()
        if now < getattr(conn, "s31_initialization_poll_after", 0) or not _quiet(conn, frame.generation):
            return False
        settings = _settings(conn)
        if settings is None:
            return False
        conn.s31_initialization_poll_after = now + POLL_SECONDS
        conn.s31_initialization_task = asyncio.create_task(_check(conn, frame.generation, *settings))
        return False

    if not _current(conn, capture.generation):
        capture.invalid = True
        capture.done.set()
        return False
    if capture.invalid:
        return True
    if frame is None or frame.acquired_at is None or frame.acquired_at < capture.start:
        return True
    if (frame.generation != capture.generation or frame.sample_end is None or len(frame.pcm) != FRAME_BYTES
            or getattr(getattr(frame, "playback", None), "client_is_speaking", False)
            or (capture.last_end is not None and frame.sample_end != capture.last_end + FRAME_BYTES // 2)):
        capture.invalid = True
        capture.done.set()
        return True
    capture.last_end = frame.sample_end
    capture.add(conn, frame.pcm)
    return True


async def _check(conn, generation, base, headers):
    attempt = None
    capture = None
    screen = None
    accepted = False
    failure = "read_interrupted"
    async with httpx.AsyncClient(timeout=httpx.Timeout(14, connect=1), trust_env=False,
                                  follow_redirects=False) as client:
        try:
            response = await client.post(base + "/claim", headers=headers, timeout=3)
            if response.status_code == 204:
                return
            response.raise_for_status()
            claim = response.json()
            attempt = claim.get("attempt")
            if not isinstance(attempt, str) or not re.fullmatch(r"[0-9a-f]{32}", attempt):
                attempt = None
                return
            headers = {**headers, "Setup-Attempt": attempt}
            if not _quiet(conn, generation) or type(getattr(conn, "asr", None)).__module__ != "core.providers.asr.fun_local":
                return

            capture = Capture(generation)
            conn.s31_initialization_capture = capture
            screen = SetupScreen(conn)
            from core.handle.petHandle import valid_pet_name

            name = claim.get("petName")
            has_name = valid_pet_name(name)
            title = f"{name} · 声纹验证" if has_name else "验证主人声纹"
            failure = "display_unavailable"
            reply = await screen.present(title, PROMPT, (READ_SECONDS + 8) * 1000)
            if reply is None or capture.invalid or not _current(conn, generation):
                return
            conn.reset_audio_states()
            capture.start = time.perf_counter()
            if has_name:
                reply = {**reply, "petName": name}
            response = await client.post(base + "/ready", headers=headers, json=reply, timeout=4)
            if response.status_code != 204:
                return
            if has_name:
                _LOG.info("S31 initialization pet-name card acknowledged")
            sample, failure = await _read_sample(conn, capture)
            if sample is None:
                return
            failure = "voice_unavailable"
            response = await client.post(base + "/voice",
                                         headers={**headers, "Content-Type": "application/octet-stream"},
                                         content=sample)
            accepted = response.status_code == 204
        except (httpx.HTTPError, asyncio.TimeoutError, ValueError, TypeError, AttributeError):
            pass
        finally:
            if capture is not None:
                capture.clear()
            try:
                if screen is not None:
                    await screen.clear()
            finally:
                if getattr(conn, "s31_initialization_capture", None) is capture:
                    conn.s31_initialization_capture = None
                    if capture is not None and _current(conn, generation):
                        conn.reset_audio_states()
                conn.s31_initialization_task = None
            if attempt and not accepted:
                try:
                    await client.post(base + "/cancel", headers=headers, json={"reason": failure}, timeout=2)
                except httpx.HTTPError:
                    pass
