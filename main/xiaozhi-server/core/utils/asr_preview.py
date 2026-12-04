"""Bounded local ASR during a pause; only final endpointing publishes a turn."""
import asyncio

from core.utils import asr_timing
import re
from dataclasses import dataclass

from core.utils.fast_stop import capture_epoch, explicit_stop
from core.utils.speech_input import capture_playback, playback_echo, playback_control_from_mixed_echo, recognition_issue, playback_pause_candidate


@dataclass
class PreviewState:
    epoch: object = None
    revision: int = 0
    attempted_revision: int = -1
    attempts: int = 0
    bucket: int = -1
    task: object = None
    result: object = None
    result_revision: int = -1
    result_audio_bytes: int = 0


def ready_preview(conn):
    state = getattr(conn, "asr_preview", None)
    if (state is not None and state.epoch == capture_epoch(conn) and state.result_revision == state.revision
            and state.result_audio_bytes == sum(map(len, getattr(conn, 'asr_audio', ())))):
        return state.result
    return None


def _stop_request(result):
    if explicit_stop(result):
        return True
    text = result.get("content", "") if isinstance(result, dict) else str(result or "")
    # A complete explicit stop followed by a hardware question can silence the
    # old reply early. Hardware execution still waits for the final utterance.
    return bool(re.fullmatch(r"(?:请)?(?:你)?(?:先)?停一下[，,。\s]*(?:现在(?:的)?音量是多少|"
        r"把音量调到[百分之零一二三四五六七八九十百0-9]+|打开摄像头|关闭摄像头)[。！？?！\s]*", text))


def _pcm_tail(frames, maximum):
    chunks = []
    remaining = maximum
    for frame in reversed(frames):
        part = frame[-remaining:]
        chunks.append(part)
        remaining -= len(part)
        if remaining == 0:
            break
    return b''.join(reversed(chunks))


def probe_asr_preview(conn, have_voice):
    recognize = getattr(getattr(conn, "asr", None), "recognize_preview", None)
    if not callable(recognize) or getattr(conn, "client_listen_mode", None) == "manual":
        return
    epoch = capture_epoch(conn)
    state = getattr(conn, "asr_preview", None)
    if state is None or state.epoch != epoch:
        state = conn.asr_preview = PreviewState(epoch=epoch)
    if have_voice or getattr(conn, "last_is_voice", False):
        state.revision += 1
        state.result = None
        return
    # Quiet conversation needs only one final decode. Speculation is useful
    # while speaking to stop playback early; it must not double normal ASR load.
    if not getattr(conn, 'client_is_speaking', False) or getattr(conn, 'interruption_mode', None) != 'asr':
        return
    stopped = getattr(conn, "stop_event", None)
    if ((stopped is not None and stopped.is_set()) or not getattr(conn, "client_have_voice", False)
            or getattr(conn, "client_voice_stop", False) or getattr(conn, "vad_silence_samples", 0) < 5632):
        return
    short = getattr(conn, 'short_stop_probe', None)
    pending_short = getattr(short, 'task', None)
    if (getattr(short, 'attempted_epoch', None) == epoch
            and pending_short is not None and not pending_short.done()):
        # Both probes share the primary model. Let the bounded short-stop
        # probe finish its local decoder and whole-PCM primary fallback first;
        # a competing preview would take that lock and defeat the fallback.
        # No attempt is consumed here: a failed stop probe leaves the broader
        # preview available on the next quiet frame, with the complete buffer.
        return
    frames = getattr(conn, "asr_audio", ())
    size = sum(map(len, frames))
    if size < 5760 or state.attempted_revision == state.revision or (state.task and not state.task.done()):
        return
    # At most two attempts per eight seconds of captured PCM, never per network
    # packet or repeated silence. Long echo runs cannot exhaust all later stops.
    bucket = size // 256000
    if state.bucket != bucket:
        state.bucket, state.attempts = bucket, 0
    if state.attempts >= 2:
        return
    state.attempts += 1
    state.attempted_revision = revision = state.revision
    sentence = getattr(conn, "sentence_id", None)
    playback = getattr(conn, "asr_playback_snapshot", None) or capture_playback(conn)
    full = size <= 480000  # Reusable only if final PCM is byte-identical, up to 15 seconds.
    # A stop-only suffix must not first allocate a copy of a multi-minute
    # recording. The original utterance remains intact for final endpointing.
    pcm = b"".join(frames) if full else _pcm_tail(frames, 160000)

    trace, end = asr_timing.segment(conn), asr_timing.sample_end(conn)

    async def run():
        try:
            with asr_timing.attempt(trace, 'candidate', pcm, end):
                result = await asyncio.wait_for(recognize(pcm, conn.session_id), 1.2)
            if (capture_epoch(conn) != epoch or state.revision != revision or not result
                    or (stopped is not None and stopped.is_set())):
                return
            if full:
                state.result, state.result_revision = result, revision
                state.result_audio_bytes = len(pcm)
            if (getattr(conn, "sentence_id", None) != sentence or not getattr(conn, "client_is_speaking", False)
                    or getattr(conn, "interruption_mode", None) != "asr" or recognition_issue(result, "zh")):
                return
            control = playback_control_from_mixed_echo(playback, result)
            candidate = {**result, "content": control} if control and isinstance(result, dict) else control or result
            if (_stop_request(candidate) or playback_pause_candidate(playback, candidate)) and not playback_echo(playback, candidate):
                from core.handle.abortHandle import handleAbortMessage
                await handleAbortMessage(conn)
                if full and control:
                    state.result = candidate
                conn.logger.bind(tag=__name__).info("本地整句预识别确认停止，硬件操作仍等待最终端点")
        except asyncio.CancelledError:
            raise
        except Exception:
            # Busy/failed speculation never alters final endpointing or records.
            return
    state.task = asyncio.create_task(run())
