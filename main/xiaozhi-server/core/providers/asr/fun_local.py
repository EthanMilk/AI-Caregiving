import os
import io
import sys
import time
import shutil
import psutil
import asyncio
import threading
from contextvars import ContextVar
import re
import math

from funasr import AutoModel
from config.logger import setup_logging
from typing import Optional, Tuple, List
from core.providers.asr.utils import lang_tag_filter
from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils.stop_recognizer import LocalStopRecognizer, MAX_STOP_PCM_BYTES
from core.utils import s31_owner_features

_mandarin_read = ContextVar('s31_mandarin_read', default=None)
_streaming_review = ContextVar('s31_streaming_review', default=None)
_admitted_primary = ContextVar('s31_admitted_primary', default=None)
from core.utils.asr_timing import model_run
from core.utils.recognition_budget import RecognitionBusy, bounded_native, bounded_acoustic_read, acoustic_read_stats, recognition_budget, remaining_budget, native_work_allowed
from core.utils.english_words import english_word_hint
from core.utils.english_lookup import english_lookup_scope
from core.utils.bilingual_english import MAX_SPEECH_PCM_BYTES
from core.utils.s31_mandarin_review import (
    MIN_CTC_GAP, capture_primary_frames, collect_acoustics, compact, conflict_details,
    ordinary_question, replace_term,
)

TAG = __name__
logger = setup_logging()

MAX_RETRIES = 2
RETRY_DELAY = 1  # 重试延迟（秒）
BOOKSHELF_ACOUSTIC_REVIEW = {'打开松下', '打开睡觉', '打开升降', '打开声像'}


# 捕获标准输出
class CaptureOutput:
    def __enter__(self):
        self._output = io.StringIO()
        self._original_stdout = sys.stdout
        sys.stdout = self._output

    def __exit__(self, exc_type, exc_value, traceback):
        sys.stdout = self._original_stdout
        self.output = self._output.getvalue()
        self._output.close()

        # 将捕获到的内容通过 logger 输出
        if self.output:
            logger.bind(tag=TAG).info(self.output.strip())


class ASRProvider(ASRProviderBase):
    trace_local_recognition = True

    def __init__(self, config: dict, delete_audio_file: bool):
        super().__init__()
        
        # 内存检测，要求大于2G
        min_mem_bytes = 2 * 1024 * 1024 * 1024
        try:
            total_mem = psutil.virtual_memory().total
        except RuntimeError as e:
            logger.bind(tag=TAG).warning(f"获取系统内存信息失败，跳过FunASR内存检测: {e}")
        else:
            if total_mem < min_mem_bytes:
                logger.bind(tag=TAG).error(f"可用内存不足2G，当前仅有 {total_mem / (1024*1024):.2f} MB，可能无法启动FunASR")
        
        self.interface_type = InterfaceType.LOCAL
        self.model_dir = config.get("model_dir")
        self.output_dir = config.get("output_dir")  # 修正配置键名
        self.language = config.get("language", "auto")
        self.delete_audio_file = delete_audio_file
        self.fast_stop = str(config.get("fast_stop", True)).lower() in ("true", "1", "yes")
        self._inference_lock = threading.Lock()
        self._inference_slots = threading.BoundedSemaphore(4)
        self._stop_recognizer = None
        self._english_lookup = None
        self._chinese_learning = None
        self._english_learning = None
        self._english_compact_control = None
        self._dictionary_ctc_reader = None
        self._phonics_form_reader = None
        self.recognition_timeout = float(config.get('recognition_timeout', 12))
        if not math.isfinite(self.recognition_timeout) or self.recognition_timeout <= 0:
            raise ValueError('recognition_timeout must be positive and finite')
        self._optional_ready = threading.Event()
        self._optional_thread = None

        # 确保输出目录存在
        os.makedirs(self.output_dir, exist_ok=True)
        with CaptureOutput():
            self.model = AutoModel(
                model=self.model_dir,
                vad_kwargs={"max_single_segment_time": 30000},
                disable_update=True,
                disable_pbar=True,
                hub="hf",
                # device="cuda:0",  # 启用GPU加速
            )

        # Exercise the normal decoder before accepting a user's first utterance.
        # Cold kernels/model pages must not consume that utterance's time budget.
        started = time.monotonic()
        self.model.generate(input=b'\0' * 32000, cache={}, language=self.language,
                            use_itn=True, batch_size_s=60)
        logger.bind(tag=TAG).info('普通识别模型预热完成: elapsedMs={}', round((time.monotonic()-started)*1000))
        if config.get('english_learning_model_dir'):
            try:
                from core.utils.dictionary_ctc_evidence import DictionaryCTCEvidence
                self._dictionary_ctc_reader = DictionaryCTCEvidence(self.model, self._inference_lock)
            except (AttributeError, KeyError, ValueError, TypeError):
                logger.bind(tag=TAG).info('当前主模型不提供词典CTC证据，保留原复核通路')

        # Auxiliary models can take minutes to construct. Keep their existing
        # conservative unavailable/confirmation behavior until each is ready.
        # One loader per provider publishes only fully constructed recognizers.
        if ((self.fast_stop and config.get('fast_stop_model_dir'))
                or config.get('english_lookup_model_dir') or config.get('chinese_learning_model_dir')
                or config.get('english_learning_model_dir')):
            self._optional_thread = threading.Thread(target=self._initialize_optional_recognizers,
                args=(dict(config),), name='asr-optional-models', daemon=True)
            self._optional_thread.start()
        else:
            self._optional_ready.set()

    def prepare_wake_input(self, conn):
        # Prime the actual connection decoder/dispatcher, preserving its Opus
        # history if the native wake already delivered packets on this socket.
        from core.utils.recognition_dispatcher import RecognitionDispatcher
        conn._init_connection_state(conn)
        if hasattr(conn, "recognition_dispatcher") and conn.recognition_dispatcher is None:
            conn.recognition_dispatcher = RecognitionDispatcher(conn, self.handle_voice_stop)
        self.prepare_shared_wake_features()

    def prepare_shared_wake_features(self):
        """Warm the shared CPU frontend without creating a capture for any device."""
        now = time.monotonic()
        previous = getattr(self, "_wake_features_task", None)
        if previous is not None and (not previous.done() or now - self._wake_features_at < 30):
            return previous
        frontend = getattr(self.model, "kwargs", {}).get("frontend")
        if type(frontend).__name__ != "WavFrontend":
            return
        self._wake_features_at = now
        self._wake_features_task = asyncio.create_task(asyncio.to_thread(self._prime_wake_features, frontend))
        return self._wake_features_task

    @staticmethod
    def _prime_wake_features(frontend):
        # Offline WavFrontend is stateless between calls. Warm its real CPU
        # feature path without claiming the shared recognition model or queue.
        import torch
        try:
            with torch.inference_mode():
                frontend(torch.zeros(1, 1600), torch.tensor([1600]))
            return True
        except Exception as error:
            logger.bind(tag=TAG).debug("S31 wake feature prewarm: {}", type(error).__name__)
            return False

    def _initialize_optional_recognizers(self, config):
        try:
            if config.get('chinese_learning_model_dir'):
                try:
                    from core.utils.chinese_learning_asr import ChineseLearningRecognizer
                    self._chinese_learning = ChineseLearningRecognizer(config['chinese_learning_model_dir'])
                    logger.bind(tag=TAG).info('中文学习口令复核已就绪：固定模型、完整音频、无提示词')
                except Exception:
                    logger.bind(tag=TAG).warning('中文学习识别器不可用，保留原识别链')
            if self.fast_stop and config.get('fast_stop_model_dir'):
                try:
                    self._stop_recognizer = LocalStopRecognizer(config['fast_stop_model_dir'])
                    logger.bind(tag=TAG).info('本地短停止词识别器已就绪，普通整句识别保持原模型')
                except Exception:
                    logger.bind(tag=TAG).warning('短停止词模型不可用，保留现有整句识别')
            if config.get('english_lookup_model_dir'):
                try:
                    from core.utils.english_lookup import EnglishLookupRecognizer
                    lookup = EnglishLookupRecognizer(config['english_lookup_model_dir'], verifier=None)
                    self._english_lookup = lookup
                except Exception:
                    logger.bind(tag=TAG).warning('英文查词候选识别不可用，保留原转写和拼写确认')
                    return
                if config.get('english_bilingual_model_dir'):
                    try:
                        from core.utils.bilingual_english import BilingualEnglishVerifier
                        verifier = BilingualEnglishVerifier(config['english_bilingual_model_dir'])
                        lookup.verifier = verifier
                        logger.bind(tag=TAG).info('双语声学复核已就绪：CPU 共享模型，支持词典歧义和播报短句')
                    except Exception:
                        logger.bind(tag=TAG).warning('双语声学复核不可用，保留原识别和英文确认流程')
            if config.get('english_learning_model_dir'):
                try:
                    from core.utils.english_learning_asr import EnglishLearningRecognizer, CompactEnglishControlRecognizer
                    self._english_learning = EnglishLearningRecognizer(config['english_learning_model_dir'])
                    self._english_compact_control = CompactEnglishControlRecognizer(config['english_learning_model_dir'])
                    logger.bind(tag=TAG).info('英语词典口令复核已就绪：固定界面术语、完整音频、保留语义边界')
                except Exception:
                    logger.bind(tag=TAG).warning('英语词典口令复核不可用，保留原识别链')
            if (config.get('phonics_form_model_dir')
                    and callable(getattr(getattr(getattr(self, '_english_lookup', None), 'verifier', None), 'read_speech', None))):
                try:
                    from core.utils.phonics_form_asr import PhonicsFormRecognizer
                    self._phonics_form_reader = PhonicsFormRecognizer(config['phonics_form_model_dir'])
                    logger.bind(tag=TAG).info('拼读原词声学复核已就绪：完整音频、独立模型、无提示词')
                except Exception:
                    logger.bind(tag=TAG).warning('拼读原词声学复核不可用，保留原识别链')
        finally:
            self._optional_ready.set()

    async def speech_to_text(
        self, opus_data: List[bytes], session_id: str, artifacts=None
    ) -> Tuple[Optional[str], Optional[str]]:
        with recognition_budget(getattr(self, 'recognition_timeout', 12)):
            result = await self._speech_to_text(opus_data, session_id, artifacts)
            stats = acoustic_read_stats()
            if stats['hits']:
                logger.bind(tag=TAG).info('同一录音声学复核复用：hits={} native_requests={}', stats['hits'], stats['misses'])
            return result

    def prepare_full_mandarin_read(self, pcm, playback):
        from core.utils.chinese_learning_asr import MAX_PCM_BYTES
        reader = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None)
        if (not callable(reader) or not getattr(playback, 's31_quality', False)
                or self.language not in ('zh', 'zh-cn', 'zh_cn') or not 5760 <= len(pcm) <= MAX_PCM_BYTES):
            return None

        async def read():
            # A provisional owner match permits private, local acoustic work only.
            # Its result may be discarded if the full owner comparison fails.
            try:
                with recognition_budget(1.5):
                    return await self._optional_native(reader, pcm, timeout=1.5)
            except (RecognitionBusy, asyncio.TimeoutError, RuntimeError, ValueError, OSError):
                return {'status': 'UNAVAILABLE'}
        return pcm, asyncio.create_task(read())

    async def prepare_owner_primary(self, pcm, playback, *, full=False):
        """Private acoustic computation for a provisionally matched, listening owner."""
        from core.utils.chinese_learning_asr import chinese_learning_context
        multilingual = getattr(self, '_english_lookup', None) is not None
        if chinese_learning_context(playback) and self.language in ('zh', 'zh-cn', 'zh_cn'):
            multilingual = False
        try:
            with recognition_budget(1.5), collect_acoustics(full) as evidence:
                native = await self._bounded_generate(pcm, True, multilingual)
            return multilingual, native, evidence
        except (RecognitionBusy, asyncio.TimeoutError, OSError, RuntimeError, ValueError):
            return None

    async def _admit_owner_primary(self, task, pcm, playback, readback):
        complete = getattr(task, 'owner_full_primary', None)
        if complete and complete[0] == pcm:
            job = complete[1]
            # This task consumes exactly the final PCM and is already bounded inside
            # prepare_owner_primary. Do not compete with it by submitting the same model twice.
            await asyncio.wait((job,), timeout=remaining_budget(1.5))
            if job.done() and not job.cancelled() and job.exception() is None:
                candidate = job.result()
                if candidate and candidate[1]:
                    logger.bind(tag=TAG).info('S31_PRIMARY_FULL_OVERLAP fullSamples={}', len(pcm) // 2)
                    return pcm, *candidate
        primary = getattr(task, 'owner_primary', None)
        words = getattr(task, 'streaming_words', None)
        if primary is None or not primary.done() or words is None or readback is None:
            return None
        # Two independent local decoders must have consumed the complete audio,
        # including any speech after a pause. The full owner gate already passed.
        jobs = (primary, words, readback)
        _, pending = await asyncio.wait(jobs, timeout=.04)
        if pending or any(job.cancelled() or job.exception() is not None for job in jobs):
            return None
        candidate, reading = primary.result(), readback.result()
        if not candidate or not candidate[1] or not isinstance(reading, dict) or reading.get('status') != 'SPEECH':
            return None
        parsed = lang_tag_filter(candidate[1][0]['text'])
        from core.utils.speech_intents import complete_arithmetic
        from core.utils.speech_decision import decide_input
        if (not isinstance(parsed, dict) or parsed.get('language') != 'zh' or parsed.get('event') != 'Speech'
                or decide_input(parsed, playback, self.language).action != 'ACCEPT'):
            return None
        text = parsed.get('content', '')
        if not (ordinary_question(parsed, playback, self.language) or complete_arithmetic(text)):
            return None
        def spoken(value):
            return re.sub(r'(?<![0-9])[0-9](?![0-9])', lambda m: '零一二三四五六七八九'[int(m[0])],
                          compact(value)) if isinstance(value, str) else ''
        if not spoken(text) or not (spoken(text) == spoken(words.result()) == spoken(reading.get('text'))):
            return None
        logger.bind(tag=TAG).info('S31_PRIMARY_PREFIX_CONFIRMED fullSamples={}', len(pcm) // 2)
        return pcm, candidate[0], candidate[1], None

    async def _speech_to_text(self, opus_data, session_id, artifacts=None):
        """语音转文本主处理逻辑"""
        retry_count = 0
        
        while retry_count < MAX_RETRIES:
            try:
                if artifacts is None:
                    return "", None

                # 语音识别 - 使用线程池避免阻塞事件循环
                start_time = time.time()
                playback = getattr(opus_data, 'playback', None)
                pcm = getattr(opus_data, 'local_asr_pcm', artifacts.pcm_bytes)
                span = getattr(opus_data, 'duplex_capture', None)
                if getattr(span, 'device_onset', None) is not None:
                    from core.utils.duplex_capture import device_model_pcm
                    pcm = device_model_pcm(pcm)
                from core.utils.chinese_learning_asr import MAX_PCM_BYTES
                review_question = (getattr(opus_data, 'review_mandarin_question', False)
                                   and getattr(playback, 's31_quality', False)
                                   and self.language in ('zh', 'zh-cn', 'zh_cn')
                                   and 5760 <= len(pcm) <= MAX_PCM_BYTES)
                reader = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None)
                prepared_read = getattr(opus_data, 'streaming_readback', None)
                independent = None
                if review_question and callable(reader):
                    independent = (prepared_read[1] if prepared_read and pcm == prepared_read[0]
                                   else asyncio.create_task(self._optional_native(reader, pcm, timeout=1.5)))
                admitted = await self._admit_owner_primary(opus_data, pcm, playback, independent) if review_question else None
                primary_token = _admitted_primary.set(admitted)
                acoustic_token = s31_owner_features.active.set(getattr(opus_data, 'owner_features', None))
                mandarin_token = _mandarin_read.set((independent, playback) if independent else None)
                stream_token = _streaming_review.set((getattr(opus_data, 'streaming_words', None),
                    getattr(opus_data, 'review_primary', None)) if review_question else None)
                try:
                    with collect_acoustics(review_question) as evidence:
                        if admitted and admitted[3] is not None and evidence is not None:
                            evidence.frames, evidence.tokenizer, evidence.blank = (
                                admitted[3].frames, admitted[3].tokenizer, admitted[3].blank)
                        text = (await self._recognize_text(pcm, playback=playback)
                                if playback is not None else await self._recognize_text(pcm))
                    if review_question and ordinary_question(text, playback, self.language):
                        review_primary = getattr(opus_data, 'review_primary', None)
                        if review_primary and independent is not None and not independent.done():
                            review_primary(text)
                        words = getattr(opus_data, 'streaming_words', None)
                        # Only a second decoder that consumed this complete, verified
                        # question can corroborate the main transcript before the slow reader.
                        agreed = (words is not None and words.done() and not words.cancelled()
                                  and words.exception() is None and bool(compact(text['content']))
                                  and compact(words.result() or '') == compact(text['content']))
                        if not agreed or independent is None or independent.done():
                            text = await self._review_mandarin_question(pcm, text, playback, evidence, independent)
                finally:
                    _streaming_review.reset(stream_token)
                    _admitted_primary.reset(primary_token)
                    _mandarin_read.reset(mandarin_token)
                    s31_owner_features.active.reset(acoustic_token)
                    if independent is not None:
                        if not independent.done():
                            independent.cancel()
                        await asyncio.gather(independent, return_exceptions=True)
                if getattr(span, 'device_onset', None) is not None:
                    text = await self._read_missing_barge_prefix(opus_data, playback, text)
                logger.bind(tag=TAG).debug(
                    f"语音识别耗时: {time.time() - start_time:.3f}s"
                )

                return text, artifacts.file_path

            except RecognitionBusy:
                return {'content':'', 'event':'Speech', '_asrStatus':'BUSY'}, artifacts.file_path
            except OSError as e:
                retry_count += 1
                if retry_count >= MAX_RETRIES:
                    logger.bind(tag=TAG).error(
                        f"语音识别失败（已重试{retry_count}次）: {e}", exc_info=True
                    )
                    return "", None
                logger.bind(tag=TAG).warning(
                    f"语音识别失败，正在重试（{retry_count}/{MAX_RETRIES}）: {e}"
                )
                await asyncio.sleep(remaining_budget(RETRY_DELAY))

            except Exception as e:
                logger.bind(tag=TAG).error(f"语音识别失败: {e}", exc_info=True)
                return "", None

    async def _read_missing_barge_prefix(self, task, playback, primary):
        """Re-read the complete indexed utterance once when a cut lost evidence."""
        from core.utils.duplex_capture import device_model_pcm
        from core.utils.playback_recognition import reviewable_playback, reviewed_playback
        from core.utils.speech_decision import decide_input

        span = task.duplex_capture
        first = getattr(task, 'asr_first_sample', span.first)
        if (not span.first < first <= span.end or len(span.pcm) != 2 * (span.end - span.first)
                or len(span.pcm) + 6400 > 192000 or playback is None
                or not isinstance(primary, dict) or primary.get('_asrStatus')
                or primary.get('_playbackUncertain') or not native_work_allowed()):
            return primary
        reference = (playback if playback.client_is_speaking
                     else getattr(playback, 'preroll_playback_reference', None))
        if (reference is None or not reference.client_is_speaking
                or reference.sentence_id != playback.sentence_id
                or reference.interruption_mode != 'asr'):
            return primary
        reason = decide_input(primary, reference, self.language).reason
        if reason not in ('NON_SPEECH', 'NO_ACOUSTIC_WORDS'):
            return primary
        read = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None)
        if not callable(read):
            return primary

        # Two independent unprompted readers receive the same continuous ADC
        # range, through its original endpoint. Keep the captured echo reference.
        pcm = device_model_pcm(span.pcm)
        native, check = await asyncio.gather(
            self._bounded_generate(pcm, False, False), self._optional_native(read, pcm),
            return_exceptions=True)
        if not isinstance(native, list) or not native or not isinstance(check, dict):
            return primary
        decoded = lang_tag_filter(native[0]['text'])
        if not reviewable_playback(pcm, decoded, reference):
            return primary
        result = reviewed_playback(decoded, check, reference)
        if (result['_playbackAcousticDiagnostic']['status'] != 'AGREEMENT'
                or decide_input(result, reference, self.language).action != 'ACCEPT'):
            return primary
        return result

    def _generate(self, pcm, probe=False, multilingual=False):
        # FunASR's shared model/cache internals must not be entered concurrently.
        # A speculative stop never queues ahead of a real recognition request.
        if probe:
            if not self._inference_lock.acquire(blocking=False):
                return None
        else:
            while native_work_allowed():
                if self._inference_lock.acquire(timeout=remaining_budget(.05)):
                    break
            else:
                raise RecognitionBusy()
        try:
            if not native_work_allowed():
                raise RecognitionBusy()
            # A Chinese-forced primary decoder can turn a correctly spoken cat
            # into 看 before the English verifier sees it. Request auto only
            # for ordinary/preview decoding when bilingual support is ready;
            # exact Chinese control probes keep their original language.
            language = 'auto' if multilingual else self.language
            with model_run(self.model, language), capture_primary_frames(self.model):
                if not probe and s31_owner_features.active.get() is not None:
                    prepared = s31_owner_features.finish(self.model.kwargs.get('frontend'), pcm)
                    if prepared is not None:
                        features, lengths = prepared
                        logger.bind(tag=TAG).info("S31_OWNER_FEATURES_REUSED samples={}", len(pcm) // 2)
                        return self.model.generate(input=features, input_len=lengths, data_type='fbank',
                                                   cache={}, language=language, use_itn=True, batch_size_s=60)
                return self.model.generate(input=pcm, cache={}, language=language,
                                           use_itn=True, batch_size_s=60)
        finally:
            self._inference_lock.release()

    async def read_barge_hint(self, pcm):
        """Read microphone evidence without queuing behind a final recognition."""
        reader = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None)
        if not callable(reader):
            return ''
        try:
            with recognition_budget(.36):
                result = await self._optional_native(reader, pcm, timeout=.36)
            return result.get('text', '') if result and result.get('status') == 'SPEECH' else ''
        except (RecognitionBusy, asyncio.TimeoutError):
            return ''

    async def recognize_stop_probe(self, pcm, session_id):
        if not self.fast_stop or self.language not in ("zh", "zh-cn", "zh_cn"):
            return None
        if not 5760 <= len(pcm) <= MAX_STOP_PCM_BYTES:
            return None
        try:
            with recognition_budget(getattr(self, 'stop_probe_timeout', .8)):
                if getattr(self, "_stop_recognizer", None) is not None:
                    local = await self._optional_native(self._stop_recognizer.recognize, pcm, timeout=.8)
                    if local is not None:
                        return local
                    # A configured auxiliary decoder can miss an otherwise
                    # clear stop. Preserve the existing primary fallback on
                    # the SAME whole PCM and remaining shared deadline. Probe
                    # mode never queues behind a busy primary model; the caller
                    # still validates intent, negation and playback echo.
                result = await self._bounded_generate(pcm, True, False)
                return lang_tag_filter(result[0]["text"]) if result else None
        except (RecognitionBusy, asyncio.TimeoutError):
            return None

    async def recognize_preview(self, pcm, session_id):
        if not self.fast_stop or not 5760 <= len(pcm) <= 480000:
            return None
        return await self._recognize_text(pcm, probe=True)

    def new_incremental_control(self):
        if not self.fast_stop or self.language not in ('zh', 'zh-cn', 'zh_cn'):
            return None
        local = getattr(self, '_stop_recognizer', None)
        return local.incremental_session() if local is not None else None

    async def feed_incremental_control(self, reader, chunk, final=False):
        slots = getattr(self, '_incremental_control_slots', None)
        if slots is None:
            slots = self._incremental_control_slots = threading.BoundedSemaphore(2)
        return await bounded_native(reader.feed, chunk, final, slots=slots, timeout=.25)

    async def recognize_prepared_audio(self, pcm, session_id, playback):
        # This installed primary model is non-streaming (cache={} in _generate).
        # Run bounded whole-span preparation while capture continues, keeping
        # the same final language/acoustic checks. Never call this "stream ASR".
        if not 5760 <= len(pcm) <= 480000:
            return None
        with recognition_budget(min(getattr(self, 'recognition_timeout', 12), 2.5)):
            return await self._recognize_complete(pcm, probe=True, playback=playback,
                                                  complete_preview=True)

    async def _bounded_generate(self, pcm, probe, multilingual):
        admitted = _admitted_primary.get()
        if not probe and admitted is not None and admitted[0] is pcm and admitted[1] == multilingual:
            return admitted[2]
        slots = getattr(self, '_inference_slots', None)
        if slots is None:
            slots = self._inference_slots = threading.BoundedSemaphore(4)
        try:
            return await bounded_native(self._generate, pcm, probe, multilingual, slots=slots, timeout=12)
        except asyncio.TimeoutError:
            raise RecognitionBusy() from None

    async def _optional_native(self, operation, *args, timeout=2.5):
        slots = getattr(self, '_auxiliary_slots', None)
        if slots is None:
            slots = self._auxiliary_slots = threading.BoundedSemaphore(2)
        return await bounded_acoustic_read(operation, *args, slots=slots, timeout=timeout)

    async def _review_mandarin_question(self, pcm, primary, playback, evidence, independent=None):
        started = time.monotonic()
        status = 'UNAVAILABLE'
        try:
            verify = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None)
            if not callable(verify):
                return primary
            try:
                readback = (await independent if independent is not None else
                            await self._optional_native(verify, pcm, timeout=1.5))
            except (RecognitionBusy, asyncio.TimeoutError):
                status = 'BUDGET_EXPIRED'
                return primary
            if readback.get('status') != 'SPEECH':
                status = 'NO_INDEPENDENT_TEXT'
                return primary
            alternate = {**primary, 'content': readback.get('text', '')}
            if not ordinary_question(alternate, playback, self.language):
                status = 'INCOMPLETE_INDEPENDENT_TEXT'
                return primary
            first = compact(primary['content'])
            second = compact(alternate['content'])
            if first == second:
                status = 'AGREEMENT'
                return primary

            kind, start, left, right, terms = conflict_details(first, second)
            # A substitution within the subject can use available frame
            # evidence. Phrase insertions, numbers and negations need the
            # user's clarification when the two transcriptions disagree.
            if (kind == 'TERM' and terms and 0 < len(left) == len(right) <= 2
                    and start + len(left) <= len(terms[0]) and len(first) - len(left) >= 4):
                try:
                    gap = await self._optional_native(evidence.gap, first, second, timeout=.25)
                except (RecognitionBusy, asyncio.TimeoutError, RuntimeError, ValueError, TypeError):
                    gap = None
                if gap is not None and gap >= MIN_CTC_GAP:
                    corrected = replace_term(primary['content'], start, left, right)
                    if corrected is not None:
                        status = 'SUBJECT_CORRECTED'
                        return {**primary, 'content': corrected, 'source': 'S31_MANDARIN_ACOUSTIC_REVIEW'}
            status = 'CLARIFY_' + kind
            return {**primary, '_s31MandarinDispute': (kind, terms)}
        finally:
            logger.bind(tag=TAG).info('S31_MANDARIN_REVIEW status={} elapsedMs={}',
                                      status, round((time.monotonic() - started) * 1000))

    async def confirm_s31_address(self, pcm, rival):
        if not isinstance(pcm, bytes) or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_STOP_PCM_BYTES:
            return False
        # The open Chinese model already loaded for language review can hear
        # name syllables that the smaller contrast decoder loses on board PCM.
        open_read = getattr(getattr(self, "_chinese_learning", None), "read_speech", None)
        reader = getattr(getattr(self, "_stop_recognizer", None), "confirm_s31_address", None)
        try:
            with recognition_budget(2.0):
                if callable(open_read):
                    try:
                        independent = await self._optional_native(open_read, pcm, timeout=.65)
                    except (RecognitionBusy, asyncio.TimeoutError, RuntimeError, ValueError, OSError):
                        independent = None
                    if (isinstance(independent, dict) and independent.get("status") == "SPEECH"
                            and re.fullmatch(r"[元袁原圆园源][仔崽宰载]在[吗嗎][？?。！!\s]*",
                                             str(independent.get("text") or "").strip())):
                        return True
                return callable(reader) and await self._optional_native(reader, pcm, rival, timeout=1.7) is True
        except (RecognitionBusy, asyncio.TimeoutError):
            return False
        except (RuntimeError, ValueError, OSError):
            logger.bind(tag=TAG).warning("S31 address acoustic review unavailable")
            return False

    async def _recognize_text(self, pcm, probe=False, playback=None):
        with recognition_budget(getattr(self, 'recognition_timeout', 12)):
            return await self._recognize_complete(pcm, probe, playback)

    async def _recognize_complete(self, pcm, probe=False, playback=None, complete_preview=False):
        multilingual = getattr(self, '_english_lookup', None) is not None
        from core.utils.chinese_learning_asr import chinese_learning_context
        if ((not probe or complete_preview) and playback is not None and not playback.client_is_speaking
                and chinese_learning_context(playback)
                and self.language in ('zh', 'zh-cn', 'zh_cn')):
            # Freeze the primary language from an already established Chinese
            # dictionary/math context, before decoding any words. English
            # dictionary turns keep automatic detection and independent English
            # candidates still use their existing acoustic validation.
            multilingual = False
        short = getattr(getattr(self, "_stop_recognizer", None), "recognize_control", None)
        if (self.fast_stop and self.language in ("zh", "zh-cn", "zh_cn")
                and callable(short) and 5760 <= len(pcm) <= MAX_STOP_PCM_BYTES):
            # Decode the same complete PCM independently. Confusers/negations
            # compete in the grammar; no replacement of "手机/快递" text.
            result, control = await asyncio.gather(
                self._bounded_generate(pcm, probe, multilingual),
                self._optional_native(short, pcm, timeout=.8), return_exceptions=True)
            if isinstance(result, BaseException):
                raise result
            if isinstance(control, dict) and control.get("source") in ("LOCAL_STOP", "LOCAL_STANDBY"):
                from core.utils.fast_stop import explicit_stop
                from core.handle.deviceVoiceHandle import local_stop
                primary = lang_tag_filter(result[0]['text']) if result else None
                primary_text = primary.get('content', '') if isinstance(primary, dict) else str(primary or '')
                agreed = (explicit_stop(primary) and explicit_stop(control)) or (
                    local_stop(primary_text) and local_stop(control.get('content', '')))
                if agreed:
                    logger.bind(tag=TAG).info("整句短指令通过双路声学校验，操作仍等待最终端点")
                    return control
        else:
            result = await self._bounded_generate(pcm, probe, multilingual)
        parsed = lang_tag_filter(result[0]["text"]) if result else None
        scoped = _streaming_review.get()
        if not probe and scoped and ordinary_question(parsed, playback, self.language):
            words, review_primary = scoped
            if (review_primary and words is not None and words.done() and not words.cancelled()
                    and words.exception() is None and compact(words.result()) == compact(parsed['content'])):
                # Start the exact INPUT check while the existing full acoustic
                # reviews finish. Any correction requires a fresh approval.
                review_primary(parsed)
        if complete_preview and not parsed:
            return None
        if (not probe or complete_preview) and playback is not None:
            from core.utils.playback_recognition import reviewable_playback, reviewed_playback
            from core.utils.speech_input import playback_echo, playback_backchannel
            if playback_echo(playback, parsed) or playback_backchannel(playback, parsed):
                return parsed
            if reviewable_playback(pcm, parsed, playback):
                verifier = getattr(getattr(self, '_english_lookup', None), 'verifier', None)
                from core.utils.english_learning_asr import english_control_candidate
                contextual = (english_control_candidate(parsed.get('content', ''), playback, allow_playback=True)
                              and callable(getattr(getattr(self, '_english_learning', None), 'read_speech', None)))
                if contextual:
                    verifier = self._english_learning
                read = getattr(verifier, 'read_speech', None)
                review = {'status': 'UNAVAILABLE'}
                if callable(read):
                    try:
                        review = await self._optional_native(read, pcm)
                    except asyncio.TimeoutError:
                        review = {'status': 'TIMEOUT'}
                    except RecognitionBusy:
                        review = {'status': 'BUSY'}
                    except Exception:
                        review = {'status': 'UNAVAILABLE'}
                from core.utils.english_learning_asr import confirmed_english_control
                from core.utils.english_lookup import english_audio_kind
                spelling_reads = []
                if (contextual and isinstance(review, dict) and review.get('status') == 'SPEECH'
                        and english_audio_kind(review.get('text', '')) == 'spell'
                        and english_audio_kind(parsed.get('content', '')) is None
                        and confirmed_english_control(parsed.get('content', ''), review.get('text', ''))
                        and not playback_echo(playback, review.get('text', ''))):
                    spelling_reads = await self._unprompted_learning_reads(pcm)
                # Fixed English UI context stays within the frozen dictionary
                # page. New spelling actions also need free Qwen/Paraformer
                # agreement; other speech keeps its unprompted review.
                return reviewed_playback(parsed, review, playback, english_control_review=bool(contextual),
                                         spelling_readbacks=spelling_reads)
        if probe and not complete_preview:
            return parsed
        return await self._finalize_listening(pcm, parsed, playback)

    async def finalize_preview(self, pcm, transcript, playback):
        with recognition_budget(getattr(self, 'recognition_timeout', 12)):
            from core.utils.chinese_learning_asr import chinese_learning_context
            if (getattr(self, '_english_lookup', None) is not None
                    and getattr(self, 'language', '') in ('zh', 'zh-cn', 'zh_cn')
                    and chinese_learning_context(playback)):
                # Speculative preview has no frozen page context and uses
                # automatic language detection. The final Chinese dictionary
                # or lesson uses zh. Reusing that preview bypassed the final
                # language policy; decode the complete original PCM instead.
                logger.bind(tag=TAG).info('中文学习上下文的自动语言预览作废，按最终中文设置重识别')
                return await self._recognize_complete(pcm, probe=False, playback=playback)
            return await self._finalize_listening(pcm, transcript, playback)

    async def _finalize_listening(self, pcm, parsed, playback):
        from core.utils.speech_input import mandarin_retry, recognition_issue
        if mandarin_retry(playback, parsed, getattr(self, 'language', 'auto')):
            original = set(re.findall(r'[\u4e00-\u9fff]', parsed.get('content', '')))
            verifier = getattr(getattr(self, '_english_lookup', None), 'verifier', None)
            read = getattr(verifier, 'read_speech', None)
            if len(pcm) > 6 * 32000:
                return parsed
            try:
                if callable(read):
                    # An open bilingual read can rescue a primarily kana or
                    # Hangul hallucination without forcing foreign speech into
                    # Chinese. Read the same complete audio with no target text.
                    alternate = await self._optional_native(read, pcm, timeout=1.5)
                    value = alternate.get('text', '') if alternate.get('status') == 'SPEECH' else ''
                    if (len(re.findall(r'[\u4e00-\u9fff]', value)) >= 2
                            and not re.search(r'[\u3040-\u30ff\uac00-\ud7af]', value)):
                        candidate = {'content': value, 'language': 'zh', 'event': 'Speech',
                                     'source': 'S31_MANDARIN_RECOVERY'}
                        logger.bind(tag=TAG).info('S31_ASR_LANGUAGE_RECOVERED source=INDEPENDENT_READ')
                        return await self.enrich_lookup(pcm, candidate)
                elif len(original) >= 2:
                    native = await self._bounded_generate(pcm, probe=True, multilingual=False)
                    if native:
                        candidate = lang_tag_filter(native[0]['text'])
                        overlap = original.intersection(candidate.get('content', ''))
                        from core.utils.incremental_asr import complete_question
                        if (len(overlap) >= 2 and not recognition_issue(candidate, self.language)
                                and complete_question(candidate, playback, self.language)):
                            return candidate
            except (RecognitionBusy, asyncio.TimeoutError):
                pass
            return parsed
        if playback is not None and not playback.client_is_speaking:
            parsed = await self._review_mistagged_learning_control(pcm, parsed, playback)
            if isinstance(parsed,dict) and parsed.get('source')=='UNPROMPTED_LEARNING_EVENT_REVIEW':
                return parsed
            parsed = await self._review_lesson_control(pcm,parsed,playback)
            if isinstance(parsed,dict) and (parsed.get('_learningControlUnclear')
                    or parsed.get('source')=='UNPROMPTED_LESSON_CONTROL_CONSENSUS'):
                return parsed
            parsed = await self._review_short_phonics_control(pcm, parsed, playback)
            if isinstance(parsed, dict) and (parsed.get('_learningControlUnclear')
                    or parsed.get('source') in {'INDEPENDENT_SHORT_PHONICS_REVIEW',
                                               'UNPROMPTED_SHORT_PHONICS_CONSENSUS',
                                               'UNPROMPTED_DICTIONARY_CONTROL_AGREEMENT'}):
                return parsed
            parsed = await self._review_foreign_learning_script(pcm, parsed, playback)
            if isinstance(parsed, dict) and (parsed.get('_learningControlUnclear')
                    or parsed.get('source') == 'UNPROMPTED_SCRIPT_CONTROL_CONSENSUS'):
                return parsed
            parsed = await self._review_negative_english_control(pcm, parsed, playback)
            parsed = await self._review_dictation_ambiguity(pcm, parsed, playback)
            if isinstance(parsed, dict) and (parsed.get('_learningControlUnclear')
                    or parsed.get('source') == 'COMPETING_DICTIONARY_ACOUSTIC_AGREEMENT'):
                return parsed
            parsed = await self._review_unrelated_dictionary_control(pcm, parsed, playback)
            if isinstance(parsed, dict) and parsed.get('source') == 'UNPROMPTED_DICTIONARY_CONTROL_AGREEMENT':
                return parsed
            parsed = await self._recognize_english_learning(pcm, parsed, playback)
            if isinstance(parsed, dict) and (parsed.get('_learningControlUnclear')
                    or parsed.get('source') in {'UNPROMPTED_ENGLISH_CONTROL_CONSENSUS',
                        'UNPROMPTED_PRIMARY_CONTROL_AGREEMENT',
                        'UNPROMPTED_SPELLING_CONTROL_REVIEW',
                        'ORIGINAL_PHONICS_CONTROL_RETAINED',
                        'INDEPENDENT_PHONICS_FORM_REVIEW',
                        'CTC_COMPACT_ENGLISH_CONTROL_REVIEW', 'CTC_UNPROMPTED_ENGLISH_CONTROL_REVIEW'}):
                return parsed
            parsed = await self._recognize_chinese_learning(pcm, parsed, playback)
            if isinstance(parsed, dict) and (parsed.get('_learningControlUnclear')
                    or parsed.get('source') == 'UNPROMPTED_PINYIN_CONTROL_REVIEW'):
                return parsed
            parsed = await self._review_reading_command(pcm, parsed, playback)
            parsed = await self._review_lookup_target(pcm, parsed)
            if isinstance(parsed, dict) and parsed.get('_lookupTargetUnclear'):
                return parsed
            parsed = await self._review_learning_control(pcm, parsed, playback)
            if isinstance(parsed, dict) and parsed.get('_learningControlUnclear'):
                return parsed
        return await self.enrich_lookup(pcm, parsed)

    async def _review_lesson_control(self,pcm,parsed,playback):
        from core.utils.lesson_control_review import reviewable_lesson_control,agreed_lesson_control
        if (not isinstance(pcm,bytes) or len(pcm)%2 or not 5760<=len(pcm)<=480000
                or not reviewable_lesson_control(parsed,playback)):
            return parsed
        original=parsed or {'content':'','event':''}
        reviews=await self._unprompted_learning_reads(pcm)
        result=agreed_lesson_control(original.get('content',''),reviews,pcm)
        if result is None:
            return parsed
        diagnostic={'scope':'lesson_control','primary':original.get('content',''),
            'secondary':reviews[0].get('text','') if reviews else '',
            'third':reviews[1].get('text','') if len(reviews)>1 else '',
            'status':result['status'],'unprompted':True,'completeOriginalPcm':True}
        if result['status']=='CONFIRMED':
            return {**original,'content':result['text'],'event':'Speech','language':'zh',
                'source':'UNPROMPTED_LESSON_CONTROL_CONSENSUS','_learningAcousticDiagnostic':diagnostic}
        return {**original,'_learningAcousticDiagnostic':diagnostic,
            **({'_learningControlUnclear':True} if result['status']!='AGREED' else {})}

    async def _review_mistagged_learning_control(self, pcm, parsed, playback):
        from core.utils.learning_event_review import mistagged_learning_control, unchanged_control_agreement
        if (not isinstance(pcm,bytes) or len(pcm)%2 or not 5760<=len(pcm)<=MAX_SPEECH_PCM_BYTES
                or not mistagged_learning_control(parsed,playback)):
            return parsed
        reviews=await self._unprompted_learning_reads(pcm)
        confirmed=unchanged_control_agreement(parsed.get('content',''),reviews)
        return {**parsed, **({'event':'Speech','source':'UNPROMPTED_LEARNING_EVENT_REVIEW'} if confirmed else {}),
                '_learningAcousticDiagnostic':{'scope':'learning_event_tag','primary':parsed.get('content',''),
                    'primaryEvent':parsed.get('event'),'secondary':reviews[0].get('text','') if reviews else '',
                    'third':reviews[1].get('text','') if len(reviews)>1 else '',
                    'status':'CONFIRMED' if confirmed else 'UNRESOLVED','unprompted':True}}

    async def _unprompted_learning_reads(self, pcm):
        readers=(getattr(getattr(getattr(self,'_english_lookup',None),'verifier',None),'read_speech',None),
                 getattr(getattr(self,'_chinese_learning',None),'read_speech',None))
        if not all(callable(read) for read in readers):
            return []
        reviews=await asyncio.gather(*(self._optional_native(read,pcm,timeout=2.5)
                                       for read in readers),return_exceptions=True)
        return [review if isinstance(review,dict) else {'status':'UNAVAILABLE'} for review in reviews]

    async def _review_foreign_learning_script(self, pcm, parsed, playback):
        from core.utils.english_learning_asr import foreign_script_control_candidate, confirmed_unprompted_control
        if (getattr(self,'language','') not in ('zh','zh-cn','zh_cn')
                or not isinstance(parsed,dict) or not isinstance(pcm,bytes) or len(pcm)%2
                or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES
                or parsed.get('event','') not in ('','Speech','Speech_Noise')
                or not foreign_script_control_candidate(parsed.get('content',''),playback)):
            return parsed
        primary=parsed.get('content','')
        # Both models hear every original sample. Neither receives the UI
        # vocabulary, an expected command, or a language-specific prompt.
        valid=await self._unprompted_learning_reads(pcm)
        texts=[review.get('text','') for review in valid]
        accepted=(len(valid)==2 and all(review.get('status')=='SPEECH' for review in valid)
                  and confirmed_unprompted_control(primary,*texts))
        return {**parsed, **({'content':texts[0],'language':'zh','source':'UNPROMPTED_SCRIPT_CONTROL_CONSENSUS'}
                             if accepted else {'_learningControlUnclear':True}),
                '_learningAcousticDiagnostic':{'primary':primary,'secondary':texts[0] if texts else '',
                    'third':texts[1] if len(texts)>1 else '', 'scope':'english_script_control',
                    'status':'CONFIRMED' if accepted else 'UNRESOLVED','unprompted':True}}

    async def _review_negative_english_control(self, pcm, parsed, playback):
        from core.utils.english_learning_asr import negative_english_control_candidate, confirmed_negative_english_control
        read = getattr(getattr(getattr(self, '_english_lookup', None), 'verifier', None), 'read_speech', None)
        if (not callable(read) or getattr(self, 'language', '') not in ('zh', 'zh-cn', 'zh_cn')
                or not isinstance(parsed, dict) or not isinstance(pcm, bytes)
                or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES
                or parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')
                or not negative_english_control_candidate(parsed.get('content', ''), playback)):
            return parsed
        primary = parsed.get('content', '')
        try:
            # Use the existing UNPROMPTED decoder on the unchanged complete
            # recording. No dictionary hotwords or expected transcript.
            review = await self._optional_native(read, pcm, timeout=2.5)
            secondary = review.get('text', '')
            accepted = review.get('status') == 'SPEECH' and confirmed_negative_english_control(primary, secondary)
            status = 'CONFIRMED' if accepted else review.get('status', 'UNAVAILABLE')
        except Exception as error:
            secondary, accepted = '', False
            status = ('TIMEOUT' if isinstance(error, asyncio.TimeoutError) else
                      'BUSY' if isinstance(error, RecognitionBusy) else 'UNAVAILABLE')
        return {**parsed, **({'content': secondary, 'language': 'zh',
                'source': 'QWEN3_UNPROMPTED_NEGATIVE_CONTROL_REVIEW'} if accepted else {}),
                '_learningAcousticDiagnostic': {'primary': primary, 'secondary': secondary,
                    'scope': 'english_negative_control', 'status': status, 'unprompted': True}}

    async def _review_dictation_ambiguity(self, pcm, parsed, playback):
        from core.utils.english_learning_asr import dictation_ambiguity_candidate, CONTEXT_SHA256
        from core.utils.learning_command_review import compact
        constrained = getattr(getattr(self, '_stop_recognizer', None), 'read_dictionary_control', None)
        contextual = getattr(getattr(self, '_english_learning', None), 'read_speech', None)
        if (not callable(constrained) or not callable(contextual)
                or getattr(self, 'language', '') not in ('zh', 'zh-cn', 'zh_cn')
                or not isinstance(parsed, dict) or not isinstance(pcm, bytes) or len(pcm) % 2
                or not 5760 <= len(pcm) <= MAX_STOP_PCM_BYTES
                or parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')
                or not dictation_ambiguity_candidate(parsed.get('content', ''), playback)):
            return parsed
        # Both independent models hear every sample. The competing dictionary
        # vocabulary and fixed UI context include dictation and negated speech.
        results = await asyncio.gather(
            self._optional_native(constrained, pcm, timeout=1.5),
            self._optional_native(contextual, pcm, timeout=3.5), return_exceptions=True)
        valid = [result if isinstance(result, dict) else {'status': 'UNAVAILABLE'} for result in results]
        accepted = False
        evidence = {}
        independent = []
        ctc_read = getattr(getattr(self, '_dictionary_ctc_reader', None), 'read_speech', None)
        # Both constrained/contextual readers can agree on the wrong spelling
        # interpretation of genuine dictation. Original full-sequence acoustic
        # evidence is mandatory even when those two readers agree. This shares
        # primary weights; independent Qwen agreement remains mandatory too.
        if (callable(ctc_read) and valid[1].get('status') == 'SPEECH'
                and compact(valid[1].get('text', '')) == '听拼写'):
            try:
                evidence = await self._optional_native(ctc_read, pcm, timeout=1.5)
            except Exception:
                evidence = {'status': 'UNAVAILABLE'}
            accepted = (isinstance(evidence, dict) and evidence.get('status') == 'SPEECH'
                        and compact(evidence.get('text', '')) == '听拼写')
            if accepted:
                # The contextual stream can prefer spelling even when the
                # complete original utterance really says dictation. Its Qwen
                # weights and the free Qwen weights are ONE model. Require
                # unprompted Qwen AND independent Paraformer to hear the whole
                # spelling request too; preserve every original sample/word
                # and the existing CTC thresholds. Missing or conflicting
                # readbacks cannot authorize a different request.
                independent = await self._unprompted_learning_reads(pcm)
                accepted = (len(independent) == 2 and all(
                    item.get('status') == 'SPEECH' and compact(item.get('text', '')) == '听拼写'
                    for item in independent))
        return {**parsed,
                **({'content': valid[1]['text'], 'language': 'zh',
                    'source': 'COMPETING_DICTIONARY_ACOUSTIC_AGREEMENT'} if accepted
                   else {'_learningControlUnclear': True}),
                '_learningAcousticDiagnostic': {
                    'scope': 'dictation_spelling_ambiguity', 'primary': parsed.get('content', ''),
                    'secondary': independent[0].get('text', '') if independent else valid[1].get('text', ''),
                    'third': independent[1].get('text', '') if len(independent) > 1 else valid[0].get('text', ''),
                    'contextReadback': valid[1].get('text', ''),
                    'constrainedReadback': valid[0].get('text', ''),
                    'status': 'CONFIRMED' if accepted else 'UNRESOLVED',
                    'ctcEvidence': evidence,
                    'unprompted': bool(independent), 'contextAndUnpromptedQwenShareWeights': True,
                    'acousticPath': 'PRIMARY_CTC_AND_TWO_UNPROMPTED_READERS' if independent else
                                    'PRIMARY_CTC_AND_CONTEXT_REJECTED' if evidence else 'PRIMARY_CTC_UNAVAILABLE',
                    'fixedUiContextSha256': CONTEXT_SHA256,
                    'fixedVocabularySha256': valid[0].get('fixedVocabularySha256', '')}}

    async def _review_short_phonics_control(self, pcm, parsed, playback):
        """Recover a lost syllable only from two independent complete readings."""
        from core.utils.english_learning_asr import short_phonics_review_candidate, short_phonics_readback_agreement
        unprompted = getattr(getattr(getattr(self, '_english_lookup', None), 'verifier', None), 'read_speech', None)
        expert = getattr(getattr(self, '_phonics_form_reader', None), 'read_speech', None)
        if (getattr(self, 'language', '') not in ('zh', 'zh-cn', 'zh_cn')
                or not isinstance(parsed, dict) or parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')
                or not isinstance(pcm, bytes) or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES
                or not callable(unprompted)
                or not short_phonics_review_candidate(parsed.get('content', ''), playback)):
            return parsed
        without_form_reader = not callable(expert)
        if without_form_reader:
            # The form recognizer is optional. Its absence must not disable
            # the two existing independent unprompted readers. They receive
            # the identical whole recording and must both hear the exact
            # complete phonics request; a primary sound-alike is never an alias.
            reviews = await self._unprompted_learning_reads(pcm)
        else:
            reviews = await asyncio.gather(
                self._optional_native(unprompted, pcm, timeout=2.5),
                self._optional_native(expert, pcm, timeout=3.0), return_exceptions=True)
        if len(reviews) != 2 or any(not isinstance(row, dict) or row.get('status') != 'SPEECH' for row in reviews):
            return parsed
        other, form = (row.get('text', '') for row in reviews)
        from core.utils.english_lookup import english_audio_kind
        from core.utils.learning_command_review import compact
        from core.utils.english_learning_asr import unprompted_dictionary_control_candidate
        selected = (other if compact(other) == compact(form) == '听拼读' else None) if without_form_reader else (
            short_phonics_readback_agreement(parsed.get('content', ''), other, form))
        if (not without_form_reader and selected is None and len(compact(other)) == 3
                and compact(other) == compact(form) and english_audio_kind(other) == 'spell'
                and unprompted_dictionary_control_candidate(parsed.get('content', ''), playback)):
            # This pre-review authorizes phonics only. Let the existing Qwen
            # plus Paraformer path independently confirm a spelling request;
            # the FireRed spelling read is evidence for handoff, not authority.
            reviewed = await self._review_unrelated_dictionary_control(pcm, parsed, playback)
            if (isinstance(reviewed, dict)
                    and reviewed.get('source') == 'UNPROMPTED_DICTIONARY_CONTROL_AGREEMENT'
                    and english_audio_kind(reviewed.get('content', '')) == 'spell'):
                return {**reviewed, '_learningAcousticDiagnostic': {
                    **reviewed.get('_learningAcousticDiagnostic', {}),
                    'shortPhonicsHandoff': {'qwenText': other, 'independentFormText': form,
                                           'unprompted': True, 'completeOriginalPcm': True}}}
        original_agreement = compact(parsed.get('content', '')).casefold() == compact(other).casefold()
        unclear = selected is None and (not original_agreement
                    or any(english_audio_kind(text) == 'phonics' for text in (other, form)))
        return {**parsed,
                **({'content': selected, 'language': 'zh', 'source': (
                    'UNPROMPTED_SHORT_PHONICS_CONSENSUS' if without_form_reader else 'INDEPENDENT_SHORT_PHONICS_REVIEW')} if selected else {}),
                **({'_learningControlUnclear': True} if unclear else {}),
                '_learningAcousticDiagnostic': {'scope': 'english_short_phonics', 'primary': parsed.get('content', ''),
                    'secondary': other, 'third': form, 'status': 'FORM_VERIFIED' if selected else 'CONFLICT' if unclear else 'NO_AGREEMENT',
                    'unprompted': True, 'completeOriginalPcm': True,
                    'readers': 'QWEN_AND_PARAFORMER' if without_form_reader else 'QWEN_AND_FORM'}}

    async def _review_unrelated_dictionary_control(self, pcm, parsed, playback):
        from core.utils.english_learning_asr import unprompted_dictionary_control_candidate, unprompted_dictionary_control_agreement
        if (not isinstance(parsed, dict) or not isinstance(pcm, bytes) or len(pcm)%2
                or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES
                or parsed.get('event', '') not in ('','Speech','Speech_Noise')
                or not unprompted_dictionary_control_candidate(parsed.get('content',''),playback)):
            return parsed
        reads=await self._unprompted_learning_reads(pcm)
        if len(reads)!=2 or any(row.get('status')!='SPEECH' for row in reads):
            return parsed
        control=unprompted_dictionary_control_agreement(parsed.get('content',''),*(row.get('text','') for row in reads))
        if not control:
            return parsed
        return {**parsed,'content':control,'language':'zh','source':'UNPROMPTED_DICTIONARY_CONTROL_AGREEMENT',
            '_learningAcousticDiagnostic':{'scope':'english_learning_control','primary':parsed.get('content',''),
                'secondary':reads[0]['text'],'third':reads[1]['text'],'status':'CONSENSUS','unprompted':True}}

    async def _recognize_english_learning(self, pcm, parsed, playback):
        from core.utils.english_learning_asr import english_control_candidate, confirmed_english_control, CONTEXT_SHA256, DAILY_WRITING_CONFUSERS
        from core.utils.english_lookup import english_audio_kind
        decoder = getattr(self, '_english_learning', None)
        if (decoder is None or self.language not in ('zh', 'zh-cn', 'zh_cn')
                or not isinstance(parsed, dict) or not isinstance(pcm, bytes)
                or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES
                or parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')
                or not english_control_candidate(parsed.get('content', ''), playback)):
            return parsed
        primary = parsed.get('content', '')
        from core.utils.learning_command_review import compact
        try:
            review = await self._optional_native(decoder.read_speech, pcm, timeout=3.5)
            secondary = review.get('text', '')
            accepted = review.get('status') == 'SPEECH' and confirmed_english_control(primary, secondary)
            status = 'CONFIRMED' if accepted else review.get('status', 'UNAVAILABLE')
        except Exception as error:
            secondary, accepted = '', False
            status = ('TIMEOUT' if isinstance(error, asyncio.TimeoutError) else
                      'BUSY' if isinstance(error, RecognitionBusy) else 'UNAVAILABLE')
        if accepted:
            clarified = await self._review_phonics_form(pcm, parsed, playback, secondary)
            if clarified is not None:
                return clarified
            if english_audio_kind(secondary) == 'spell' and english_audio_kind(primary) is None:
                from core.utils.english_learning_asr import confirmed_spelling_readbacks
                spelling_reads = await self._unprompted_learning_reads(pcm)
                confirmed = confirmed_spelling_readbacks(primary, secondary, spelling_reads)
                return {**parsed,
                        **({'content': secondary, 'language': 'zh',
                            'source': 'UNPROMPTED_SPELLING_CONTROL_REVIEW'} if confirmed
                           else {'_learningControlUnclear': True}),
                        '_learningAcousticDiagnostic': {'scope': 'english_spelling_control',
                            'primary': primary, 'contextReadback': secondary,
                            'secondary': spelling_reads[0].get('text', '') if spelling_reads else '',
                            'third': spelling_reads[1].get('text', '') if len(spelling_reads) > 1 else '',
                            'readbacks': spelling_reads, 'status': 'CONFIRMED' if confirmed else 'UNRESOLVED',
                            'unprompted': True, 'completeOriginalPcm': True,
                            'contextAndUnpromptedQwenShareWeights': True}}
        if status in ('SPEECH', 'CONFIRMED') and compact(primary) != compact(secondary):
            original = await self._review_original_english_control(pcm, parsed, playback, secondary)
            if original is not None:
                return original
        if not accepted:
            rescued = await self._review_compact_english_control(pcm, parsed, playback, secondary)
            if rescued is not None:
                return rescued
        recovery=[]
        from core.utils.english_learning_asr import control_recovery_readback_allowed, confirmed_unprompted_control, unprompted_dictionary_control_agreement
        if (not accepted and not english_audio_kind(primary) and compact(primary) not in DAILY_WRITING_CONFUSERS
                and control_recovery_readback_allowed(primary, secondary)):
            recovery=await self._unprompted_learning_reads(pcm)
            agreement=(unprompted_dictionary_control_agreement(primary,*(item.get('text','') for item in recovery))
                       if len(recovery)==2 and all(item.get('status')=='SPEECH' for item in recovery) else None)
            if (len(recovery)==2 and all(item.get('status')=='SPEECH' for item in recovery)
                    and (agreement or confirmed_unprompted_control(primary,*(item.get('text','') for item in recovery)))):
                return {**parsed,'content':agreement or recovery[0]['text'],'language':'zh',
                        'source':'UNPROMPTED_ENGLISH_CONTROL_CONSENSUS',
                        '_learningAcousticDiagnostic':{'primary':primary,'secondary':recovery[0]['text'],
                            'third':recovery[1]['text'],'contextReadback':secondary,'scope':'english_learning_control',
                            'status':'CONSENSUS','unprompted':True}}
        # An independently retained daily-writing statement stays a child's
        # statement. Only an actual decoded command may replace this confuser.
        primary_action=english_audio_kind(primary)
        # A valid-looking primary can itself be the mistaken decode of
        # "听听写" or a negated command. A complete conflicting readback must
        # ask again, rather than execute that first interpretation anyway.
        conflict=bool(not accepted and primary_action and status=='SPEECH' and compact(secondary)
                      and english_audio_kind(secondary)!=primary_action)
        daily_conflict=bool(not accepted and compact(primary) in DAILY_WRITING_CONFUSERS
                            and status=='SPEECH' and compact(secondary)
                            and compact(secondary)!=compact(primary))
        unclear = (conflict or daily_conflict
                   or (not accepted and not primary_action and compact(primary) not in DAILY_WRITING_CONFUSERS))
        if conflict:
            status='CONFLICT'
        elif daily_conflict:
            status='DAILY_WRITING_CONFLICT'
        return {**parsed, **({'content': secondary, 'language': 'zh',
                'source': 'QWEN3_ENGLISH_LEARNING_CONTEXT_REVIEW'} if accepted else {}),
                **({'_learningControlUnclear': True} if unclear else {}),
                '_learningAcousticDiagnostic': {'primary': primary, 'secondary': secondary,
                    'scope': 'english_learning_control', 'status': status,
                    **({'recovery':recovery} if recovery else {}),
                    'fixedUiContextSha256': CONTEXT_SHA256}}

    async def _review_phonics_form(self, pcm, parsed, playback, context_readback):
        """Choose a form actually heard by an independent unprompted model.

        This refines an existing phonics intent, never creates another action
        from a proper name, dictation, negation, question or background sound.
        The original transcript and every complete read remain in diagnostics.
        """
        from core.utils.english_learning_asr import english_control_candidate, recovery_readback_allowed
        from core.utils.english_lookup import english_audio_kind
        from core.utils.learning_command_review import compact
        primary = parsed.get('content', '') if isinstance(parsed, dict) else ''
        expert = getattr(getattr(self, '_phonics_form_reader', None), 'read_speech', None)
        unprompted = getattr(getattr(getattr(self, '_english_lookup', None), 'verifier', None), 'read_speech', None)
        if (getattr(self, 'language', '') not in ('zh', 'zh-cn', 'zh_cn')
                or not isinstance(parsed, dict) or parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')
                or not re.fullmatch(r'[\u3400-\u9fff]{3}', compact(primary))
                or not english_control_candidate(primary, playback)
                or english_audio_kind(primary) not in (None, 'phonics')
                or english_audio_kind(context_readback) != 'phonics'
                or (compact(primary) == compact(context_readback) and compact(primary) != '听听读')
                or not isinstance(pcm, bytes) or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES):
            return None

        def unresolved(reason, reviews=()):
            # A missing/busy expert cannot silently downgrade an ambiguous
            # correction to a single contextual read. Already valid primary
            # phonics wording can remain unchanged; it must not acquire the
            # contextual model's different spelling without complete evidence.
            texts = [row.get('text', '') if isinstance(row, dict) else '' for row in reviews]
            counter = any(isinstance(row, dict) and row.get('status') == 'SPEECH' and compact(row.get('text', ''))
                          and (not recovery_readback_allowed(row['text'])
                               or (english_audio_kind(row['text']) and english_audio_kind(row['text']) != 'phonics'))
                          for row in reviews)
            retain = english_audio_kind(primary) == 'phonics' and not counter
            return {**parsed,
                    **({'source': 'ORIGINAL_PHONICS_CONTROL_RETAINED'} if retain
                       else {'_learningControlUnclear': True}),
                    '_learningAcousticDiagnostic': {'scope': 'english_phonics_form', 'primary': primary,
                        'secondary': texts[0] if texts else '', 'third': texts[1] if len(texts) > 1 else '',
                        'contextReadback': context_readback, 'reviewReason': reason,
                        'status': 'PRIMARY_RETAINED' if retain else 'UNRESOLVED',
                        'completeOriginalPcm': True}}

        if not all(callable(read) for read in (expert, unprompted)):
            original = await self._review_original_english_control(pcm, parsed, playback, context_readback)
            if original is not None:
                return original
            return unresolved('READER_UNAVAILABLE')
        reviews = await asyncio.gather(
            self._optional_native(unprompted, pcm, timeout=2.5),
            self._optional_native(expert, pcm, timeout=3.0), return_exceptions=True)
        if any(not isinstance(row, dict) or row.get('status') != 'SPEECH' for row in reviews):
            return unresolved('INCOMPLETE_EVIDENCE', reviews)
        other, form = (row.get('text', '') for row in reviews)
        conflict = any(compact(text) and (not recovery_readback_allowed(text)
                       or (english_audio_kind(text) and english_audio_kind(text) != 'phonics'))
                       for text in (other, form))
        selected = None
        complementary = False
        ctc_evidence = None
        if not conflict and len(compact(other)) == 3 and english_audio_kind(other) == 'phonics':
            if compact(form) == '听拼读':
                selected = form
            elif (compact(form) == '拼读' and compact(primary).startswith('听')
                  and english_audio_kind(primary) is None and compact(other).startswith('听')):
                # The primary and free read both retain the complete three
                # syllable frame. The independent expert hears the complete
                # command 拼读; restore only the 听 actually heard in both
                # other reads. No expected transcript or cropped PCM is used.
                selected = compact(primary)[0] + compact(form)
                complementary = True
            elif (compact(other) in ('听拼读', '听听读')
                  and compact(form) in (compact(other), compact(other)[1:])
                  and english_audio_kind(form) == 'phonics'):
                # 听读 / 听听读 and 拼读 / 听拼读 are complete commands with
                # an optional leading 听. Preserve the actual full Qwen read;
                # never construct a word from a fragment or a target label.
                selected = other
        if conflict:
            from core.utils.english_learning_asr import DAILY_READING_CONFUSERS, primary_ctc_independent_phonics
            ctc = getattr(getattr(self, '_dictionary_ctc_reader', None), 'read_speech', None)
            if (compact(other) in DAILY_READING_CONFUSERS and compact(form) == '听拼读'
                    and callable(ctc)):
                try:
                    ctc_evidence = await self._optional_native(ctc, pcm, timeout=1.5)
                except (asyncio.TimeoutError, RecognitionBusy):
                    ctc_evidence = {'status': 'UNAVAILABLE'}
                except Exception:
                    ctc_evidence = {'status': 'UNAVAILABLE'}
                selected = primary_ctc_independent_phonics(primary, context_readback, other, form, ctc_evidence)
        confirmed = selected is not None
        original_agreement = (confirmed and compact(primary) == compact(other) == compact(selected))
        if not confirmed and not conflict:
            return unresolved('FORM_NOT_CONFIRMED', reviews)
        return {**parsed,
                **({'content': selected, 'language': 'zh',
                    'source': ('UNPROMPTED_PRIMARY_CONTROL_AGREEMENT' if original_agreement
                               else 'INDEPENDENT_PHONICS_FORM_REVIEW')} if confirmed
                   else {'_learningControlUnclear': True}),
                '_learningAcousticDiagnostic': {'scope': 'english_phonics_form', 'primary': primary,
                    'secondary': other, 'third': form, 'contextReadback': context_readback,
                    'status': ('CTC_FORM_VERIFIED' if ctc_evidence and confirmed else
                               'ORIGINAL_VERIFIED' if original_agreement else
                               'COMPLEMENTARY_FORM_VERIFIED' if complementary else 'FORM_VERIFIED') if confirmed else 'CONFLICT',
                    'unprompted': True, 'completeOriginalPcm': True,
                    **({'ctcEvidence': ctc_evidence, 'acousticPath': 'PRIMARY_CTC_AND_INDEPENDENT_FIRERED'}
                       if ctc_evidence is not None else {})}}

    async def _review_original_english_control(self, pcm, parsed, playback, context_readback):
        """A biased context read cannot replace two matching complete reads.

        Qwen's unprompted and contextual streams share weights. Their agreement
        is not counted as two independent models; SenseVoice's primary and the
        unprompted Qwen read must match the whole original utterance exactly.
        """
        from core.utils.english_learning_asr import english_control_candidate, recovery_readback_allowed
        from core.utils.english_lookup import english_audio_kind
        from core.utils.learning_command_review import compact
        read = getattr(getattr(getattr(self, '_english_lookup', None), 'verifier', None), 'read_speech', None)
        primary = parsed.get('content', '') if isinstance(parsed, dict) else ''
        action = english_audio_kind(primary)
        context_action = english_audio_kind(context_readback)
        if (getattr(self, 'language', '') not in ('zh', 'zh-cn', 'zh_cn')
                or not isinstance(parsed, dict) or parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')
                or not callable(read) or action not in {'phonics', 'spell'}
                or not english_control_candidate(primary, playback)
                or not compact(context_readback) or not recovery_readback_allowed(context_readback)
                or (context_action and context_action != action)
                or not isinstance(pcm, bytes) or len(pcm) % 2
                or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES):
            return None
        try:
            review = await self._optional_native(read, pcm, timeout=2.5)
        except Exception:
            return None
        if not isinstance(review, dict) or review.get('status') != 'SPEECH':
            return None
        text = review.get('text', '')
        matched = bool(compact(text) and compact(text) == compact(primary))
        # Only a complete explicit competing request can veto an otherwise
        # accepted form. Unknown near-phonetic words keep the existing review.
        conflict = bool(compact(text) and (not recovery_readback_allowed(text)
                        or (english_audio_kind(text) and english_audio_kind(text) != action)))
        if not matched and not conflict:
            return None
        return {**parsed,
                **({'source': 'UNPROMPTED_PRIMARY_CONTROL_AGREEMENT'} if matched
                   else {'_learningControlUnclear': True}),
                '_learningAcousticDiagnostic': {'scope': 'english_learning_control', 'primary': primary,
                    'secondary': text, 'contextReadback': context_readback,
                    'status': 'CONSENSUS' if matched else 'CONFLICT', 'unprompted': True,
                    'wholeOriginalTranscriptRetained': matched, 'contextAndUnpromptedShareWeights': True}}

    async def _review_compact_english_control(self, pcm, parsed, playback, previous_readback):
        from core.utils.english_learning_asr import english_control_candidate, recovery_readback_allowed, control_recovery_readback_allowed, COMPACT_CONTEXT_SHA256
        from core.utils.learning_command_review import compact
        ctc = getattr(getattr(self, '_dictionary_ctc_reader', None), 'read_speech', None)
        reader = getattr(getattr(self, '_english_compact_control', None), 'read_speech', None)
        primary = parsed.get('content', '')
        if (not callable(ctc) or not callable(reader) or not english_control_candidate(primary, playback)
                or not re.fullmatch(r'[\u3400-\u9fff]{3}', compact(primary))
                or not recovery_readback_allowed(primary) or not control_recovery_readback_allowed(primary, previous_readback)):
            return None
        try:
            evidence = await self._optional_native(ctc, pcm, timeout=1.5)
            if (isinstance(evidence, dict) and evidence.get('status') == 'UNRESOLVED'
                    and evidence.get('unpromptedAgreementRequired') is True
                    and evidence.get('reviewCandidate') in {'听拼读','听拼写'}):
                independent = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None)
                if not callable(independent):
                    return None
                review = await self._optional_native(independent, pcm, timeout=2.5)
                if review.get('status') != 'SPEECH' or compact(review.get('text','')) != evidence['reviewCandidate']:
                    return None
                return {**parsed, 'content': evidence['reviewCandidate'], 'language': 'zh',
                    'source': 'CTC_UNPROMPTED_ENGLISH_CONTROL_REVIEW',
                    '_learningAcousticDiagnostic': {'scope':'english_learning_control','primary':primary,
                        'secondary':review['text'],'contextReadback':previous_readback,'ctcEvidence':evidence,
                        'status':'CONFIRMED','unprompted':True}}
            if not isinstance(evidence, dict) or evidence.get('status') != 'SPEECH' or evidence.get('text') not in {'听拼写', '听拼读'}:
                return None
            review = await self._optional_native(reader, pcm, timeout=2.5)
            if review.get('status') != 'SPEECH' or compact(review.get('text', '')) != evidence['text']:
                return None
            return {**parsed, 'content': evidence['text'], 'language': 'zh',
                    'source': 'CTC_COMPACT_ENGLISH_CONTROL_REVIEW',
                    '_learningAcousticDiagnostic': {'scope': 'english_learning_control', 'primary': primary,
                        'secondary': review['text'], 'contextReadback': previous_readback, 'ctcEvidence': evidence,
                        'status': 'CONFIRMED', 'fixedUiContextSha256': COMPACT_CONTEXT_SHA256}}
        except Exception:
            return None

    async def _recognize_chinese_learning(self, pcm, parsed, playback):
        from core.utils.chinese_learning_asr import chinese_learning_context, confirmed_learning_control, learning_control_conflict, unclear_control_boundary, pet_feed_candidate, MAX_PCM_BYTES
        from core.utils.learning_command_review import explicit_lookup_target
        decoder = getattr(self, '_chinese_learning', None)
        if (decoder is None or self.language not in ('zh', 'zh-cn', 'zh_cn')
                or not (chinese_learning_context(playback) or
                        (playback is not None and not getattr(playback,'client_is_speaking',True)
                         and isinstance(parsed,dict) and pet_feed_candidate(parsed.get('content',''))))
                or not isinstance(pcm, bytes)
                or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_PCM_BYTES
                or (isinstance(parsed, dict) and (parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')
                    or explicit_lookup_target(parsed.get('content', '')) is not None))):
            return parsed
        try:
            # Reuse the unprompted model on the whole recording. A bounded
            # food-shaped utterance may request review outside a lesson;
            # neither its spelling nor the expected command is sent to it.
            result = await self._optional_native(decoder.read_speech, pcm, timeout=2.5)
            text = result.get('text', '')
            if result.get('status') != 'SPEECH' or not isinstance(text, str) or not text.strip():
                return parsed
            primary = parsed.get('content', '') if isinstance(parsed, dict) else str(parsed or '')
            if learning_control_conflict(primary, text):
                return {**parsed, '_learningControlUnclear': True,
                        '_learningAcousticDiagnostic': {'primary': primary, 'secondary': text,
                            'scope': 'chinese_learning_control', 'status': 'CONFLICT',
                            'unprompted': True, 'completeOriginalPcm': True}}
            if not confirmed_learning_control(primary, text):
                from core.utils.chinese_learning_asr import pinyin_fallback_candidate
                from core.utils.learning_intents import learning_action
                unprompted = getattr(getattr(getattr(self, '_english_lookup', None), 'verifier', None), 'read_speech', None)
                if callable(unprompted) and pinyin_fallback_candidate(primary, text, playback):
                    reviewed = await self._optional_native(unprompted, pcm, timeout=2.5)
                    if (reviewed.get('status') == 'SPEECH' and learning_action('pinyin', reviewed.get('text', ''))
                            and confirmed_learning_control(primary, reviewed['text'])):
                        return {**parsed, 'content': reviewed['text'], 'language': 'zh',
                            'source': 'UNPROMPTED_PINYIN_CONTROL_REVIEW',
                            '_learningAcousticDiagnostic': {'primary': primary, 'secondary': text,
                                'third': reviewed['text'], 'scope': 'chinese_learning_control',
                                'status': 'CONFIRMED', 'unprompted': True}}
                if isinstance(parsed, dict) and unclear_control_boundary(primary, text):
                    return {**parsed, '_learningControlUnclear': True,
                            '_learningAcousticDiagnostic': {'primary': primary, 'secondary': text,
                                'scope': 'chinese_learning_control', 'status': 'DROPPED_WORDS'}}
                return parsed
            return {'content': text, 'language': 'zh', 'event': 'Speech',
                    'source': 'PARAFORMER_LEARNING_CONTROL_REVIEW',
                    '_learningAcousticDiagnostic': {'primary': primary, 'secondary': text,
                        'scope': 'chinese_learning_control', 'status': 'CONFIRMED'}}
        except Exception:
            return parsed

    async def _review_lookup_target(self, pcm, parsed):
        from core.utils.learning_command_review import explicit_lookup_target, compact, confirmed_lookup_consensus, redundant_character_lookup
        from core.utils.learning_intents import normalize_learning
        # A short command can share its endpoint with earlier room speech.
        # Use the verifier's bounded complete-utterance limit; never crop to
        # the expected word or silently skip review at an arbitrary five seconds.
        if (not isinstance(parsed, dict) or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES
                or parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise')):
            return parsed
        primary = parsed.get('content', '')
        target = explicit_lookup_target(primary)
        verifier = getattr(getattr(self, '_english_lookup', None), 'verifier', None)
        read = getattr(verifier, 'read_speech', None)
        if target is None or not callable(read):
            return parsed
        try:
            review = await self._optional_native(read, pcm, timeout=2.5)
            secondary = review.get('text', '')
            if review.get('status') != 'SPEECH' or not compact(secondary):
                return parsed
            agrees = explicit_lookup_target(secondary) == target
            third = {'status': 'UNAVAILABLE'}
            chinese_read = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None)
            if not agrees and callable(chinese_read):
                try:
                    third = await self._optional_native(chinese_read, pcm, timeout=2.5)
                except Exception:
                    pass  # A failed third reader cannot erase the known disagreement.
                second_target = explicit_lookup_target(secondary)
                formatted_target=second_target
                if (formatted_target is None and re.match(r'(?:查询|查一下|查汉字|查字|查词)',
                        normalize_learning(compact(secondary)))):
                    # Compare punctuation only; preserve every spoken word.
                    formatted_target=explicit_lookup_target(re.sub(r'[：:“”‘’「」『』\"\x27]','',secondary))
                secondary_boundary=bool(re.search(r'不|没|别|勿|莫|无|未|非|取消|停止|暂停',compact(secondary)))
                if (third.get('status') == 'SPEECH' and len(target) >= 2
                        and not secondary_boundary
                        and explicit_lookup_target(third.get('text', '')) == target
                        and ((compact(third.get('text',''))==compact(primary)
                              and formatted_target is not None
                              and (len(formatted_target)<=len(target) or redundant_character_lookup(primary)))
                             or (second_target is not None and len(second_target) == len(target)
                                 and sum(a != b for a, b in zip(target, second_target)) == 1))):
                    # The primary and a separate complete Chinese read agree.
                    # Keep that original text; one differing reader cannot veto
                    # this pair. Bare single-character ambiguities still clarify.
                    confirmed = {**parsed, '_learningAcousticDiagnostic': {
                        'primary': primary, 'secondary': secondary, 'third': third['text'],
                        'scope': 'lookup_target', 'status': 'PRIMARY_CONFIRMED'}}
                    confirmed.pop('_lookupTargetUnclear', None)
                    return confirmed
                if (third.get('status') == 'SPEECH'
                        and confirmed_lookup_consensus(primary, secondary, third.get('text', ''))):
                    confirmed = {**parsed, 'content': secondary, 'source': 'ACOUSTIC_LOOKUP_CONSENSUS',
                        '_learningAcousticDiagnostic': {'primary': primary, 'secondary': secondary,
                            'third': third['text'], 'scope': 'lookup_target', 'status': 'CONSENSUS'}}
                    confirmed.pop('_lookupTargetUnclear', None)
                    return confirmed
            # One differing decoder cannot choose a different dictionary word.
            return {**parsed, **({'_lookupTargetUnclear': True} if not agrees else {}),
                    '_learningAcousticDiagnostic': {'primary': primary, 'secondary': secondary,
                        **({'third': third.get('text', '')} if callable(chinese_read) and not agrees else {}),
                        'scope': 'lookup_target', 'status': 'AGREED' if agrees else 'UNRESOLVED'}}
        except Exception:
            return parsed  # Optional decoder availability preserves the existing path.

    async def _review_learning_control(self, pcm, parsed, playback):
        from core.utils.learning_command_review import review_scope, confirmed_review, compact, uncertain_pinyin_request, uncertain_english_pronunciation, retelling_prefix_review
        if not isinstance(parsed, dict) or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES:
            return parsed
        primary = parsed.get('content', '')
        scope = review_scope(primary, playback)
        if scope == 'retell' and parsed.get('event', '') not in ('', 'Speech', 'Speech_Noise'):
            return parsed
        unclear_pronunciation = ((uncertain_pinyin_request(primary, scope)
                                  or uncertain_english_pronunciation(primary, scope) or scope == 'retell')
                                 and parsed.get('event', '') in ('', 'Speech', 'Speech_Noise'))
        verifier = getattr(getattr(self, '_english_lookup', None), 'verifier', None)
        read = getattr(verifier, 'read_speech', None)
        if scope == 'retell':
            read = getattr(getattr(self, '_chinese_learning', None), 'read_speech', None) or read
        if scope is None:
            return parsed
        if not callable(read):
            return ({**parsed, '_learningControlUnclear': True,
                     '_learningAcousticDiagnostic': {'primary': primary, 'secondary': '',
                         'scope': scope, 'status': 'UNAVAILABLE'}} if unclear_pronunciation else parsed)
        try:
            review = await self._optional_native(read, pcm, timeout=2.5)
            secondary = review.get('text', '')
            accepted = review.get('status') == 'SPEECH' and confirmed_review(primary, secondary, scope)
            reviewed_text = retelling_prefix_review(primary, secondary) if accepted and scope == 'retell' else secondary
            third = None
            fallback = getattr(verifier, 'read_speech', None)
            if (scope == 'retell' and not accepted and review.get('status') == 'SPEECH'
                    and compact(secondary).startswith('我的复述是')
                    and callable(fallback) and fallback != read):
                # Two Chinese readers can disagree on different narrative
                # glyphs while hearing the same discourse cue. Ask the already
                # loaded, independent unprompted reader about the SAME complete
                # utterance; keep the original one-glyph body-alignment rule.
                # Only the cue may change. Never copy an inferred story answer.
                try:
                    third = await self._optional_native(fallback, pcm, timeout=4.0)
                except Exception as error:
                    third = {'status': ('TIMEOUT' if isinstance(error, (asyncio.TimeoutError, TimeoutError)) else
                                        'BUSY' if isinstance(error, RecognitionBusy) else 'UNAVAILABLE')}
                candidate = (retelling_prefix_review(primary, third.get('text', ''))
                             if third.get('status') == 'SPEECH' else None)
                if candidate is not None:
                    accepted, reviewed_text = True, candidate
            unclear = (not accepted and (unclear_pronunciation or (
                       scope in {'english', 'chinese', 'story'} and review.get('status') == 'SPEECH'
                       and compact(secondary) and compact(primary) != compact(secondary))))
            return {**parsed, **({'content': reviewed_text} if accepted else {}),
                    **({'_learningControlUnclear': True} if unclear else {}),
                    '_learningAcousticDiagnostic': {'primary': primary, 'secondary': secondary,
                        **({'third': third.get('text', ''), 'thirdStatus': third.get('status', '')}
                           if third is not None else {}),
                        'scope': scope, 'status': 'CONFIRMED' if accepted else 'UNRESOLVED'}}
        except Exception as error:
            if not unclear_pronunciation:
                return parsed  # Other requests retain their existing availability.
            status = ('TIMEOUT' if isinstance(error, asyncio.TimeoutError) else
                      'BUSY' if isinstance(error, RecognitionBusy) else 'UNAVAILABLE')
            return {**parsed, '_learningControlUnclear': True,
                    '_learningAcousticDiagnostic': {'primary': primary, 'secondary': '',
                        'scope': scope, 'status': status}}

    async def _review_reading_command(self, pcm, parsed, playback):
        from core.utils.learning_command_review import bookshelf_review_candidate
        from core.utils.learning_intents import normalize_learning
        if not isinstance(parsed, dict) or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES:
            return parsed
        primary = parsed.get('content', '').strip().rstrip('。.!！?？')
        ordinal = re.fullmatch(r'读第([123])00', primary) if getattr(playback, 'reading_library', False) else None
        if primary in BOOKSHELF_ACOUSTIC_REVIEW or bookshelf_review_candidate(primary):
            expected = {'打开书架'}
        elif ordinal:
            number = ordinal[1]
            expected = {f'读第{number}本', f'读第{"一二三"[int(number) - 1]}本'}
        else:
            return parsed
        verifier = getattr(getattr(self, '_english_lookup', None), 'verifier', None)
        read = getattr(verifier, 'read_speech', None)
        if not callable(read):
            return parsed
        try:
            # Reuse the local bilingual decoder on the same complete recording.
            # An ambiguous first pass alone cannot choose a book or open a shelf.
            review = await self._optional_native(read, pcm)
            text = review.get('text', '').strip().rstrip('。.!！?？')
            if review.get('status') == 'SPEECH' and normalize_learning(text) in expected:
                logger.bind(tag=TAG).info('阅读口令通过本地声学复核')
                return {**parsed, 'content': text}
        except Exception:
            pass  # A busy optional verifier must not drop the original result.
        return parsed

    async def enrich_lookup(self, pcm, parsed):
        english = getattr(self, '_english_lookup', None)
        isolated_letter = bool(isinstance(parsed, dict) and re.fullmatch(
            r'[A-Za-z][\s。.!！?？]*', parsed.get('content', '').strip()))
        if isolated_letter and english is None:
            return {**parsed, '_isolatedLetterUnclear': True}
        if isinstance(parsed, dict) and english is not None:
            scope = english_lookup_scope(parsed.get('content', ''))
            if scope is None:
                return parsed
            read = _mandarin_read.get()
            if scope == 'short' and read and ordinary_question(parsed, read[1], self.language):
                task, _ = read
                if task.done() and not task.cancelled() and task.exception() is None:
                    second = task.result()
                    if (isinstance(second, dict) and second.get('status') == 'SPEECH'
                            and compact(second.get('text', '')) == compact(parsed['content'])):
                        return parsed
            try:
                candidate, diagnostic = await self._optional_native(english.analyze, pcm, parsed.get('content', ''), timeout=4)
                if diagnostic:
                    enriched = {**parsed, '_englishLookupDiagnostic': diagnostic}
                    if candidate:
                        enriched['englishCandidate'] = candidate
                    primary = re.sub(r'[\s。.!！?？]+$', '', parsed.get('content', '')).lower()
                    if diagnostic.get('status') == 'ISOLATED_LETTER_UNVERIFIED':
                        # Never route a lone, unsupported letter to open chat.
                        # A verified letter remains available through explicit
                        # confirmation; independent silence stays silent.
                        enriched['_isolatedLetterUnclear'] = True
                        if diagnostic.get('bilingualStatus') in ('NO_TRANSCRIPT', 'NO_WORDS'):
                            enriched['_acousticNoWords'] = True
                        return enriched
                    english_shaped = english_word_hint(primary)
                    if (scope == 'short' and english_shaped and not candidate
                            and diagnostic.get('status') == 'NO_WORDS'
                            and diagnostic.get('bilingualStatus') == 'NO_TRANSCRIPT'):
                        # A bare English fragment with no words from either
                        # independent decoder must not start a dictionary turn
                        # over room noise or clear the current learning card.
                        enriched['_acousticNoWords'] = True
                        return enriched
                    if (english_shaped and diagnostic.get('status') != 'PRIMARY_BILINGUAL_AGREEMENT'
                            and (not candidate or candidate.get('word') != primary)):
                        enriched['englishUncertain'] = True
                    return enriched
            except (RecognitionBusy, asyncio.TimeoutError) as error:
                primary = re.sub(r'[\s。.!！?？]+$', '', parsed.get('content', '')).lower()
                return {**parsed, '_englishLookupDiagnostic': {
                    'status': 'TIMEOUT' if isinstance(error, asyncio.TimeoutError) else 'BUSY',
                    'decoder': 'optional-acoustic', 'scope': scope},
                    **({'_isolatedLetterUnclear': True} if re.fullmatch(r'[a-z]', primary) else {}),
                    **({'englishUncertain': True} if english_word_hint(primary) or scope == 'explicit' else {})}
            except Exception:
                if isolated_letter:
                    return {**parsed, '_isolatedLetterUnclear': True}
                pass  # Optional support must never discard the primary transcript.
        return parsed
