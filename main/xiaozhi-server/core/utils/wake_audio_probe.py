"""Opt-in, local-only capture of one existing pre-wake audio upload.

An operator must enable a private directory in the process environment and
place a short-lived arm.json there. No network API or device tool can arm it.
Normal listening never records, and this observer does not alter PCM or reports.
"""
import asyncio
from collections import deque
import json
import logging
import math
import os
from pathlib import Path
import re
import time
import wave

_MAC = re.compile(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\Z")
_ID = re.compile(r"[0-9a-f]{32}\Z")
_LOGGER = logging.getLogger(__name__)


class WakeAudioProbe:
    MAX_BYTES = 16000 * 2 * 3

    def __init__(self, directory=None, clock=time.time):
        self.directory = Path(directory).resolve() if directory else None
        self.clock = clock
        self._next_poll = 0
        self._arm = None
        self._consumed = deque(maxlen=16)

    def _control(self):
        if self.directory is None:
            return None
        now = self.clock()
        if now >= self._next_poll:
            self._next_poll = now + .25
            self._arm = None
            try:
                path = self.directory / "arm.json"
                if path.stat().st_size > 2048:
                    return None
                body = json.loads(path.read_text(encoding="utf-8"))
                capture_id = body["capture_id"]
                device_id = body["device_id"].lower()
                phrase = body["phrase"]
                start, end = body["armed_at"], body["expires_at"]
                if (not isinstance(capture_id, str) or not _ID.fullmatch(capture_id)
                        or not _MAC.fullmatch(device_id)
                        or not isinstance(phrase, str) or not 1 <= len(phrase) <= 32
                        or not all(type(value) in (int, float) and math.isfinite(value)
                                   for value in (start, end))
                        or not start <= now < end or not 0 < end - start <= 300
                        or capture_id in self._consumed
                        or (self.directory / (capture_id + ".json")).exists()):
                    return None
                self._arm = {"capture_id": capture_id, "device_id": device_id,
                             "phrase": phrase, "expires_at": end}
            except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
                return None
        if self._arm is not None and now < self._arm["expires_at"]:
            return self._arm
        return None

    @staticmethod
    def _matches(conn, arm):
        return (arm is not None and getattr(conn, "read_config_from_api", False)
                and not getattr(conn, "need_bind", False)
                and str(getattr(conn, "device_id", "")).lower() == arm["device_id"])

    @staticmethod
    def _clear(conn):
        if hasattr(conn, "_wake_audio_probe_buffer"):
            del conn._wake_audio_probe_buffer

    def observe(self, conn, pcm):
        if self.directory is None:
            return
        arm = self._control()
        if (not self._matches(conn, arm)
                or getattr(conn, "_wake_audio_probe_normal_listen", False)):
            self._clear(conn)
            return
        if not isinstance(pcm, (bytes, bytearray)) or not pcm or len(pcm) % 2 or len(pcm) > 8192:
            return
        buffer = getattr(conn, "_wake_audio_probe_buffer", None)
        if buffer is None or buffer["id"] != arm["capture_id"]:
            buffer = {"id": arm["capture_id"], "frames": deque(), "size": 0}
            conn._wake_audio_probe_buffer = buffer
        buffer["frames"].append(bytes(pcm))
        buffer["size"] += len(pcm)
        while buffer["size"] > self.MAX_BYTES:
            first = buffer["frames"].popleft()
            excess = buffer["size"] - self.MAX_BYTES
            dropped = min(len(first), excess)
            buffer["size"] -= dropped
            if dropped < len(first):
                buffer["frames"].appendleft(first[dropped:])

    async def boundary(self, conn, state, text=None):
        if self.directory is None:
            return
        buffer = getattr(conn, "_wake_audio_probe_buffer", None)
        conn._wake_audio_probe_normal_listen = True
        self._clear(conn)
        arm = self._control()
        if (state != "detect" or not self._matches(conn, arm)
                or text != arm["phrase"] or arm["capture_id"] in self._consumed):
            return
        pending = getattr(conn, 'wake_audio_probe_task', None)
        if isinstance(pending, asyncio.Task) and not pending.done():
            return  # One bounded diagnostic write per connection.
        self._consumed.append(arm["capture_id"])
        self._arm = None
        pcm = (b"".join(buffer["frames"]) if buffer is not None
               and buffer["id"] == arm["capture_id"] else b"")
        async def write():
            try:
                await asyncio.to_thread(self._write, arm, pcm)
            except OSError:
                _LOGGER.warning("Local wake audio diagnostic could not be written")
        # The socket reader must process the following audio-gap ACK while a
        # diagnostic disk write is still pending. Merely moving I/O to a thread
        # and awaiting it here still stalls that sequential reader.
        conn.wake_audio_probe_task = asyncio.create_task(write())

    def _write(self, arm, pcm):
        result = {"capture_id": arm["capture_id"], "kind": "EXISTING_DEVICE_WAKE_CACHE",
                  "device_id": arm["device_id"], "expected_phrase": arm["phrase"],
                  "sample_rate": 16000, "channels": 1, "sample_width": 2,
                  "pcm_bytes": len(pcm), "duration_ms": len(pcm) * 1000 // 32000,
                  "outcome": "CAPTURED" if pcm else "NO_WAKE_PCM",
                  "diagnostic_network_requests": 0}
        self.directory.mkdir(parents=True, exist_ok=True)
        if pcm:
            with (self.directory / (arm["capture_id"] + ".wav")).open("xb") as target:
                with wave.open(target, "wb") as audio:
                    audio.setnchannels(1)
                    audio.setsampwidth(2)
                    audio.setframerate(16000)
                    audio.writeframes(pcm)
        with (self.directory / (arm["capture_id"] + ".json")).open("x", encoding="utf-8") as target:
            json.dump(result, target, ensure_ascii=False, indent=2)


wake_audio_probe = WakeAudioProbe(os.environ.get("XIAOZHI_WAKE_AUDIO_PROBE_DIR"))
