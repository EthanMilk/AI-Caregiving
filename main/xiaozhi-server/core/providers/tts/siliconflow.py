from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
from base64 import b64decode
from functools import lru_cache
import json
import os
from pathlib import Path

import numpy as np

from core.providers.tts.reviewed_pcm import ReviewedPcmProvider, TemporarySpeechError
from core.providers.tts.dto.dto import SentenceType
from core.utils.device_diagnostics import diagnostic


@lru_cache(maxsize=1)
def arithmetic_recordings():
    path = Path(__file__).resolve().parents[2] / "resources" / "s31-diana-arithmetic.json"
    try:
        bank = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {}
    return bank if isinstance(bank, dict) and bank.get("schema") == 1 else {}


class S31PlaybackLimiter:
    """Limit loud speech and lower acoustic leakage on the paired S31."""

    DUPLEX_GAIN = 10 ** (-10 / 20)

    def __init__(self, rate):
        self.block_size = rate // 200  # Five milliseconds of look-ahead.
        self.ramp = np.arange(1, self.block_size + 1) / self.block_size
        self.release = 1. - np.exp(-self.block_size / (rate * .12))
        self.pending = np.empty(0, dtype='<i2')
        self.gain = 1.

    def process(self, pcm, final=False):
        data = np.concatenate((self.pending, np.frombuffer(pcm, dtype='<i2')))
        size = self.block_size
        if final:
            frames = (len(data) + size - 1) // size
        else:
            frames = max(0, len(data) // size - 1)
        if not frames:
            self.pending = data
            return b''
        # A following block lets the gain ramp down before a loud syllable.
        # Padding is only used to compute the envelope and is never emitted.
        work = data[:(frames + 1) * size].astype(np.float64)
        if final:
            work = np.pad(work, (0, (frames + 1) * size - len(work)))
        blocks = work.reshape(-1, size)
        peaks = np.max(np.abs(blocks), axis=1)
        rms = np.sqrt(np.mean(blocks * blocks, axis=1))
        targets = np.minimum(1., np.minimum(6000. / np.maximum(peaks, 1.),
                                             1800. / np.maximum(rms, 1.)))
        out = np.empty((frames, size), dtype='<i2')
        for i in range(frames):
            start = min(self.gain, targets[i])
            end = min(targets[i], targets[i + 1], start + (1. - start) * self.release)
            # Apply the additional headroom before Opus so the downlink
            # reference contains the same waveform that reaches the speaker.
            out[i] = np.rint(blocks[i] * (start + (end - start) * self.ramp) * self.DUPLEX_GAIN)
            self.gain = end
        self.pending = data[frames * size:].copy()
        return out.ravel()[:len(data)].tobytes()


class TTSProvider(ReviewedPcmProvider):
    api_url = "https://api.siliconflow.cn/v1/audio/speech"
    TTS_PARAM_CONFIG = [
        ("ttsVolume", "gain", -10, 10, 0, int),
        ("ttsRate", "speed", 0.25, 4, 1, lambda value: round(float(value), 2)),
    ]

    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.model = config["model"]
        self.access_token = os.environ.get("SILICONFLOW_TTS_API_KEY") or config.get("access_token")
        self.default_voice = config.get("voice") or f"{self.model}:claire"
        self.voice = config.get("private_voice") or self.default_voice
        self.audio_file_type = config.get("response_format", "mp3")
        self.speed = float(config.get("speed", 1))
        self.gain = config.get("gain")
        self._apply_percentage_params(config)

    def _payload(self, text, voice, audio_format, **options):
        payload = dict(model=self.model, input=text, voice=voice,
                       response_format=audio_format, speed=self.speed, **options)
        if self.gain is not None:
            payload["gain"] = self.gain
        return payload

    def _request(self, session, payload):
        if not self.access_token:
            raise RuntimeError("SiliconFlow TTS credential is missing")
        return session.post(self.api_url, json=payload, allow_redirects=False,
                            headers={"Authorization": "Bearer " + self.access_token})

    async def text_to_speak(self, text, output_file):
        # Preview/export callers expect one complete encoded file, sometimes on a different loop.
        async with self._client() as session:
            async with self._request(session, self._payload(text, self.voice, self.audio_file_type)) as reply:
                if reply.status != 200:
                    raise RuntimeError(f"SiliconFlow TTS HTTP {reply.status}")
                data = await reply.read()
        if output_file:
            await asyncio.to_thread(Path(output_file).write_bytes, data)
        else:
            return data

    def _play_cached_arithmetic(self, sentence, scope, voice, spoken, caption, opus_handler):
        if (getattr(self.conn, "approved_arithmetic_audio", None) != (sentence, spoken, scope)
                or caption != spoken or opus_handler != self.handle_opus
                or str(getattr(self.conn, "device_id", "")).lower() != S31_DEVICE_MAC
                or self.conn.sample_rate != 24000 or getattr(self.conn, "voice_frame_ms", 60) != 20):
            return False
        from core.utils.direct_interruption import enabled
        if not enabled(self.conn) or not self._current(sentence, scope):
            return False
        bank = arithmetic_recordings()
        metadata = (bank.get("model"), bank.get("voice"), bank.get("speed"), bank.get("gain"))
        if metadata != (self.model, voice, self.speed, self.gain):
            return False
        try:
            clips = bank["entries"][spoken]
            if not isinstance(clips, list) or not 1 <= len(clips) <= 75:
                return False
            packets = [b64decode(clip, validate=True) for clip in clips]
        except (KeyError, TypeError, ValueError):
            return False
        if not all(0 < len(packet) <= 1275 for packet in packets):
            return False
        # These packets already use the S31 limiter. Use the live stream's
        # sentence ID and audio queue so STOP discards the same packets.
        diagnostic(self.conn, "audio_source", sentence, "RECORDING", "diana")
        self.tts_audio_queue.put((SentenceType.FIRST, None, caption, sentence))
        for packet in packets:
            if not self._current(sentence, scope):
                break
            self.tts_audio_queue.put((SentenceType.MIDDLE, packet, None, sentence))
        return True

    def _public_voice(self, voice):
        builtin = voice.removeprefix(f"{self.model}:")
        return builtin if builtin in {"alex", "anna", "bella", "benjamin", "charles", "claire", "david", "diana"} else None

    def _playback_limiter(self, public_voice, rate):
        # The acoustic calibration belongs to this physical unit at its
        # present speaker setting. Do not apply it to other clients or voices.
        if public_voice == 'diana' and str(getattr(self.conn, 'device_id', '')).lower() == S31_DEVICE_MAC:
            from core.utils.direct_interruption import enabled
            if enabled(self.conn):
                return S31PlaybackLimiter(rate)
        return None

    async def _pcm_chunks(self, payload):
        async with self._request(self._session, payload) as reply:
            if reply.status in (408, 502, 503, 504):
                raise TemporarySpeechError(f"SiliconFlow TTS HTTP {reply.status}")
            if reply.status != 200:
                raise RuntimeError(f"SiliconFlow TTS HTTP {reply.status}")
            if reply.content_type not in ("audio/pcm", "audio/raw", "application/octet-stream", "audio/l16"):
                raise ValueError("SiliconFlow did not return PCM")
            async for chunk in reply.content.iter_chunked(8192):
                yield chunk, reply.content_type == "audio/l16"
