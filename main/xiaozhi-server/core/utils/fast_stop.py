"""Recognize explicit short stops early without ending the normal utterance."""
import asyncio

from core.utils import asr_timing
import re
import time
from dataclasses import dataclass

from core.handle.abortHandle import handleAbortMessage
from core.utils.speech_input import playback_echo, recognition_issue, playback_pause_candidate, capture_playback
from core.utils.speech_intents import pause_command
from core.utils.stop_recognizer import MAX_STOP_PCM_BYTES


def explicit_stop(result):
    # The shared manifest deliberately excludes bare 停 in the speculative
    # stage. Final complete-input parsing can accept it, never a device write.
    return pause_command(result, early=True)


@dataclass
class StopProbe:
    voice_revision: int = 0
    attempted_epoch: object = None
    attempted_revision: int = -1
    attempt_count: int = 0
    skip_epoch: object = None
    task: object = None
    verified_result: object = None
    verified_epoch: object = None
    verified_revision: int = -1


def capture_epoch(conn):
    return (getattr(conn, "audio_input_generation", 0),
            getattr(conn, "asr_utterance_generation", 0))


def confirmed_stop_result(conn):
    state = getattr(conn, "short_stop_probe", None)
    if (state is not None and state.verified_epoch == capture_epoch(conn)
            and state.verified_revision == state.voice_revision):
        return state.verified_result
    return None


def probe_short_stop(conn, have_voice):
    """At most three bounded probes, and only after fresh speech plus silence.

    Repeated silent frames cannot retry. New speech can re-arm a failed probe
    so a preceding echo pause does not consume the only chance to stop.
    Only a confirmed stop can cancel playback. The complete ASR buffer remains
    owned by normal endpointing, including any command spoken after the stop.
    """
    recognize = getattr(getattr(conn, "asr", None), "recognize_stop_probe", None)
    if not callable(recognize):
        return
    state = getattr(conn, "short_stop_probe", None)
    if state is None:
        state = conn.short_stop_probe = StopProbe()
    if have_voice or getattr(conn, "last_is_voice", False):
        state.voice_revision += 1
        state.verified_result = None
        return
    stopped = getattr(conn, "stop_event", None)
    if ((stopped is not None and stopped.is_set())
            or not getattr(conn, "client_is_speaking", False)
            or getattr(conn, "client_abort", False)
            or getattr(conn, "interruption_mode", None) != "asr"
            or getattr(conn, "client_listen_mode", None) != "realtime"
            or not getattr(conn, "client_have_voice", False)
            or getattr(conn, "client_voice_stop", False)
            or getattr(conn, "vad_silence_samples", 0) < 5632):  # 352 ms of actual PCM
        return
    epoch = capture_epoch(conn)
    if ((state.attempted_epoch == epoch and state.attempted_revision == state.voice_revision)
            or (state.attempted_epoch == epoch and state.attempt_count >= 3)
            or (state.task is not None and not state.task.done())):
        return
    # A stop is short; skip long speech/echo and never retain unbounded audio.
    frames = getattr(conn, "asr_audio", ())
    size = sum(map(len, frames))
    if not 5760 <= size <= MAX_STOP_PCM_BYTES:  # Includes the unchanged VAD pre-roll.
        if state.skip_epoch != epoch:
            state.skip_epoch = epoch
            conn.logger.bind(tag=__name__).info(f"短停止词预识别跳过: audioMs={size//32}; 保留整句识别")
        return
    if state.attempted_epoch != epoch:
        state.attempt_count = 0
    state.attempted_epoch = epoch
    state.attempted_revision = state.voice_revision
    state.attempt_count += 1
    revision, sentence = state.voice_revision, getattr(conn, "sentence_id", None)
    snapshot = b"".join(frames)
    playback = getattr(conn, 'asr_playback_snapshot', None) or capture_playback(conn)

    trace, end = asr_timing.segment(conn), asr_timing.sample_end(conn)

    async def run():
        started = time.monotonic()
        try:
            conn.logger.bind(tag=__name__).info(f"短停止词预识别: audioMs={size//32}; attempt={state.attempt_count}")
            with asr_timing.attempt(trace, 'control_review', snapshot, end):
                result = await asyncio.wait_for(recognize(snapshot, conn.session_id), .8)
            if (capture_epoch(conn) != epoch or state.voice_revision != revision
                    or getattr(conn, "sentence_id", None) != sentence
                    or (stopped is not None and stopped.is_set())
                    or getattr(conn, "client_abort", False)
                    or not getattr(conn, "client_is_speaking", False)):
                return
            if getattr(conn, 's31_quality_session', False):
                # The fallback decoder and short pause-like fragments cannot
                # stop a signed S31 by themselves. The full ASR route still runs.
                accepted = (isinstance(result, dict) and result.get('source') == 'LOCAL_STOP'
                            and explicit_stop(result))
            else:
                accepted = explicit_stop(result) or playback_pause_candidate(playback, result)
            if not accepted or recognition_issue(result, "zh") or playback_echo(playback, result):
                return
            await handleAbortMessage(conn)
            if capture_epoch(conn) == epoch and state.voice_revision == revision:
                state.verified_result, state.verified_epoch = result, epoch
                state.verified_revision = revision
            conn.logger.bind(tag=__name__).info(
                f"短停止词提前确认: probeMs={round((time.monotonic()-started)*1000)}; 整句缓存保留")
        except asyncio.CancelledError:
            raise
        except Exception:
            # A failed or busy probe never changes the normal ASR path.
            conn.logger.bind(tag=__name__).debug("短停止词预识别未完成，保留正常整句识别")

    state.task = asyncio.create_task(run())
