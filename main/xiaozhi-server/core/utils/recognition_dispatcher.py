"""Bounded, ordered complete utterances; noise never supersedes valid speech."""
import asyncio
import time
from collections import deque

from core.utils.audio_input import dialogue_input_current


def current_recognition(conn, utterance):
    if not dialogue_input_current(conn, getattr(utterance, 'generation', None)):
        return False
    continuation = getattr(utterance, 'endpoint_continuation', None)
    if continuation is not None and continuation.accepted is False:
        return False
    epoch = getattr(utterance, 'recognition_generation', None)
    if epoch is not None and epoch != getattr(conn, 'recognition_generation', 0):
        return False
    boundary = getattr(utterance, 'interrupt_boundary', None)
    return (boundary is None or
            (boundary == getattr(conn, 'playback_abort_boundary', None)
             and boundary[1] == getattr(conn, 'sentence_id', None)))


def capture_exit(conn, utterance, reason):
    live = getattr(utterance, 'verified_live_capture', None)
    if live is not None:
        live.cancel()
    from core.utils.device_diagnostics import diagnostic
    trace = getattr(utterance, 'asr_timing', None)
    diagnostic(conn, 'owner_stage', getattr(trace, 'ident', None), 'EXIT', reason)


def recognition_pressure(conn, reason):
    stats = getattr(conn, 'audio_input_stats', None)
    if stats is None:
        stats = conn.audio_input_stats = {}
    for key in ('frames', 'pcmBytes', 'voiceFrames'):
        stats.setdefault(key, 0)
    stats[reason] = stats.get(reason, 0) + 1
    conn.audio_input_retry_notice = True


class RecognitionDispatcher:
    def __init__(self, conn, recognize, max_pending=3, max_bytes=960000, max_wait=8):
        self.conn, self.recognize = conn, recognize
        self.pending = deque()
        self.pending_bytes = 0
        self.max_pending, self.max_bytes, self.max_wait = max_pending, max_bytes, max_wait
        self.task = self.active = None

    def submit(self, utterance, confirmed_stop=None):
        if not current_recognition(self.conn, utterance):
            capture_exit(self.conn, utterance, "SUPERSEDED")
            return False
        size = sum(map(len, utterance))
        if len(self.pending) >= self.max_pending or self.pending_bytes + size > self.max_bytes:
            capture_exit(self.conn, utterance, 'QUEUE_FULL')
            recognition_pressure(self.conn, 'recognitionQueueRejected')
            return False
        # This generation is a capture invalidation epoch, not a VAD turn
        # number. A later completed candidate may be echo or background speech.
        utterance.recognition_generation = getattr(self.conn, 'recognition_generation', 0)
        self.pending.append((utterance, confirmed_stop, time.monotonic(), size))
        self.pending_bytes += size
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())
        return True

    def clear_pending(self):
        for utterance, _, _, _ in self.pending:
            capture_exit(self.conn, utterance, 'SUPERSEDED')
        self.pending.clear()

    def discard(self, protected=None):
        self.clear_pending()
        self.pending_bytes = 0
        self.conn.recognition_generation = getattr(self.conn, 'recognition_generation', 0) + 1
        # Invalidating results alone leaves an obsolete decoder/lock waiter in
        # front of the next capture. Cancel just that waiter; its native worker
        # still owns capacity until it really exits (recognition_budget).
        if (self.active is not None and not self.active.done()
                and self.active not in (asyncio.current_task(), protected)):
            self.active.cancel()

    async def _run(self):
        try:
            while self.pending and not self.conn.stop_event.is_set():
                utterance, stop, queued_at, size = self.pending.popleft()
                self.pending_bytes -= size
                if time.monotonic() - queued_at > self.max_wait:
                    capture_exit(self.conn, utterance, 'QUEUE_EXPIRED')
                    recognition_pressure(self.conn, 'recognitionQueueExpired')
                    continue
                if not current_recognition(self.conn, utterance):
                    capture_exit(self.conn, utterance, 'SUPERSEDED')
                    continue
                coroutine = (self.recognize(self.conn, utterance, confirmed_stop=stop) if stop
                             else self.recognize(self.conn, utterance))
                try:
                    self.active = asyncio.create_task(coroutine)
                except BaseException:
                    coroutine.close()
                    raise
                try:
                    await self.active
                except asyncio.CancelledError:
                    capture_exit(self.conn, utterance, 'SUPERSEDED')
                    if current_recognition(self.conn, utterance):
                        raise
                    # A new capture canceled only the old recognition, not the
                    # queue worker or the fresh utterances already admitted.
                except Exception as error:
                    self.conn.logger.bind(tag=__name__).warning('Recognition worker failed: {}', type(error).__name__)
                finally:
                    self.active = None
        finally:
            self.clear_pending()
            self.pending_bytes = 0
