"""Bounded native control streaming and exact-span non-streaming preparation.

Vosk consumes new PCM bytes once while the user speaks. FunASR preparation is
explicitly whole-span precomputation, not a claim that its model is streaming.
Neither path publishes a turn or executes a device/education action.
"""
from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
import re
from dataclasses import dataclass, field

import numpy as np

from core.utils import asr_timing
from core.utils.fast_stop import capture_epoch, explicit_stop
from core.utils.speech_input import capture_playback, playback_echo, recognition_issue
from core.utils.playback_recognition import confirmed_playback_request, pause_captured_playback
from core.utils.speech_intents import complete_arithmetic, text_content

CONTROL_QUIET_SAMPLES = 2048  # 128 ms; full received PCM, not a guessed partial word.
MAX_CONTROL_BYTES = 160000
MAX_PREPARED_BYTES = 480000
PREPARE_STEP_BYTES = 25600  # At most one whole-span preparation per 800 ms speech.
ARITHMETIC_QUIET_SAMPLES = 5120  # 320 ms at 16 kHz.


def _stopped(conn):
    stop = getattr(conn, 'stop_event', None)
    return stop is not None and stop.is_set()


def _log(conn, kind, **fields):
    # Fixed event names/numeric fields only. Never text, PCM, IDs or a native
    # decoder's arbitrary diagnostics; logging cannot affect control behavior.
    try:
        conn.logger.bind(tag=__name__).info(
            'Incremental ASR: phase={}; audioMs={}; reused={}; pause={}',
            kind, fields.get('bytes', 0) // 32, fields.get('reused', False), fields.get('pause', False))
    except Exception:
        pass


@dataclass
class ControlStream:
    epoch: tuple
    playback: object
    reader: object
    observed: bytes = b''
    pending: list = field(default_factory=list)
    revision: int = 0
    sealed: bool = False
    disabled: bool = False
    task: object = None


def feed_incremental_control(conn, have_voice):
    factory = getattr(getattr(conn, 'asr', None), 'new_incremental_control', None)
    feed = getattr(getattr(conn, 'asr', None), 'feed_incremental_control', None)
    if (not callable(factory) or not callable(feed) or _stopped(conn)
            or getattr(conn, 'client_listen_mode', None) != 'realtime'
            or getattr(conn, 'interruption_mode', None) != 'asr'
            or not getattr(conn, 'client_is_speaking', False)
            or getattr(conn, 'client_abort', False)
            or not getattr(conn, 'client_have_voice', False)):
        return
    epoch = capture_epoch(conn)
    state = getattr(conn, 'incremental_control', None)
    if state is None or state.epoch != epoch:
        if state is not None and state.task is not None and not state.task.done():
            state.task.cancel()
        try:
            reader = factory()
        except Exception:
            return  # Optional native streaming must never break normal capture.
        if reader is None:
            return
        state = conn.incremental_control = ControlStream(
            epoch, getattr(conn, 'asr_playback_snapshot', None) or capture_playback(conn), reader)
    if state.disabled:
        return
    frames = getattr(conn, 'asr_audio', ())
    size = sum(map(len, frames))
    if size > MAX_CONTROL_BYTES:
        state.disabled = True
        if state.task is not None and not state.task.done():
            state.task.cancel()
        return
    whole = b''.join(frames)
    if not whole.startswith(state.observed):
        state.disabled = True  # Trimming/replacing a prefix must never drop a negation.
        return
    fresh_voice = have_voice or getattr(conn, 'last_is_voice', False)
    if fresh_voice:
        state.revision += 1
        if state.sealed:
            state.disabled = True  # A trailing correction invalidates a pending pause.
            return
    if state.sealed:
        return
    delta, state.observed = whole[len(state.observed):], whole
    if delta:
        state.pending.append(delta)
    final = (not fresh_voice and len(whole) >= 5760
             and getattr(conn, 'vad_silence_samples', 0) >= CONTROL_QUIET_SAMPLES)
    if final:
        state.sealed = True
    if state.task is not None and not state.task.done():
        return

    trace = asr_timing.segment(conn)

    async def run():
        try:
            while state.pending and not state.disabled:
                chunk = b''.join(state.pending)
                state.pending.clear()
                finishing, revision = state.sealed, state.revision
                if finishing:
                    with asr_timing.attempt(trace, 'control_review', state.observed, asr_timing.sample_end(conn)):
                        result = await feed(state.reader, chunk, True)
                else:
                    result = await feed(state.reader, chunk, False)
                if finishing:
                    if (state.disabled or conn.incremental_control is not state
                            or capture_epoch(conn) != epoch or revision != state.revision or _stopped(conn)
                            or recognition_issue(result, 'zh') or not explicit_stop(result)
                            or playback_echo(state.playback, result)):
                        return
                    if await pause_captured_playback(conn, state.playback):
                        _log(conn, 'NATIVE_CONTROL', bytes=len(state.observed), pause=True)
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            state.disabled = True  # Busy/failure preserves the complete final ASR.
    state.task = asyncio.create_task(run())


@dataclass
class PreparedSpan:
    epoch: tuple
    pcm: bytes
    playback: object
    task: object = None
    result: object = None
    detached: bool = False
    quiet_revision: int = -1
    final_pcm: bytes = None
    input_review: object = None
    short_arithmetic: bool = False


@dataclass
class Preparation:
    epoch: tuple
    voice_bytes: int = 0
    last_voice_bytes: int = 0
    attempts: int = 0
    revision: int = 0
    span: object = None
    quiet_attempt: int = -1


def ordinary_capture(conn, playback, *, dictionary_question=False):
    return (getattr(conn, 'client_listen_mode', None) == 'realtime'
            and getattr(conn, 'interruption_mode', None) == 'asr'
            and not getattr(conn, 'audio_input_resyncing', False)
            and not getattr(conn, 'client_is_speaking', False)
            and playback is not None and not playback.client_is_speaking
            and not getattr(playback, 'preroll_playback_reference', None)
            and not getattr(playback, 'setting_kind', None)
            and (not getattr(conn, 'education_mode', {}).get('kind')
                 or dictionary_question and conn.education_mode.get('kind') == 'dictionary'))


def quiet_suffix(conn, state, span, pcm):
    if (span is None or span.quiet_revision != state.revision
            or not ordinary_capture(conn, span.playback) or not pcm.startswith(span.pcm)):
        return None
    extra = len(pcm) - len(span.pcm)
    # The original span already contains at least 96 ms of measured quiet.
    if extra > max(0, getattr(conn, 'vad_silence_samples', 0) - 1024) * 2:
        return None
    return pcm[len(span.pcm):]


def quiet_arithmetic_tail(conn, span, suffix):
    # The probe already includes 96 ms of measured silence. Compare the new
    # audio against that noise floor as well as against the latest VAD result.
    # Short energy peaks can arrive before Silero finishes processing a window.
    if (suffix is None or len(suffix) % 2 or getattr(conn, 'last_is_voice', False)
            or not getattr(conn, '_vad_last_probability', 1.) <= .20):
        return False
    if not suffix:
        return True
    reference = np.frombuffer(span.pcm[-2048:], dtype='<i2').astype(np.float32)
    noise = np.sqrt(np.median(np.mean(reference.reshape(4, 256) ** 2, axis=1)))
    limit = float(np.clip(1.8 * noise, 112., 300.))
    tail = np.frombuffer(suffix, dtype='<i2').astype(np.float32)
    return (np.max(np.abs(tail)) <= 1200.
            and all(np.mean(tail[i:i + 160] ** 2) <= limit ** 2 for i in range(0, len(tail), 160)))


def complete_question(result, playback, language, *, review_quantity=False):
    from core.utils.speech_decision import decide_input
    from core.utils.s31_streaming_input import standalone_question
    if not result or decide_input(result, playback, language).action != 'ACCEPT':
        return False
    words = text_content(result).strip().rstrip('？?。！!，, ')
    if len(words) < 4 or re.search(r'(?:因为|然后|但是|如果|比如|就是|还是|以及|或者|还有|我想|那个|怎么|为什么|关于|的话)$', words):
        return False
    if review_quantity and re.search(
            r'(?:有|是|要|需要|用|等|经过)(?:几|多少)(?:个(?:月|小时)?|天|周|星期|年|岁|分钟|秒|米|本|种|份|人|次)$',
            words):
        return True
    return standalone_question(words) or bool(re.search(r'(?:吗|呢|对不对|是什么|在哪里|有多大|有多少)$', words)
                or re.search(r'(?:为什么|怎么样|怎么|如何|哪[个些里种]|什么时候).{2,}$', words))


def _review_quantity_on_s31(conn):
    return (str(getattr(conn, 'device_id', '')).lower() == S31_DEVICE_MAC
            and getattr(conn, 'voice_frame_ms', None) == 20)


def prepare_audio_while_speaking(conn, pcm_frame, have_voice):
    """Precompute bounded whole spans; endpoint jobs can be reused byte-for-byte.

    The provider performs its existing language/context/acoustic review. A
    speculative result can only suspend its captured playback; final actions
    still belong to normal complete-utterance dispatch and authorization.
    """
    recognize = getattr(getattr(conn, 'asr', None), 'recognize_prepared_audio', None)
    if (not callable(recognize) or _stopped(conn)
            or getattr(conn, 'client_listen_mode', None) == 'manual'
            or not getattr(conn, 'client_have_voice', False)):
        return
    epoch = capture_epoch(conn)
    state = getattr(conn, 'asr_preparation', None)
    if state is None or state.epoch != epoch:
        if (state is not None and state.span is not None and not state.span.detached
                and not state.span.task.done()):
            state.span.task.cancel()
        state = conn.asr_preparation = Preparation(epoch)
    fresh_voice = have_voice or getattr(conn, 'last_is_voice', False)
    if fresh_voice:
        state.voice_bytes += len(pcm_frame)
        state.revision += 1
    # The finalized turn enters the ordered ASR dispatcher below the VAD.
    # Starting the same PCM here as a 2.5s probe can time out and decode it again.
    if getattr(conn, 'client_voice_stop', False):
        return
    size = sum(map(len, getattr(conn, 'asr_audio', ())))
    if not 5760 <= size <= MAX_PREPARED_BYTES:
        return
    playback = getattr(conn, 'asr_playback_snapshot', None)
    quiet = getattr(conn, 'vad_silence_samples', 0)
    ordinary = ordinary_capture(conn, playback)
    indexed_duplex = getattr(conn, 'welcome_msg', {}).get('features', {}).get('urgent_barge_in') is True
    short_arithmetic = ordinary and indexed_duplex
    quiet_probe = (ordinary and not fresh_voice
                   and quiet >= 1536 and state.quiet_attempt != state.revision)
    previous = state.span
    arithmetic_ready = (short_arithmetic and not fresh_voice
                        and quiet >= ARITHMETIC_QUIET_SAMPLES
                        and previous is not None and previous.short_arithmetic
                        and previous.quiet_revision == state.revision)
    # The indexed S31 path only commits a short endpoint for an exact
    # arithmetic intent. Other questions can pre-review without closing capture.
    adaptive = (ordinary and not indexed_duplex and not fresh_voice and quiet >= 4096
                and previous is not None and previous.result is not None
                and previous.quiet_revision == state.revision
                and complete_question(previous.result, previous.playback, getattr(conn.asr, 'language', 'auto')))
    # For child dialogue, reserve the decoder for the first pause that
    # can also start INPUT review. Other callers can still use a mid-word
    # preparation on an explicit stop with byte-identical final PCM.
    if (ordinary and getattr(conn, 'pet_settings', {}).get('bound') is True
            and not (quiet_probe or adaptive or arithmetic_ready)):
        return
    if not (adaptive or arithmetic_ready) and (state.attempts >= 3 or
            (not quiet_probe and (ordinary and state.attempts >= 1
                                  or state.voice_bytes - state.last_voice_bytes < PREPARE_STEP_BYTES))):
        return
    pcm = b''.join(conn.asr_audio)
    suffix = quiet_suffix(conn, state, previous, pcm)
    if arithmetic_ready and quiet_arithmetic_tail(conn, previous, suffix):
        previous.final_pcm = pcm
        conn.client_voice_stop = True
        asr_timing.alternate_endpoint(conn, 'SHORT_ARITHMETIC')
        _log(conn, 'SHORT_ARITHMETIC_ENDPOINT', bytes=len(pcm), reused=True)
        return
    if adaptive and suffix is not None:
        # VAD has measured a pause. A new non-zero suffix still gets full final ASR.
        # An audible ending or the undigested part of a Silero window vetoes the cut.
        tail = pcm[-2048:]
        if tail and max(map(abs, memoryview(tail).cast('h'))) <= 128:
            conn.client_voice_stop = True
            asr_timing.alternate_endpoint(conn, 'SHORT_QUESTION')
    if adaptive or arithmetic_ready or state.attempts >= 3:
        return
    if previous is not None and (not previous.task.done() or previous.pcm == pcm or
            (suffix is not None and not suffix.strip(bytes(1)))):
        return
    state.attempts += 1
    state.last_voice_bytes = state.voice_bytes
    playback = getattr(conn, 'asr_playback_snapshot', None) or capture_playback(conn)
    span = state.span = PreparedSpan(epoch, pcm, playback)
    trace, end = asr_timing.segment(conn), asr_timing.sample_end(conn)
    revision = state.revision
    if quiet_probe:
        state.quiet_attempt = revision
        span.quiet_revision = revision
    arithmetic_probe = short_arithmetic and quiet_probe and 12800 <= state.voice_bytes <= 64000

    async def run():
        try:
            from core.utils.speech_decision import decide_input
            with asr_timing.attempt(trace, 'candidate', pcm, end):
                result = await recognize(pcm, conn.session_id, playback)
            if not isinstance(result, dict) or result.get('_asrStatus') == 'BUSY':
                return None
            span.result = result
            text = text_content(result)
            language = getattr(conn.asr, 'language', 'auto')
            span.short_arithmetic = (arithmetic_probe and complete_arithmetic(text)
                                     and decide_input(result, playback, language).action == 'ACCEPT')
            if (span.quiet_revision == state.revision and state.span is span and not span.detached
                    and span.input_review is None
                    and capture_epoch(conn) == epoch and not _stopped(conn)
                    and ordinary_capture(conn, playback)
                    and (span.short_arithmetic or complete_question(
                        result, playback, language, review_quantity=_review_quantity_on_s31(conn)))):
                from core.utils.early_input_review import start
                span.input_review = start(conn, text, allow_arithmetic=span.short_arithmetic)
                if span.short_arithmetic:
                    _log(conn, 'SHORT_ARITHMETIC_CANDIDATE', bytes=len(pcm))
            if (not span.detached and conn.asr_preparation is state and state.span is span
                    and capture_epoch(conn) == epoch and state.revision == revision and not _stopped(conn)
                    and decide_input(result, playback, language).action == 'ACCEPT'
                    and confirmed_playback_request(result, playback)):
                paused = await pause_captured_playback(conn, playback)
                _log(conn, 'PREPARED_REQUEST', bytes=len(pcm), pause=paused)
            return result
        except asyncio.CancelledError:
            raise
        except Exception:
            return None
    span.task = asyncio.create_task(run())


def invalidate_preparation(conn, epoch, reason):
    state = getattr(conn, 'asr_preparation', None)
    if state is None or state.epoch != epoch:
        return
    conn.asr_preparation = None
    cancel_unused_preparation(state.span, asr_timing.segment(conn), reason)


def cancel_unused_preparation(span, trace, reason):
    if span is not None and not span.detached and not span.task.done():
        span.task.cancel()  # A running native call keeps its slot until return.
        if trace is not None:
            trace.event('CANDIDATE_INVALIDATED', reason=reason)


def prepared_endpoint(conn, pcm, utterance=None):
    state = getattr(conn, 'asr_preparation', None)
    span = state.span if state is not None and state.epoch == capture_epoch(conn) else None
    suffix = quiet_suffix(conn, state, span, pcm) if span is not None else None
    matching_context = span is not None and (utterance is None or span.playback == utterance.playback)
    if matching_context and (span.final_pcm == pcm or span.pcm == pcm
                             or suffix is not None and not suffix.strip(bytes(1))):
        span.final_pcm = pcm
        span.detached = True  # Its ordered final recognition now owns this job.
        return span
    if span is not None and utterance is not None:
        if matching_context and suffix is not None and span.input_review is not None:
            # A nonzero tail gets a new full decode. The earlier INPUT review
            # can follow it only if the final text and review scope still match.
            utterance.prepared_input_review = span.input_review
        cancel_unused_preparation(span, getattr(utterance, 'asr_timing', None), 'FINAL_INPUT_CHANGED')
    return None


async def reuse_prepared_audio(conn, utterance, pcm, playback):
    span = getattr(utterance, 'prepared_audio', None)
    if (span is None or (span.final_pcm if span.final_pcm is not None else span.pcm) != pcm or span.playback != playback
            or span.epoch[0] != getattr(utterance, 'generation', None)
            or span.epoch[0] != getattr(conn, 'audio_input_generation', 0) or _stopped(conn)):
        return None
    asr_timing.prepared_reuse(span)
    try:
        result = await asyncio.shield(span.task)
    except (asyncio.CancelledError, Exception):
        # Preserve cancellation of this final recognition; only an abandoned
        # preparation may fall back to normal complete decoding.
        if not span.task.cancelled():
            raise
        return None
    if (span.epoch[0] != getattr(conn, 'audio_input_generation', 0) or _stopped(conn)):
        return None
    if result is not None:
        utterance.input_review = span.input_review
        _log(conn, 'ENDPOINT_REUSE', bytes=len(pcm), reused=True)
    return result
