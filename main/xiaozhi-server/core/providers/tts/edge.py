from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
from concurrent.futures import CancelledError
from contextlib import aclosing
import os
import shutil
import threading
import time
import uuid
import aiohttp
import edge_tts
import requests
from datetime import datetime
from config.logger import setup_logging
from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import SentenceType
from core.providers.tts.edge_audio import PreparedDecoder, decode_mp3, take_reference_request, trim_unit_edges, write_reference
from core.providers.tts.edge_transport import EdgePreconnect, EdgeSpeechSocket, EdgeWebsocketPreconnect
from core.utils import child_safety
from core.utils.device_diagnostics import diagnostic
from core.utils.fast_stop import capture_epoch
from core.utils.opus_encoder_utils import OpusEncoderUtils
from core.utils.role_config_sync import newer_version, voice_selection, voice_selection_request
from core.utils.util import ffmpeg_path_override
from core.utils.tts import MarkdownCleaner


logger = setup_logging()
S31 = S31_DEVICE_MAC


class TTSProvider(TTSProviderBase):
    keeps_s31_reviewed_sentences = True

    TTS_PARAM_CONFIG = [
        ("ttsVolume", "volume", 0, 100, 50, int),
        ("ttsRate", "speech_rate", -100, 100, 0, int),
        ("ttsPitch", "pitch_rate", -100, 100, 0, int),
    ]

    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.default_voice = config.get("voice")
        self.voice = config.get("private_voice") or self.default_voice
        self._manager = requests.Session()
        self._manager.trust_env = False
        self._voice_turn = None
        self._voice_turn_ready = True
        self._stream_lock = threading.Lock()
        self._active_stream = None
        self._stream_codec = None
        self._preconnect_enabled = config.get("preconnect", True) is not False
        self._websocket_warmup = config.get("preconnect_websocket", True) is not False
        self._preconnect_epoch = None
        self._preconnect = None
        self._first_spare = None
        self._continuation_preconnect = None
        self._first_audio_cache = {}
        self._prepared_decoder = PreparedDecoder()
        self._decoder_path = None
        self._retained_speech = None
        self._preconnect_at = 0
        self._wake_preconnect_pending = False
        self.audio_file_type = config.get("format", "mp3")

        volume = config.get("volume", "50")
        self.volume = int(volume) if volume else 50

        speech_rate = config.get("rate", "0")
        self.speech_rate = int(speech_rate) if speech_rate else 0

        pitch_rate = config.get("pitch", "0")
        self.pitch_rate = int(pitch_rate) if pitch_rate else 0

        # 应用百分比调整
        self._apply_percentage_params(config)

        self.edge_rate = f"{self.speech_rate:+}%"
        self.edge_volume = f"{self.volume:+}%"
        self.edge_pitch = f"{self.pitch_rate:+}Hz"

    def generate_filename(self, extension=".mp3"):
        return os.path.join(
            self.output_file,
            f"tts-{datetime.now().date()}@{uuid.uuid4().hex}{extension}",
        )

    def begin_speech_turn(self, sentence):
        if sentence is None or self._voice_turn == sentence:
            return
        self._voice_turn = sentence
        self._voice_turn_ready = True
        if not getattr(self.conn, "read_config_from_api", False) or getattr(self.conn, "need_bind", False):
            return

        try:
            url, request = voice_selection_request(self.conn)
            with self._manager.get(
                url,
                **request,
                timeout=(0.4, 0.6),
                allow_redirects=False,
            ) as response:
                selection = voice_selection(response)
            model = selection.get("modelId")
            receipt = getattr(self.conn, "_device_role_config", None)
            default_model = model is None and isinstance(receipt, dict) and receipt.get("ttsId") is None
            if not default_model and model != self.conn.config["selected_module"]["TTS"]:
                raise ValueError("EdgeTTS selection no longer belongs to this provider")
            if newer_version(self.conn, selection) is not None and selection.get("voiceOnly") is not True:
                return
            voice = selection.get("voice") or self.default_voice
            if not isinstance(voice, str) or not voice.strip():
                raise ValueError("EdgeTTS has no effective voice selection")
            self.voice = voice
        except (requests.RequestException, KeyError, TypeError, ValueError):
            self._voice_turn_ready = False
            diagnostic(self.conn, "fault", "TTS_VOICE_SELECTION_FAILED")

    def _stream_target(self):
        return (self.delete_audio_file and self.audio_file_type == "mp3"
                and str(getattr(self.conn, "device_id", "")).lower() == S31
                and getattr(self.conn, "voice_frame_ms", None) == 20)

    def preconnect_on_wake(self):
        if self._stream_target():
            from core.utils.child_safety import prepare_review_settings
            prepare_review_settings(self.conn)
            diagnostic(self.conn, 'latency_wake')
            self._prepare_decoder()
            self._wake_preconnect_pending = True
            self.preconnect_http(refresh=True)
            from core.utils.s31_local_dialogue import prefill_for_wake
            prefill_for_wake(self.conn)

    def _voice_key(self, voice):
        return (voice, self.edge_rate, self.edge_volume, self.edge_pitch)

    def _prepare_decoder(self):
        if self._decoder_path is None:
            with ffmpeg_path_override():
                self._decoder_path = shutil.which("ffmpeg")
        if self._decoder_path:
            self._prepared_decoder.prepare(self._decoder_path, self.conn.sample_rate)

    def prewarm_owner_reply(self):
        """Warm the transport during the board greeting without synthesizing a placeholder."""
        if self._stream_target():
            from core.utils.child_safety import prepare_review_settings
            prepare_review_settings(self.conn)
            self._prepare_decoder()
            from core.utils.s31_local_dialogue import prefill_for_wake
            prefill_for_wake(self.conn)
            self.preconnect_http(refresh=True)

    def _take_warm_speech(self, key):
        retained = self._retained_speech
        if retained and retained[0] == key and not retained[1].socket.closed:
            self._retained_speech = None
            retained[2].cancel()
            return retained[1]
        return None

    async def _retain_speech(self, key, link):
        # Only a fully drained, request-identified turn is eligible for reuse.
        try:
            await asyncio.wait_for(link.configure(), .3)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
            await link.close()
            return
        if self.conn.stop_event.is_set():
            await link.close()
            return
        old = self._retained_speech
        if old:
            old[2].cancel()
            asyncio.create_task(old[1].close())

        def expire():
            if self._retained_speech and self._retained_speech[1] is link:
                self._retained_speech = None
                asyncio.create_task(link.close())
        self._retained_speech = key, link, asyncio.get_running_loop().call_later(65, expire), time.monotonic()

    def refresh_wake_preconnect(self):
        if self._wake_preconnect_pending:
            self.preconnect_http(refresh=True)
            self._wake_preconnect_pending = False

    def preconnect_http(self, *, refresh=False):
        """Retain a recent wake socket across the first listen.start/utterance boundary."""
        if not self._stream_target():
            return
        epoch = capture_epoch(self.conn)
        now = time.monotonic()
        from core.utils.owner_interruption import wake_flow_supported
        if self._preconnect_enabled and self._websocket_warmup and wake_flow_supported(self.conn):
            spare = self._first_spare
            if spare is None or spare[1].done() or refresh and now - spare[2] > 12:
                if spare:
                    spare[1].cancel()
                transport = EdgeWebsocketPreconnect()
                self._first_spare = transport, asyncio.create_task(transport.prepare(55)), now
        if (wake_flow_supported(self.conn) and self._preconnect is not None
                and not self._preconnect[1].done() and (not refresh or now - self._preconnect_at <= 12)):
            self._preconnect_epoch = epoch
            return
        if (self._wake_preconnect_pending and self._preconnect is not None
                and not self._preconnect[1].done() and now - self._preconnect_at < 6):
            self._preconnect_epoch = epoch
            return
        if (self._preconnect_epoch == epoch and not refresh
                and (self._preconnect is not None and not self._preconnect[1].done()
                     or now - self._preconnect_at < 3)):
            return
        self._preconnect_epoch = epoch
        previous, self._preconnect = self._preconnect, None
        if previous:
            previous[1].cancel()
        if self._preconnect_enabled:
            transport = EdgeWebsocketPreconnect() if self._websocket_warmup else EdgePreconnect()
            self._preconnect_at = now
            hold = 55 if wake_flow_supported(self.conn) else 18 if self._wake_preconnect_pending else 8
            def ready(mode):
                if self._preconnect and self._preconnect[0] is transport:
                    self.conn.logger.bind(tag=__name__).info(
                        "S31_TTS_WARM_READY connection={} mode={} elapsedMs={}",
                        self.conn.session_id, mode, round((time.monotonic() - now) * 1000))
            transport.on_ready = ready
            self._preconnect = transport, asyncio.create_task(transport.prepare(hold))

    def prewarm_reviewed_reply(self):
        # A long policy/model wait can outlive the socket opened at capture.
        # Refresh only after it has closed, without sending any reply text.
        if self._stream_target():
            self._prepare_decoder()
        if self._stream_target():
            self.preconnect_http(refresh=True)

    def _take_preconnect(self):
        self._wake_preconnect_pending = False
        warming, self._preconnect = self._preconnect, None
        if warming is None:
            return None
        transport, task = warming
        connector = transport.take()
        self.conn.logger.bind(tag=__name__).info("S31_TTS_WARM_TAKE connection={} available={}",
                                                self.conn.session_id, connector is not None)
        task.cancel()
        return connector

    def _discard_continuation_preconnect(self, sentence=None):
        pending = self._continuation_preconnect
        if pending is not None and (sentence is None or pending[0] == sentence):
            self._continuation_preconnect = None
            pending[2].cancel()

    def _take_continuation_preconnect(self, sentence):
        pending, self._continuation_preconnect = self._continuation_preconnect, None
        if pending is None:
            return None
        owner, transport, task = pending
        connector = transport.take() if owner == sentence else None
        task.cancel()
        return connector

    def _preconnect_continuation(self, sentence):
        if not self._preconnect_enabled:
            return
        self._discard_continuation_preconnect()
        transport = EdgeWebsocketPreconnect() if self._websocket_warmup else EdgePreconnect()
        self._continuation_preconnect = sentence, transport, asyncio.create_task(transport.prepare(8))

    def _take_ready_spare(self, sentence):
        # Claim only a second socket already opened for this conversation.
        spare = self._first_spare
        if spare and spare[0].ready is not None and not spare[0].ready.socket.closed:
            link = spare[0].take()
            self._first_spare = None
            spare[1].cancel()
            return link
        for pending, take in ((self._preconnect, self._take_preconnect),
                              (self._continuation_preconnect, lambda: self._take_continuation_preconnect(sentence))):
            if not pending:
                continue
            if len(pending) == 3 and pending[0] != sentence:
                continue
            link = getattr(pending[-2], 'ready', None)
            if isinstance(link, EdgeSpeechSocket) and not link.socket.closed:
                return take()
        return None

    async def _socket_audio(self, primary, text, voice, sentence, current, first, keep):
        """One approved first unit, one winning MP3 stream and one Opus timeline."""
        attempts = {}
        retiring = {}
        winner = None
        drained = False
        def start(link):
            stream = link.audio(self._communicate(text, voice))
            job = asyncio.create_task(anext(stream))
            attempts[job] = (link, stream)
            return job

        try:
            if not current():
                return
            initial = start(primary)
            pending = {initial}
            if first and keep and len(text) <= 96:
                ready, _ = await asyncio.wait(pending, timeout=.45)
                if (not ready or initial.cancelled() or initial.exception() is not None) and current():
                    spare = self._take_ready_spare(sentence)
                    if spare is not None:
                        pending.add(start(spare))
                        diagnostic(self.conn, 'mark', 'first_synthesis_spare', sentence)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for job in sorted(done, key=lambda entry: entry is not initial):
                    try:
                        chunk = job.result()
                    except (StopAsyncIteration, aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError):
                        if first and keep and len(text) <= 96 and len(attempts) == 1 and current():
                            spare = self._take_ready_spare(sentence)
                            if spare is not None:
                                pending.add(start(spare))
                                diagnostic(self.conn, 'mark', 'first_synthesis_spare', sentence)
                        continue
                    winner, stream = attempts[job]
                    for other, (link, _) in attempts.items():
                        if other is not job:
                            other.cancel()
                            retiring[link] = asyncio.create_task(link.close())
                    if not current():
                        return
                    if winner is not primary:
                        diagnostic(self.conn, 'mark', 'first_synthesis_spare_won', sentence)
                    source = 'hotvoice' if winner.turns else 'websocket'
                    yield chunk, source
                    async for chunk in stream:
                        if not current():
                            return
                        yield chunk, source
                    drained = True
                    return
            raise ValueError('No Edge socket supplied a first audio frame')
        finally:
            for job in attempts:
                if not job.done():
                    job.cancel()
            if attempts:
                await asyncio.gather(*attempts, return_exceptions=True)
            for link, stream in attempts.values():
                try:
                    await stream.aclose()
                finally:
                    if (link is winner and drained and keep and current() and link.turns < 8
                            and not link.socket.closed):
                        await self._retain_speech(self._voice_key(voice), link)
                    elif link in retiring:
                        await retiring[link]
                    else:
                        await link.close()
            if not attempts:
                await primary.close()

    def _bind_audio_scope(self, sentence, scope):
        conn = self.conn
        if (conn.sentence_id != sentence or conn.client_abort or conn.stop_event.is_set()
                or child_safety.snapshot(conn) != scope):
            return False
        if child_safety.required(conn):
            fence = getattr(conn, "formal_audio_fence", None)
            if fence and fence[0] == sentence and fence[1] != scope:
                return False
            conn.formal_audio_fence = (sentence, scope)
        return True

    def to_tts_stream(self, text, opus_handler=None, *, review_snapshot=None):
        sentence = getattr(self, "current_sentence_id", None)
        if review_snapshot is not None and not self._bind_audio_scope(sentence, review_snapshot):
            return
        self.begin_speech_turn(sentence)
        if not self._voice_turn_ready:
            return
        if opus_handler is None:
            return super().to_tts_stream(text, opus_handler)

        voice = self.voice
        conn = self.conn
        turn = getattr(getattr(conn, "diagnostics", None), "turn", None)
        arithmetic = getattr(conn, 'approved_arithmetic_audio', None)
        reviewed_arithmetic = (review_snapshot is not None and arithmetic == (sentence, text, review_snapshot))
        if (sentence and self._stream_target()
                and isinstance(turn, dict) and turn.get("sentence") == sentence
                and (turn.get("replyKind") == "MODEL" or reviewed_arithmetic)):
            with ffmpeg_path_override():
                decoder = shutil.which("ffmpeg")
            if decoder and self._stream_turn(text, voice, sentence, decoder, opus_handler,
                                             review_snapshot=review_snapshot):
                return

        if review_snapshot is not None and not self._bind_audio_scope(sentence, review_snapshot):
            return
        reported = False

        def report_audio(packet):
            nonlocal reported
            if packet and not reported:
                diagnostic(self.conn, "audio_source", sentence, "CLOUD_TTS", voice)
                reported = True
            opus_handler(packet)

        return super().to_tts_stream(text, report_audio)

    def _stream_turn(self, text, voice, sentence, decoder, opus_handler, *, review_snapshot=None):
        conn = self.conn
        scope = child_safety.snapshot(conn) if review_snapshot is None else review_snapshot
        cancelled = threading.Event()
        started = threading.Event()

        def current():
            return (not cancelled.is_set() and not conn.stop_event.is_set()
                    and not conn.client_abort and conn.sentence_id == sentence
                    and child_safety.snapshot(conn) == scope)

        spoken = MarkdownCleaner.clean_markdown(text)
        if self._correct_words_pattern:
            spoken = self._correct_words_pattern.sub(lambda m: self.correct_words[m.group(0)], spoken)
        if not spoken.strip():
            return True

        def emit(packet):
            if not current():
                return
            if not started.is_set():
                diagnostic(conn, "mark", "private_packet_ready", sentence)
                diagnostic(conn, "audio_source", sentence, "CLOUD_TTS", voice)
                self.tts_audio_queue.put((SentenceType.FIRST, None, text, sentence))
                started.set()
            if opus_handler == self.handle_opus:
                self.tts_audio_queue.put((SentenceType.MIDDLE, packet, None, sentence))
            else:
                opus_handler(packet)

        with self._stream_lock:
            if not current() or not self._bind_audio_scope(sentence, scope):
                return True
            diagnostic(conn, "mark", "tts_start", sentence)
            future = asyncio.run_coroutine_threadsafe(
                self._synthesize_stream(spoken, voice, decoder, current, emit, sentence), conn.loop,
            )
            active = self._active_stream = sentence, cancelled, future
        try:
            future.result()
            return started.is_set() or not current()
        except CancelledError:
            return True
        except Exception as error:
            if not current():
                return True
            if started.is_set():
                raise  # Never replay already queued words after a partial response.
            logger.bind(tag=__name__).warning("Edge stream unavailable before playback: {}", type(error).__name__)
            return False
        finally:
            cancelled.set()
            with self._stream_lock:
                if self._active_stream is active:
                    self._active_stream = None

    async def _synthesize_stream(self, text, voice, decoder, current, emit, sentence):
        conn = self.conn
        codec_scope = (sentence, conn.sample_rate)
        first_unit = self._stream_codec is None or self._stream_codec[0] != codec_scope
        if first_unit:
            # Preserve encoder state across units from one reply. Give a new
            # reply its own encoder even if the cancelled worker is draining.
            self._stream_codec = codec_scope, OpusEncoderUtils(conn.sample_rate, 1, 20)
        encoder = self._stream_codec[1]
        pcm_bytes = 0
        carry = b""

        async def audio():
            connector = None
            key = self._voice_key(voice)
            hot_voice = (getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_question_cue_v1') is True
            if current() and len(text) <= 256:
                retained = self._retained_speech
                prepared = getattr(self._preconnect[0], 'ready', None) if first_unit and self._preconnect else None
                if (hot_voice and isinstance(prepared, EdgeSpeechSocket) and not prepared.socket.closed
                        and (not retained or time.monotonic() - retained[3] > 5)):
                    connector = self._take_preconnect()
                if connector is None and hot_voice:
                    connector = self._take_warm_speech(key)
            if connector is None and current() and len(text) <= 256:
                pending = self._preconnect if first_unit else self._continuation_preconnect
                if pending:
                    transport, job = pending[-2:]
                    if not job.done() and not transport.ready_event.is_set():
                        try:
                            await asyncio.wait_for(transport.ready_event.wait(), .25)
                        except asyncio.TimeoutError:
                            pass
                connector = (self._take_preconnect() if first_unit
                             else self._take_continuation_preconnect(sentence))
            if connector is None and first_unit and current() and len(text) <= 96:
                connector = self._take_ready_spare(sentence)
            # A whole paragraph gives the next approved part time to connect
            # while this part plays. The socket carries no unreviewed text.
            if current() and (first_unit or len(text) >= 72) and getattr(conn, 's31_quality_session', False):
                self._preconnect_continuation(sentence)
            started = time.monotonic()
            report_first = True

            def mark_first(transport):
                nonlocal report_first
                if report_first:
                    if first_unit and current():
                        diagnostic(conn, "mark", "first_unit_fresh_mp3", sentence)
                    logger.bind(tag=__name__).info(
                        "{} session={} sentence={} transport={} elapsedMs={}",
                        "edge_first_mp3" if first_unit else "edge_continuation_mp3",
                        getattr(conn, "session_id", ""), sentence, transport,
                        round((time.monotonic() - started) * 1000),
                    )
                    report_first = False

            if isinstance(connector, EdgeSpeechSocket):
                received_audio = False
                try:
                    async with aclosing(self._socket_audio(connector, text, voice, sentence, current,
                                                           first_unit, hot_voice)) as stream:
                        async for chunk, source in stream:
                            if not current():
                                return
                            received_audio = True
                            mark_first(source)
                            yield chunk
                    return
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                    if received_audio:
                        raise
                    if not current():
                        return
                connector = None

            try:
                request = (self._communicate(text, voice, connector=connector) if connector is not None
                           else self._communicate(text, voice))
                async with aclosing(request.stream()) as stream:
                    async for chunk in stream:
                        if not current():
                            return
                        if chunk["type"] == "audio" and chunk["data"]:
                            mark_first("cold" if connector is None else
                                       "reused" if connector.reused_for_speech else "reopened")
                            yield chunk["data"]
            finally:
                if connector is not None and not connector.closed:
                    await connector.close()

        async def first_audio():
            # Only completely received first units can be replayed. The caller
            # has already granted this exact text under this turn's policy.
            cacheable = first_unit and len(text) <= 96 and getattr(conn, 's31_quality_session', False)
            key = self._voice_key(voice), text
            cache = self._first_audio_cache
            cached = cache.pop(key, None) if cacheable else None
            if cached is not None:
                cache[key] = cached
                if current():
                    diagnostic(conn, "mark", "first_unit_cached_mp3", sentence)
                    logger.bind(tag=__name__).info("S31_TTS_FIRST_UNIT_REUSED bytes={}", len(cached))
                    self._preconnect_continuation(sentence)
                    yield cached
                return
            collected = bytearray() if cacheable else None
            async with aclosing(audio()) as stream:
                async for chunk in stream:
                    if collected is not None:
                        if len(collected) + len(chunk) <= 98304:
                            collected.extend(chunk)
                        else:
                            collected = None
                    yield chunk
            if collected and current():
                cache[key] = bytes(collected)
                if len(cache) > 16:
                    del cache[next(iter(cache))]

        natural = getattr(conn, 's31_quality_session', False)
        reference = take_reference_request(sentence) if first_unit and natural else None
        reference_pcm = bytearray()
        prepared = self._prepared_decoder.take(decoder, conn.sample_rate)
        if prepared is not None and first_unit and current():
            diagnostic(conn, "mark", "prepared_decoder_claimed", sentence)
        async with (aclosing(first_audio()) as mp3,
                    aclosing(decode_mp3(mp3, decoder, conn.sample_rate, prepared)) as decoded,
                    aclosing(trim_unit_edges(decoded, conn.sample_rate, natural)) as joined):
            async for chunk in joined:
                if not current():
                    return
                pcm = carry + chunk
                length = len(pcm) & ~1
                carry = pcm[length:]
                if length:
                    if reference and len(reference_pcm) < conn.sample_rate * 12:
                        reference_pcm.extend(pcm[:min(length, conn.sample_rate * 12 - len(reference_pcm))])
                    if not pcm_bytes:
                        diagnostic(conn, "mark", "edge_decoded_pcm", sentence)
                    pcm_bytes += length
                    if first_unit and natural and pcm_bytes - length < conn.sample_rate * 2 // 50:
                        # One 20 ms frame can start the audio queue immediately, even if the
                        # shared executor is busy with recognition. The rest stays off-loop.
                        needed = conn.sample_rate * 2 // 50 - (pcm_bytes-length)
                        head = min(length, needed)
                        encoder.encode_pcm_to_opus_stream(pcm[:head], False, emit)
                        if head == needed:
                            self._prepare_decoder()
                        if head < length:
                            await asyncio.to_thread(encoder.encode_pcm_to_opus_stream, pcm[head:length], False, emit)
                    else:
                        await asyncio.to_thread(encoder.encode_pcm_to_opus_stream, pcm[:length], False, emit)
                        if natural and not first_unit and pcm_bytes == length:
                            self._prepare_decoder()
        if current():
            if carry or not pcm_bytes:
                raise ValueError("Edge returned empty or incomplete PCM")
            # The buffered path hands Opus 60 ms blocks. Keep that same unit
            # boundary while sending its constituent 20 ms frames as they fill.
            block_bytes = conn.sample_rate * (20 if natural else 60) // 1000 * 2
            tail = bytes(-pcm_bytes % block_bytes)
            await asyncio.to_thread(encoder.encode_pcm_to_opus_stream, tail, True, emit)
        if reference and reference_pcm:
            await asyncio.to_thread(write_reference, reference, conn.sample_rate, reference_pcm)

    def detach_response(self, sentence):
        loop = getattr(self.conn, 'loop', None)
        if loop is not None and not loop.is_closed():
            loop.call_soon_threadsafe(self._discard_continuation_preconnect, sentence)
        with self._stream_lock:
            active = self._active_stream
            if active and active[0] == sentence:
                active[1].set()
                active[2].cancel()

    async def close(self):
        self.detach_response(self._voice_turn)
        closing = self._prepared_decoder.expire()
        if closing is not None:
            await closing
        self._first_audio_cache.clear()
        retained, self._retained_speech = self._retained_speech, None
        if retained:
            retained[2].cancel()
            await retained[1].close()
        continuation = self._continuation_preconnect
        self._discard_continuation_preconnect()
        if continuation:
            await asyncio.gather(continuation[2], return_exceptions=True)
        warming, self._preconnect = self._preconnect, None
        if warming:
            warming[1].cancel()
            await asyncio.gather(warming[1], return_exceptions=True)
        spare, self._first_spare = self._first_spare, None
        if spare:
            spare[1].cancel()
            await asyncio.gather(spare[1], return_exceptions=True)
        self._manager.close()
        await super().close()

    def _communicate(self, text, voice, connector=None):
        return edge_tts.Communicate(text, voice=voice, rate=self.edge_rate,
                                    volume=self.edge_volume, pitch=self.edge_pitch, connector=connector)

    async def text_to_speak(self, text, output_file):
        try:
            communicate = self._communicate(text, self.voice)
            if output_file:
                # 确保目录存在并创建空文件
                os.makedirs(os.path.dirname(output_file), exist_ok=True)
                with open(output_file, "wb") as f:
                    pass

                # 流式写入音频数据
                with open(output_file, "ab") as f:  # 改为追加模式避免覆盖
                    async for chunk in communicate.stream():
                        if chunk["type"] == "audio":  # 只处理音频数据块
                            f.write(chunk["data"])
            else:
                # 返回音频二进制数据
                audio_bytes = b""
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio_bytes += chunk["data"]
                return audio_bytes
        except Exception as e:
            error_msg = f"Edge TTS请求失败: {e}"
            raise Exception(error_msg)  # 抛出异常，让调用方捕获
