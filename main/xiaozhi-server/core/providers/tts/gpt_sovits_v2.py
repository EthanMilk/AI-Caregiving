import requests
import time
import threading
import uuid
from urllib.parse import urlsplit
from core.utils.device_diagnostics import diagnostic
import numpy as np
import soxr
from config.logger import setup_logging
from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO
from core.utils.util import parse_string_to_list
from core.utils.tts import MarkdownCleaner
from core.utils import textUtils

TAG = __name__
logger = setup_logging()


class SynthesisRequest:
    """Register before waiting for HTTP headers; cancel the exact GPU owner."""
    def __init__(self, cancel_url):
        self.cancel_url = cancel_url
        self.request_id = uuid.uuid4().hex
        self.response = None
        self.cancelled = threading.Event()

    def close(self):
        self.cancelled.set()
        if self.cancel_url:
            session = requests.Session()
            session.trust_env = False
            try:
                session.post(self.cancel_url, json={"request_id": self.request_id},
                             timeout=(.3, .5), allow_redirects=False)
            except requests.RequestException:
                pass
            finally:
                session.close()
        if self.response is not None:
            self.response.close()


class TTSProvider(TTSProviderBase):
    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.url = config.get("url")
        self.cancel_url = config.get("cancel_url")
        if self.cancel_url and urlsplit(self.cancel_url)[:2] != urlsplit(self.url)[:2]:
            raise ValueError("cancel_url must use the same GPT-SoVITS origin")
        self._http_sessions = threading.local()
        self._synthesis_lock = threading.Lock()
        self._active_synthesis = None
        self.stable_first_segment = str(config.get("stable_first_segment", False)).lower() in ("true", "1", "yes")
        self.prosody_sentence_streaming = str(config.get("prosody_sentence_streaming", False)).lower() in ("true", "1", "yes")
        self.prosody_group_max_chars = max(32, min(96, int(config.get("prosody_group_max_chars") or 64)))
        self._opening_sentence = None
        self.text_lang = config.get("text_lang", "zh")
        self.ref_audio_path = config.get('ref_audio') if config.get('ref_audio') else config.get("ref_audio_path")
        self.prompt_text = config.get('ref_text') if config.get('ref_text') else config.get("prompt_text")
        self.prompt_lang = config.get("prompt_lang", "zh")

        # 处理空字符串的情况
        top_k = config.get("top_k", "5")
        top_p = config.get("top_p", "1")
        temperature = config.get("temperature", "1")
        batch_threshold = config.get("batch_threshold", "0.75")
        batch_size = config.get("batch_size", "1")
        speed_factor = config.get("speed_factor", "1.0")
        seed = config.get("seed", "-1")
        repetition_penalty = config.get("repetition_penalty", "1.35")

        self.top_k = int(top_k) if top_k else 5
        self.top_p = float(top_p) if top_p else 1
        self.temperature = float(temperature) if temperature else 1
        self.batch_threshold = float(batch_threshold) if batch_threshold else 0.75
        self.batch_size = int(batch_size) if batch_size else 1
        self.speed_factor = float(speed_factor) if speed_factor else 1.0
        self.seed = int(seed) if seed else -1
        self.repetition_penalty = (
            float(repetition_penalty) if repetition_penalty else 1.35
        )

        self.text_split_method = config.get("text_split_method", "cut0")

        self.split_bucket = str(config.get("split_bucket", True)).lower() in (
            "true",
            "1",
            "yes",
        )
        self.return_fragment = str(config.get("return_fragment", False)).lower() in (
            "true",
            "1",
            "yes",
        )

        streaming_mode = str(config.get("streaming_mode", False)).strip().lower()
        streaming_mode = {"false": "0", "no": "0", "": "0", "true": "1", "yes": "1"}.get(
            streaming_mode, streaming_mode
        )
        if streaming_mode not in ("0", "1", "2", "3"):
            raise ValueError("streaming_mode must be 0, 1, 2, or 3")
        self.streaming_mode = int(streaming_mode)
        self.clause_streaming = str(config.get("clause_streaming", False)).lower() in ("true", "1", "yes")
        self.log_latency = str(config.get("log_latency", False)).lower() in ("true", "1", "yes")
        self.preserve_punctuation = str(config.get("preserve_punctuation", False)).lower() in ("true", "1", "yes")
        self.clause_group_min_chars = max(0, min(64, int(config.get("clause_group_min_chars") or 0)))
        if self.clause_streaming and self.streaming_mode in (2, 3):
            self.punctuations = self.first_sentence_punctuations
        self.stream_sample_rate = int(config.get("stream_sample_rate", 32000))
        self.min_chunk_length = int(config.get("min_chunk_length", 32))
        self.overlap_length = int(config.get("overlap_length", 2))
        if min(self.stream_sample_rate, self.min_chunk_length, self.overlap_length) <= 0:
            raise ValueError("Streaming sample rate and chunk lengths must be positive")

        self.parallel_infer = str(config.get("parallel_infer", True)).lower() in (
            "true",
            "1",
            "yes",
        )

        self.aux_ref_audio_paths = parse_string_to_list(
            config.get("aux_ref_audio_paths")
        )
        self.audio_file_type = config.get("format", "wav")

    def _request_payload(self, text):
        return {
            "text": text,
            "text_lang": self.text_lang,
            "ref_audio_path": self.ref_audio_path,
            "aux_ref_audio_paths": self.aux_ref_audio_paths,
            "prompt_text": self.prompt_text,
            "prompt_lang": self.prompt_lang,
            "top_k": self.top_k,
            "top_p": self.top_p,
            "temperature": self.temperature,
            "text_split_method": self.text_split_method,
            "batch_size": self.batch_size,
            "batch_threshold": self.batch_threshold,
            "split_bucket": self.split_bucket,
            "return_fragment": self.return_fragment,
            "speed_factor": self.speed_factor,
            "streaming_mode": self.streaming_mode,
            "seed": self.seed,
            "parallel_infer": self.parallel_infer,
            "repetition_penalty": self.repetition_penalty,
            "min_chunk_length": self.min_chunk_length,
            "overlap_length": self.overlap_length,
        }

    def _stream_payload(self, text, sentence_id):
        payload = self._request_payload(text)
        if self.prosody_sentence_streaming or (self.stable_first_segment and self._opening_sentence != sentence_id):
            # Keep an already grouped semantic sentence together. Legacy mode
            # only does this for the opening; prosody mode keeps later groups
            # together too, rather than splitting their commas inside the API.
            payload["text_split_method"] = "cut0"
        self._opening_sentence = sentence_id
        return payload

    def _normalize_segment_text(self, text):
        if not self.preserve_punctuation:
            return super()._normalize_segment_text(text)
        if not textUtils.get_string_no_punctuation_or_emoji(text):
            return ""
        # Keep sentence endings used for prosody; strip surrounding emoji and
        # quote wrappers without changing words or internal punctuation.
        start, end = 0, len(text)
        while start < end and textUtils.is_punctuation_or_emoji(text[start]):
            start += 1
        endings = "，,。.!！?？；;：:…"
        while end > start and textUtils.is_punctuation_or_emoji(text[end-1]) and text[end-1] not in endings:
            end -= 1
        return text[start:end].strip()

    def _get_segment_text(self):
        if self.prosody_sentence_streaming and self.clause_streaming:
            return self._get_prosodic_group()
        if not self.clause_streaming or not self.clause_group_min_chars:
            return super()._get_segment_text()
        # Preserve a useful fast first clause, rather than speaking “从前,”
        # alone. Thereafter collect nearby clauses
        # into a natural phrase instead of paying model startup for every comma.
        # Nothing sleeps here: the next delta or LAST flushes the remainder.
        remaining = "".join(self.tts_text_buff)[self.processed_chars:]
        minimum = min(9, self.clause_group_min_chars) if self.is_first_sentence else self.clause_group_min_chars
        for index, char in enumerate(remaining):
            # A complete short sentence must not wait for a later cloud delta
            # just to reach the comma-group size. Keep quote dependency checks.
            boundary_minimum = min(12, minimum) if char in "。！？!?\n" else minimum
            if char not in self.punctuations or index + 1 < boundary_minimum:
                continue
            cut = self._quote_safe_cut(remaining, index, self.punctuations)
            if cut < 0:
                continue
            raw = remaining[:cut+1]
            self.processed_chars += len(raw)
            self.is_first_sentence = False
            return self._normalize_segment_text(raw)
        return None

    def _get_prosodic_group(self):
        """Keep normal sentences together; long clauses may start at safe commas."""
        remaining = "".join(self.tts_text_buff)[self.processed_chars:]
        limit = min(36, self.prosody_group_max_chars) if self.is_first_sentence else self.prosody_group_max_chars
        complete = -1
        for index, char in enumerate(remaining):
            if char in "。！？!?\n":
                complete = self._quote_safe_cut(remaining, index, self.punctuations)
                if complete >= 0:
                    break
        cut = complete
        if (complete < 0 and len(remaining) >= limit) or complete >= limit:
            safe_comma = -1
            for index, char in enumerate(remaining[:limit]):
                if char not in "，,；;：:" or index + 1 < 18:
                    continue
                candidate = self._quote_safe_cut(remaining,index,self.punctuations)
                if 0 <= candidate < limit:
                    safe_comma = candidate
            if safe_comma >= 0:
                cut = safe_comma
        if cut < 0:
            return None
        raw = remaining[:cut+1]
        self.processed_chars += len(raw)
        self.is_first_sentence = False
        return self._normalize_segment_text(raw)

    def _current_text_turn(self):
        return (self.conn is not None and not self.conn.stop_event.is_set()
                and not self.conn.client_abort
                and getattr(self, 'current_sentence_id', None) == self.conn.sentence_id)

    def _process_ready_text_stream(self, opus_handler=None):
        if not self.clause_streaming or not (self.clause_group_min_chars or self.prosody_sentence_streaming):
            return super()._process_ready_text_stream(opus_handler)
        # A single model delta can contain several complete phrases. Synthesize
        # ALL already-ready groups; do not wait for another network delta/LAST.
        # A changed generation stops the drain before any next segment is read.
        while self._current_text_turn():
            before = self.processed_chars
            segment = self._get_segment_text()
            if segment:
                self.to_tts_stream(segment, opus_handler=opus_handler)
            if segment is None or self.processed_chars <= before:
                break

    def _process_remaining_text_stream(self, opus_handler=None):
        if self.clause_streaming and (self.clause_group_min_chars or self.prosody_sentence_streaming):
            self._process_ready_text_stream(opus_handler)
            if not self._current_text_turn():
                return False
        return super()._process_remaining_text_stream(opus_handler)

    def _post(self, **kwargs):
        # A session per synthesis worker reuses loopback connections without
        # sharing requests.Session between the preview and speech threads.
        session = getattr(self._http_sessions, "session", None)
        if session is None:
            session = requests.Session()
            session.trust_env = False
            self._http_sessions.session = session
        return session.post(self.url, **kwargs)

    def detach_response(self, sentence_id):
        """Detach just the canceled sentence, before another turn can replace it."""
        with self._synthesis_lock:
            active = self._active_synthesis
            if active is None or active[0] != sentence_id:
                return None
            self._active_synthesis = None
            return active[1]

    async def text_to_speak(self, text, output_file):
        request_json = self._request_payload(text)
        # Cache/preview callers require a complete WAV with a valid frame count.
        if self.streaming_mode in (2, 3):
            request_json["streaming_mode"] = 0
        request_json["media_type"] = self.audio_file_type
        resp = self._post(
            json=request_json, timeout=self.tts_timeout
        )
        if resp.status_code == 200:
            if output_file:
                with open(output_file, "wb") as file:
                    file.write(resp.content)
            else:
                return resp.content
        else:
            error_msg = f"GPT_SoVITS_V2 TTS请求失败: {resp.status_code} - {resp.text}"
            logger.bind(tag=TAG).error(error_msg)
            raise Exception(error_msg)

    def prepare_first_unit(self, sentence, text):
        from core.utils.private_speech import PrivateSpeech
        # Only the current local streaming voice may see an unapproved unit.
        # Any text transformed for pronunciation takes the ordinary reviewed path.
        if (self.streaming_mode not in (2, 3) or not self.conn
                or urlsplit(self.url).hostname not in ('127.0.0.1', '::1', 'localhost')
                or not 2 <= len(text) <= 48 or MarkdownCleaner.clean_markdown(text) != text
                or self._correct_words_pattern and self._correct_words_pattern.search(text)):
            return None
        from queue import Full
        job = PrivateSpeech(self.conn, sentence, text)
        try:
            self.tts_text_queue.put_nowait(TTSMessageDTO(sentence, SentenceType.MIDDLE,
                                                       ContentType.PRIVATE_FIRST, job))
        except Full:
            return None
        return job

    def render_private_first(self, job):
        from core.utils.private_speech import slots
        if not job.current() or job.changed.is_set() and not job.approved:
            return
        reserved = slots.acquire(blocking=False)
        try:
            if reserved or job.wait_for_approval():
                self.to_tts_stream(job.text, self.handle_opus, approval=job)
                if job.approved:
                    self.is_first_sentence = False
        finally:
            if reserved:
                slots.release()

    def to_tts_stream(self, text, opus_handler=None, *, approval=None):
        diagnostic(self.conn, "mark", "tts_start", getattr(self, "current_sentence_id", None))
        if self.streaming_mode not in (2, 3) or self.conn is None or opus_handler is None:
            return super().to_tts_stream(text, opus_handler)

        sentence_id = getattr(self, "current_sentence_id", None)

        def cancelled():
            return (
                self.conn.stop_event.is_set()
                or (approval is not None and (not approval.current() or approval.changed.is_set() and not approval.approved))
                or self.conn.client_abort
                or (sentence_id is not None and sentence_id != self.conn.sentence_id)
            )

        if cancelled():
            return
        started = time.perf_counter()
        original_text = text
        text = MarkdownCleaner.clean_markdown(text)
        if self._correct_words_pattern:
            text = self._correct_words_pattern.sub(lambda m: self.correct_words[m.group(0)], text)
        payload = self._stream_payload(text, sentence_id)
        if approval is not None:
            # v2ProPlus raw streaming accepts a 16-token initial semantic block.
            payload["min_chunk_length"] = min(payload["min_chunk_length"], 16)
        payload["media_type"] = "raw"
        emitted_audio = False
        first_packet_ms = None
        received_samples = 0
        completed = False
        last_chunk_at = None
        max_chunk_gap_ms = 0

        def emit(packet):
            nonlocal emitted_audio, first_packet_ms
            if cancelled():
                return
            if not emitted_audio:
                first_packet_ms = round((time.perf_counter() - started) * 1000)
                if approval is not None:
                    diagnostic(self.conn, 'mark', 'private_packet_ready', sentence_id)
                    if not approval.wait_for_approval():
                        return
                logger.bind(tag=TAG).info(f"GPT-SoVITS 首包耗时: {time.perf_counter() - started:.3f}s")
                self.tts_audio_queue.put((SentenceType.FIRST, None, original_text, sentence_id))
            emitted_audio = True
            opus_handler(packet)

        resampler = None
        if self.stream_sample_rate != self.conn.sample_rate:
            resampler = soxr.ResampleStream(
                self.stream_sample_rate, self.conn.sample_rate, 1, dtype="int16", quality="HQ"
            )
        pending = b""
        received_pcm = False
        response = None
        owned = SynthesisRequest(self.cancel_url) if self.cancel_url or approval is not None else None
        if approval is not None and (owned is None or not approval.attach(owned.close)):
            return
        if owned is not None:
            with self._synthesis_lock:
                self._active_synthesis = (sentence_id, owned)
        try:
            # Read raw PCM as it arrives; never buffer response.content here.
            with self._post(
                json=payload, stream=True, timeout=self.tts_timeout,
                **({'allow_redirects': False} if approval is not None else {}),
                **({"headers": {"X-Synthesis-Id": owned.request_id}} if owned else {})
            ) as response:
                with self._synthesis_lock:
                    if owned is not None:
                        owned.response = response
                    else:
                        self._active_synthesis = (sentence_id, response)
                if cancelled() or (owned is not None and owned.cancelled.is_set()):
                    return
                response.raise_for_status()
                if approval is not None and response.status_code != 200:
                    raise ValueError('unexpected private synthesis response')
                media_type = response.headers.get("Content-Type", "").split(";", 1)[0].lower()
                if media_type not in ("audio/raw", "audio/pcm", "application/octet-stream"):
                    raise ValueError("GPT-SoVITS streaming endpoint did not return raw PCM")
                for chunk in response.iter_content(chunk_size=1024):
                    if cancelled():
                        return
                    pending += chunk
                    aligned = len(pending) - len(pending) % 2
                    if not aligned:
                        continue
                    pcm, pending = pending[:aligned], pending[aligned:]
                    received_samples += len(pcm) // 2
                    now = time.perf_counter()
                    if last_chunk_at is not None:
                        max_chunk_gap_ms = max(max_chunk_gap_ms, (now - last_chunk_at) * 1000)
                    last_chunk_at = now
                    received_pcm = True
                    if resampler is not None:
                        pcm = resampler.resample_chunk(np.frombuffer(pcm, dtype="<i2")).tobytes()
                    self.opus_encoder.encode_pcm_to_opus_stream(pcm, False, emit)
                if cancelled():
                    return
                if pending or not received_pcm:
                    raise ValueError("GPT-SoVITS returned empty or truncated PCM")
                tail = b""
                if resampler is not None:
                    tail = resampler.resample_chunk(np.empty(0, dtype=np.int16), last=True).tobytes()
                self.opus_encoder.encode_pcm_to_opus_stream(tail, True, emit)
                completed = True
        except Exception:
            if cancelled():
                return
            if emitted_audio:
                # Replaying a partially spoken sentence would duplicate speech.
                raise
            logger.bind(tag=TAG).warning("GPT-SoVITS 流式合成失败，使用完整音频重试")
            if approval is not None and not approval.wait_for_approval():
                return
            return super().to_tts_stream(original_text, opus_handler)
        finally:
            if self.log_latency:
                logger.bind(tag=TAG).info(
                    f"GPT-SoVITS 分段统计: chars={len(original_text)}, firstMs={first_packet_ms}, "
                    f"totalMs={round((time.perf_counter()-started)*1000)}, "
                    f"audioMs={round(received_samples*1000/self.stream_sample_rate)}, "
                    f"maxChunkGapMs={round(max_chunk_gap_ms)}, "
                    f"status={'DONE' if completed else 'CANCELED' if cancelled() else 'FAILED_OR_FALLBACK'}"
                )
            with self._synthesis_lock:
                if self._active_synthesis is not None and self._active_synthesis[1] in (response, owned):
                    self._active_synthesis = None
            # Discard a partial PCM frame without resetting the codec between sentences.
            self.opus_encoder.buffer = np.array([], dtype=np.int16)
