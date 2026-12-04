"""Deliver approved speech over the device's current sentence and configuration."""
import asyncio
from concurrent.futures import CancelledError
from contextlib import aclosing
import logging
import threading
import time

import aiohttp
import numpy as np
import requests
import soxr

from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import SentenceType
from core.utils import child_safety
from core.utils.device_diagnostics import diagnostic
from core.utils.opus_encoder_utils import OpusEncoderUtils
from core.utils.tts import MarkdownCleaner


class ReviewedPcmProvider(TTSProviderBase):
    accepts_reviewed_units = True
    keeps_s31_reviewed_sentences = True
    retry_provider_error = False

    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.voice_revision = None
        self._session = None
        self._manager = requests.Session()
        self._manager.trust_env = False
        self._turn = None
        self._failed_turn = None
        self._active = None
        self._prepared_audio = None
        self._lock = threading.Lock()
        self._warm = None
        self._warm_at = float("-inf")

    def _client(self):
        return aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(
            total=None, connect=min(5, self.tts_timeout), sock_read=self.tts_timeout),
            cookie_jar=aiohttp.DummyCookieJar(), auto_decompress=False)

    async def open_audio_channels(self, conn):
        self._session = self._client()
        await super().open_audio_channels(conn)
        self.preconnect_on_wake()

    def preconnect_on_wake(self):
        if self._session is None or self._session.closed:
            return
        now=time.monotonic()
        if self._warm is not None and not self._warm.done() or now-self._warm_at<12:
            return
        self._warm_at=now
        self._warm=asyncio.create_task(self._warm_connection())

    async def _warm_connection(self):
        # Establish TLS while the user is speaking. No text or credentials are sent.
        try:
            async with self._session.head(self.api_url, allow_redirects=False, timeout=2):
                pass
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass

    def begin_speech_turn(self, sentence):
        if self._turn == sentence:
            return
        self._turn = sentence
        with self._lock:
            self._prepared_audio = None
        if not getattr(self.conn, "read_config_from_api", False):
            return
        try:
            from core.utils.role_config_sync import newer_version, voice_selection, voice_selection_request
            url, request = voice_selection_request(self.conn)
            with self._manager.get(url, **request,
                    timeout=(0.4, 0.6), allow_redirects=False) as response:
                selection = voice_selection(response)
            if selection.get("modelId") != self.conn.config["selected_module"]["TTS"]:
                raise ValueError("voice selection no longer belongs to this provider")
            if newer_version(self.conn, selection) is not None and selection.get("voiceOnly") is not True:
                return
            voice = selection.get("voice")
            if not isinstance(voice, str) or not voice.strip():
                raise ValueError("pet has no effective voice selection")
            self.voice = voice
            self.voice_revision = selection.get("voiceRevision")
        except (requests.RequestException, ValueError, KeyError):
            # If the parent has switched away from cloud synthesis, an old
            # connection must not send their next reply to the previous cloud.
            self._failed_turn = sentence
            diagnostic(self.conn, "fault", "TTS_VOICE_SELECTION_FAILED")
            return
        if not getattr(self.conn, "s31_quality_session", False):
            return
        scope = child_safety.snapshot(self.conn)
        if self._current(sentence, scope):
            key = self._audio_pipeline_key(sentence, scope, self.voice)
            try:
                pipeline = self._make_audio_pipeline(*key[-3:])
            except (OSError, ValueError, RuntimeError):
                return
            with self._lock:
                if self._current(sentence, scope):
                    self._prepared_audio = key, pipeline

    def _current(self, sentence, scope):
        return (not self.conn.stop_event.is_set() and not self.conn.client_abort
                and self.conn.sentence_id == sentence and child_safety.snapshot(self.conn) == scope)

    def detach_response(self, sentence):
        with self._lock:
            if self._prepared_audio and self._prepared_audio[0][0] == sentence:
                self._prepared_audio = None
            if self._active and self._active[0] == sentence:
                self._active[1].cancel()

    def to_tts_stream(self, text, opus_handler=None, *, review_snapshot=None):
        if self.conn is None or opus_handler is None:
            return super().to_tts_stream(text, opus_handler)
        sentence = getattr(self, "current_sentence_id", None) or self.conn.sentence_id
        scope = child_safety.snapshot(self.conn)
        if not self._current(sentence, scope) or (review_snapshot is not None and review_snapshot != scope):
            return
        self.begin_speech_turn(sentence)
        if self._failed_turn == sentence:
            return
        spoken = str(text)
        if review_snapshot is None:
            spoken = MarkdownCleaner.clean_markdown(spoken)
            if self._correct_words_pattern:
                spoken = self._correct_words_pattern.sub(lambda m: self.correct_words[m.group(0)], spoken)
            if child_safety.required(self.conn):
                approval = child_safety.review_sync(self.conn, spoken)
                if approval.get("allowed") is not True or approval.get("superseded"):
                    return
        if not spoken.strip():
            return
        with self._lock:
            if not self._current(sentence, scope):
                return
            if child_safety.required(self.conn):
                fence = getattr(self.conn, "formal_audio_fence", None)
                if fence and fence[0] == sentence and fence[1] != scope:
                    return
                self.conn.formal_audio_fence = (sentence, scope)
            diagnostic(self.conn, "mark", "tts_start", sentence)
            stream = asyncio.run_coroutine_threadsafe(
                self._synthesize_unit(sentence, scope, self.voice, spoken, text, opus_handler), self.conn.loop)
            self._active = (sentence, stream)
        try:
            stream.result()
        except CancelledError:
            return
        except Exception:
            self._failed_turn = sentence
            raise
        finally:
            with self._lock:
                if self._active == (sentence, stream):
                    self._active = None

    async def _synthesize_unit(self, sentence, scope, voice, spoken, caption, opus_handler):
        if self._play_cached_arithmetic(sentence, scope, voice, spoken, caption, opus_handler):
            return
        receipt = (sentence, caption) == getattr(self.conn, "confirmed_control_receipt", None)
        retry_provider_error = self.retry_provider_error and getattr(self.conn, "s31_quality_session", False)
        # Once any packet has left synthesis, retrying could repeat audible words.
        # A retry only synthesizes the already approved text, never the device action.
        packet_queued = threading.Event()
        for attempt in range(2 if receipt or retry_provider_error else 1):
            try:
                return await self._stream(sentence, scope, voice, spoken, caption, opus_handler, packet_queued)
            except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, asyncio.TimeoutError,
                    TemporarySpeechError) as error:
                retryable = receipt or (retry_provider_error and isinstance(error, TemporarySpeechError))
                if (not retryable or attempt or packet_queued.is_set() or not self._current(sentence, scope)
                        or getattr(self.conn, "confirmed_speaker_volume", None) == 0):
                    raise
                self.conn.logger.bind(tag=__name__).info("Cloud TTS retry before the first packet: {}", type(error).__name__)

    def _play_cached_arithmetic(self, sentence, scope, voice, spoken, caption, opus_handler):
        return False

    def _playback_limiter(self, public_voice, rate):
        return None

    def _audio_pipeline_key(self, sentence, scope, voice):
        return (sentence, scope, self.voice_revision, self.conn.sample_rate,
                getattr(self.conn, "voice_frame_ms", 60), voice)

    def _make_audio_pipeline(self, rate, frame_ms, voice):
        encoder = OpusEncoderUtils(rate, 1, frame_ms)
        source_rate = rate if rate in (8000, 16000, 24000) else 24000
        resampler = soxr.ResampleStream(source_rate, rate, 1, dtype="int16") if source_rate != rate else None
        return source_rate, encoder, resampler, self._playback_limiter(self._public_voice(voice), rate)

    async def _stream(self, sentence, scope, voice, spoken, caption, opus_handler, packet_queued):
        key = self._audio_pipeline_key(sentence, scope, voice)
        with self._lock:
            prepared = self._prepared_audio
            if prepared and prepared[0][0] == sentence:
                self._prepared_audio = None
        if prepared and prepared[0] == key:
            source_rate, encoder, resampler, limiter = prepared[1]
            diagnostic(self.conn, "mark", "tts_prepared_pipeline", sentence)
        else:
            source_rate, encoder, resampler, limiter = self._make_audio_pipeline(*key[-3:])
        payload = self._payload(spoken, voice, "pcm", stream=True, sample_rate=source_rate)
        started = voiced = False
        carry = b""

        def emit(packet):
            nonlocal started
            if not self._current(sentence, scope):
                return
            if not started:
                packet_queued.set()
                self.tts_audio_queue.put((SentenceType.FIRST, None, caption, sentence))
                started = True
            if opus_handler == self.handle_opus:
                self.tts_audio_queue.put((SentenceType.MIDDLE, packet, None, sentence))
            else:
                opus_handler(packet)

        if not self._current(sentence, scope):
            return
        public_voice = self._public_voice(voice)
        diagnostic(self.conn, "audio_source", sentence, "CLOUD_TTS", public_voice)
        logging.getLogger(__name__).info("cloud_speech_request sentence=%s voice=%s revision=%s",
                                        sentence, public_voice or "custom", self.voice_revision)
        async with aclosing(self._pcm_chunks(payload)) as chunks:
            async for chunk, big_endian in chunks:
                if not self._current(sentence, scope):
                    return
                data = carry + chunk
                end = len(data) & ~1
                carry = data[end:]
                if not end:
                    continue
                pcm = data[:end]
                if big_endian:
                    pcm = np.frombuffer(pcm, dtype=">i2").astype("<i2").tobytes()
                if not voiced:
                    samples = np.frombuffer(pcm, dtype="<i2")
                    nonzero = np.flatnonzero(samples)
                    if not nonzero.size:
                        continue
                    pcm = pcm[2 * int(nonzero[0]):]
                    voiced = True
                    diagnostic(self.conn, "mark", "cloud_pcm_start", sentence)
                if resampler:
                    pcm = resampler.resample_chunk(np.frombuffer(pcm, dtype="<i2")).tobytes()
                if limiter:
                    pcm = limiter.process(pcm)
                # Audio queue backpressure and Opus encoding belong off the socket event loop.
                await asyncio.to_thread(encoder.encode_pcm_to_opus_stream, pcm, False, emit)
            if carry or not voiced:
                raise ValueError("Speech synthesis returned empty or truncated PCM")
            tail = resampler.resample_chunk(np.empty(0, dtype=np.int16), last=True).tobytes() if resampler else b""
            if limiter:
                tail = limiter.process(tail, final=True)
            await asyncio.to_thread(encoder.encode_pcm_to_opus_stream, tail, True, emit)
            if not started and self._current(sentence, scope):
                raise ValueError("Speech synthesis produced no playable frame")

    async def close(self):
        with self._lock:
            self._prepared_audio = None
            if self._active:
                self._active[1].cancel()
        if self._warm:
            self._warm.cancel()
            await asyncio.gather(self._warm, return_exceptions=True)
        close_transport = getattr(self, '_close_transport', None)
        if close_transport is not None:
            await close_transport()
        if self._session:
            await self._session.close()
        self._manager.close()
        await super().close()


class TemporarySpeechError(RuntimeError):
    """Upstream speech service temporarily unavailable before playback."""
