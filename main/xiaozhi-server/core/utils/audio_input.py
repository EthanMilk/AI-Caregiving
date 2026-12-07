"""Local capture and explicit dialogue boundaries."""
import asyncio
from dataclasses import dataclass
from queue import Empty, Full, Queue
import math
import time
from core.utils.wake_audio_probe import wake_audio_probe
from core.utils.diagnostic_audio import diagnostic_audio

RESYNC_WAIT_SAMPLES = 160000  # Ten seconds of received PCM at 16 kHz.
PCM_PREROLL_BYTES = 64000  # Two seconds of mono PCM16 at 16 kHz.

@dataclass(frozen=True)
class AudioInputFrame:
    pcm: bytes
    generation: int
    playback: object = None
    sample_end: int = None
    acquired_at: float = None
    received_at: float = None
    after_playback_gap: bool = False


class AudioInputQueue(Queue):
    """Bound both PCM memory and tiny-packet counts; producers never wait for ASR."""
    def __init__(self, max_bytes=256000, max_frames=256):
        super().__init__(maxsize=max_frames)
        self.max_bytes = max_bytes
        self.pcm_bytes = 0

    def allow_capture_backlog(self):
        # One bounded S31 PSRAM backlog plus the next in-flight packet.
        with self.mutex:
            self.maxsize = max(self.maxsize, 641)
            self.max_bytes = max(self.max_bytes, 641 * 640)

    def _put(self, item):
        size = len(item.pcm) if isinstance(item, AudioInputFrame) else len(item)
        if self.pcm_bytes + size > self.max_bytes:
            raise Full
        super()._put(item)
        self.pcm_bytes += size

    def _get(self):
        item = super()._get()
        self.pcm_bytes -= len(item.pcm) if isinstance(item, AudioInputFrame) else len(item)
        return item


def dialogue_input_current(conn, generation=None):
    stopped = getattr(conn, 'stop_event', None)
    return (getattr(conn, 'dialogue_input_phase', 'listening') == 'listening'
            and (generation is None or generation == getattr(conn, 'audio_input_generation', 0))
            and (stopped is None or not stopped.is_set()))


def indexed_duplex(conn):
    return (getattr(conn, 'voice_frame_ms', 60) == 20
            and getattr(conn, 'interruption_mode', None) == 'asr'
            and getattr(conn, 'welcome_msg', {}).get('features', {}).get('urgent_barge_in') is True)


def enter_standby(conn, *, closing, reason=None):
    """Invalidate input jobs without consuming or truncating the microphone buffer."""
    if not dialogue_input_current(conn):
        return False
    old_generation = getattr(conn, 'audio_input_generation', 0)
    old_sentence = getattr(conn, 'sentence_id', None)
    conn.dialogue_input_phase = 'closing' if closing else 'idle'
    conn.dialogue_standby_sample = getattr(conn, 'processed_capture_sample_end', None)
    conn.audio_capture_ready = False
    conn.realtime_capture_started = False
    preparation = getattr(conn, 'asr_preparation', None)
    if preparation is not None:
        from core.utils.incremental_asr import invalidate_preparation
        invalidate_preparation(conn, preparation.epoch, 'STANDBY_BOUNDARY')
    conn.audio_input_generation = old_generation + 1
    wake = getattr(conn, 'monitor_wake_task', None)
    if isinstance(wake, asyncio.Task) and not wake.done():
        wake.cancel()
    conn.monitor_wake_task = None
    for field in ('recognition_dispatcher', 'recognized_turn_dispatcher'):
        dispatcher = getattr(conn, field, None)
        if dispatcher is not None:
            dispatcher.discard()
    from core.utils.child_safety import cancel_pending_reviews
    conn.monitor_generation = getattr(conn, 'monitor_generation', 0) + 1
    conn.education_generation = getattr(conn, 'education_generation', 0) + 1
    conn.pet_input_generation = getattr(conn, 'pet_input_generation', 0) + 1
    cancel_pending_reviews(conn)
    conn.client_abort = True
    conn.sentence_id = None
    conn.client_is_speaking = False
    if old_sentence is not None:
        from core.utils.playback_pause import invalidate
        invalidate(conn, old_sentence)
        conn.clear_queues()  # The existing helper clears only obsolete output.
    logger = getattr(conn, 'logger', None)
    if logger is not None:
        logger.bind(tag=__name__).info('dialogue_input_boundary {}', {
            'session': getattr(conn, 'session_id', None), 'phase': conn.dialogue_input_phase,
            'reason': reason or ('STANDBY_POLICY_ACCEPTED' if closing else 'DEVICE_REALTIME_LISTEN_STOP'),
            'captureBefore': old_generation, 'captureAfter': conn.audio_input_generation,
            'processedSampleEnd': conn.dialogue_standby_sample,
            'wireSampleEnd': (getattr(conn, 'capture_wire_position', None) or (None, None))[1],
            'serverMonoMs': round(time.monotonic() * 1000, 2)})
    return True


def resume_device_listening(conn):
    # The listener calls this only after a valid same-session start or wake.
    if getattr(conn, 'dialogue_input_phase', 'listening') not in ('idle', 'awaiting_activation'):
        return False
    conn.dialogue_input_phase = 'listening'
    conn.capture_wire_position = None
    prompt = getattr(conn, 's31_listening_wake', None)
    if prompt is not None:
        conn.s31_listening_wake = (prompt[0], None, False)
    conn.client_abort = False
    conn.close_after_chat = False
    conn.s31_voice_standby_until = 0.
    return True


def schedule_standby_close(conn):
    """Existing LAST closes normally. Bound terminal cleanup if delivery stalls."""
    conn.close_after_chat = True
    timeout = getattr(conn, 'config', {}).get('tts_timeout', 15)
    try:
        timeout = float(timeout)
    except (TypeError, ValueError):
        timeout = 15.
    if not math.isfinite(timeout) or timeout <= 0:
        timeout = 15.
    async def close_if_undelivered():
        await asyncio.sleep(timeout)
        if getattr(conn, 'dialogue_input_phase', None) == 'closing' and not conn.stop_event.is_set():
            await conn.close()
    conn.standby_close_task = asyncio.create_task(close_if_undelivered())


def resync_capture(conn):
    """Invalidate a truncated utterance, including any recognition already running."""
    if not dialogue_input_current(conn):
        return
    begin_capture(conn)
    conn.audio_input_resyncing = True
    conn.audio_input_quiet_samples = 0
    conn.audio_input_resync_sentence = getattr(conn, 'sentence_id', None)


def consume_resync(conn, pcm, have_voice):
    """After a gap, require a quiet endpoint before accepting a new whole command."""
    if not getattr(conn, 'audio_input_resyncing', False):
        return False
    conn.audio_input_resync_samples = min(RESYNC_WAIT_SAMPLES,
        getattr(conn, 'audio_input_resync_samples', 0) + len(pcm) // 2)
    conn.audio_input_quiet_samples = 0 if have_voice else getattr(conn, 'audio_input_quiet_samples', 0) + len(pcm) // 2
    if conn.audio_input_quiet_samples >= 16000:
        conn.reset_audio_states()
        conn.audio_input_resyncing = False
        conn.audio_input_quiet_samples = 0
        conn.audio_input_resync_samples = 0
        conn.audio_input_resync_timed_out = False
        conn.audio_input_retry_notice = True
    elif conn.audio_input_resync_samples >= RESYNC_WAIT_SAMPLES:
        # Never recognize an arbitrary suffix of the discarded recording.
        # The receive owner can return this session to wake-word standby if
        # continuous room speech prevents a fresh boundary indefinitely.
        conn.audio_input_resync_timed_out = True
    return True


class AudioInputUtterance(list):
    """A detached PCM list carrying its recording-time playback reference."""
    def __init__(self, frames, playback=None, preview=None, generation=None, preview_bytes=0, timing=None):
        super().__init__(frames)
        self.playback = playback
        self.preview = preview
        self.generation = generation
        self.preview_bytes = preview_bytes
        self.timing = timing


def retain_pcm_preroll(frames):
    """Keep 2s of PCM16/16k onset history, independent of packet duration.

    Weak distant speech can precede VAD confirmation by more than 600ms.
    This retains its beginning without adding any endpoint wait or disk I/O.
    """
    remaining = PCM_PREROLL_BYTES
    kept = []
    for frame in reversed(frames):
        if not remaining:
            break
        kept.append(frame if len(frame) <= remaining else frame[-remaining:])
        remaining -= len(kept[-1])
    return list(reversed(kept))


def preroll_playback_reference(conn, frame):
    """Carry a playback reference only while its PCM can remain in onset history.

    VAD may start after the loudspeaker stops even though its last letter is
    still in the retained PCM. Do not relabel that audio as clean new speech.
    This stores one bounded reference, without copying or trimming any audio.
    """
    if not isinstance(frame, AudioInputFrame):
        return None
    generation = getattr(conn, 'audio_input_generation', 0)
    saved = getattr(conn, 'asr_preroll_playback', None)
    if saved is not None and saved[0] != generation:
        saved = None
    if getattr(frame.playback, 'client_is_speaking', False):
        saved = (generation, 0, frame.playback)
    elif saved is not None:
        after = saved[1] + len(frame.pcm)
        saved = (generation, after, saved[2]) if after < PCM_PREROLL_BYTES else None
    conn.asr_preroll_playback = saved
    # A previous endpoint can retain less than the maximum onset history.
    # Only reference audio that can actually be in this new recording.
    available = min(PCM_PREROLL_BYTES, len(frame.pcm)
        + sum(map(len, getattr(conn, 'asr_audio', ())))
        + len(getattr(conn, 'asr_endpoint_preroll', b'')))
    return saved[2] if saved is not None and saved[1] < available else None


def endpoint_quiet_preroll(conn, pcm):
    """Keep only the detector's quiet tail across a continuous duplex endpoint.

    A weak new onset can overlap an earlier noise endpoint. Discarding that
    tail loses words such as a negation before the next VAD confirmation.
    Confirmed speech is never copied into the next utterance. This history is
    not a new utterance and is consumed only when fresh speech is detected.
    """
    samples = getattr(conn, 'vad_silence_samples', 0)
    if (getattr(conn, 'client_listen_mode', None) != 'realtime'
            or getattr(conn, 'interruption_mode', None) != 'asr'
            or getattr(conn, 'client_abort', False)
            or type(samples) is not int or samples <= 0):
        return b''
    return pcm[-min(samples, 32000) * 2:]


class EndpointContinuation:
    """Let final ASR run while preserving the previous turn's continuation window."""

    def __init__(self, conn, utterance, pcm, quiet_ms):
        self.utterance = utterance
        self.pcm = pcm
        self.first_voice = conn.asr_first_vad_window
        self.last_voice = conn.asr_vad_position[1]
        epoch, hesitation = getattr(conn, 's31_utterance_hesitation_ms', (None, 0))
        self.previous_hesitation = hesitation if epoch == conn.asr_vad_position[0] else 0
        self.sample = conn.processed_capture_sample_end
        self.quiet_samples = quiet_ms * 16
        self.accepted = None
        self.finished = asyncio.Event()

    def attach(self, conn):
        from core.utils.fast_stop import capture_epoch
        self.epoch = capture_epoch(conn)
        self.utterance.endpoint_continuation = conn.s31_endpoint_continuation = self

    def resolve(self, conn, accepted):
        if self.accepted is not None:
            return
        self.accepted = accepted
        if getattr(conn, 's31_endpoint_continuation', None) is self:
            conn.s31_endpoint_continuation = None
        self.finished.set()
        if not accepted:
            live = getattr(self.utterance, 'verified_live_capture', None)
            if live is not None:
                live.cancel()
        self.utterance = None
        self.pcm = b''

    def observe(self, conn, pcm, have_voice):
        from core.utils.fast_stop import capture_epoch
        sample = getattr(conn, 'processed_capture_sample_end', None)
        if (self.epoch != capture_epoch(conn) or conn.client_is_speaking
                or type(sample) is not int
                or ((sample - self.sample) & 0xffffffff) != len(pcm) // 2):
            self.resolve(conn, False)
            return
        self.sample = sample
        evaluated = (sample - len(conn.client_audio_buffer) // 2) & 0xffffffff
        elapsed = (evaluated - self.last_voice) & 0xffffffff
        uncertain = (getattr(conn, 'last_is_voice', False)
                     or getattr(conn, '_vad_last_probability', 1.) > .15)
        if have_voice or (uncertain and elapsed >= self.quiet_samples + 1024):
            # The new buffer is the exact suffix after the provisional detach.
            # Restore the whole prefix and cancel the old final/review before routing.
            conn.asr_audio.insert(0, self.pcm)
            conn.asr_endpoint_preroll = b''
            conn.asr_playback_snapshot = self.utterance.playback
            conn.asr_first_vad_window = self.first_voice
            conn.client_have_voice = True
            conn.client_voice_stop = False
            conn.vad_silence_samples = 0
            if not have_voice:
                from core.utils.asr_timing import vad_voice
                vad_voice(conn, evaluated, True)
            new_voice = conn.asr_vad_position[1]
            conn.s31_utterance_hesitation_ms = (
                self.epoch, max(self.previous_hesitation, ((new_voice - self.last_voice) & 0xffffffff) // 16))
            trace = getattr(self.utterance, 'asr_timing', None)
            if trace is not None:
                trace.event('CONFIRMED_ENDPOINT_CONTINUED', continuationMs=elapsed // 16)
            self.resolve(conn, False)
        elif elapsed >= self.quiet_samples and not uncertain:
            self.resolve(conn, True)

    async def ready(self, conn):
        if self.accepted is None:
            try:
                await asyncio.wait_for(self.finished.wait(), 1.0)
            except asyncio.TimeoutError:
                # Missing or stalled input cannot certify the pending silence.
                self.resolve(conn, False)
        return self.accepted is True


def detach_utterance(conn, frames, *, owner_pause=None):
    snapshot = getattr(conn, 'asr_playback_snapshot', None)
    conn.asr_playback_snapshot = None
    from core.utils.asr_preview import ready_preview
    preview = ready_preview(conn)
    preview_bytes = getattr(getattr(conn, 'asr_preview', None), 'result_audio_bytes', 0) if preview else 0
    from core.utils.device_diagnostics import diagnostic
    timing = diagnostic(conn, 'capture_asr')
    from core.utils import asr_timing
    if isinstance(timing, dict):
        asr_timing.capture_details(conn, timing, asr_timing.sample_end(conn))
    utterance = AudioInputUtterance(frames, snapshot, preview,
                                    getattr(conn, 'audio_input_generation', 0), preview_bytes, timing)
    if owner_pause is not None:
        utterance.owner_pause = owner_pause
    if getattr(conn, 'duplex_speech', None) is not None:
        from core.utils.direct_interruption import finish_capture
        finish_capture(conn, utterance)
    asr_timing.detach(conn, utterance)
    take_capture = getattr(getattr(conn, 'asr', None), 'detach_verified_capture', None)
    if take_capture is not None:
        take_capture(utterance)
    return utterance


def capture_clock(conn, sample_end, count, received):
    """Locate a continuous ADC packet even when Wi-Fi delivers a burst."""
    if type(sample_end) is not int:
        return None
    previous = getattr(conn, 'duplex_capture_clock', None)
    acquired = received
    if previous and ((sample_end - previous[0]) & 0xffffffff) == count:
        # Small allowance for oscillator drift. Network or event-loop stalls
        # do not represent a pause in an uninterrupted 16 kHz microphone stream.
        acquired = min(received, previous[1] + count / 16000 * 1.0005)
    conn.duplex_capture_clock = (sample_end, acquired)
    return acquired


def enqueue_audio(conn, pcm, sample_end=None):
    stopped = getattr(conn, 'stop_event', None)
    if stopped is not None and stopped.is_set():
        return
    from core.utils.owner_interruption import admit_frame, capturing, wake_flow_supported
    prompt = getattr(conn, 's31_listening_wake', None)
    flow = wake_flow_supported(conn)
    if flow and prompt and prompt[1] is not None:
        # The board's PCM clock can deliver queued pre-wake audio after begin.
        cutoff = prompt[1]
        if sample_end is None or not 0 < ((sample_end - cutoff) & 0xffffffff) < 0x80000000:
            return
    if not admit_frame(conn, pcm, sample_end):
        return
    if prompt is not None:
        ticket, cutoff, paused = prompt
        if paused and not flow and capturing(conn) is None:
            return
        if cutoff is not None and not paused:
            # A pre-prompt frame may still be encoded after the end message.
            # Advance wire continuity normally, but only admit new PCM.
            if sample_end is None or not 0 < ((sample_end - cutoff) & 0xffffffff) < 0x80000000:
                return
            conn.s31_listening_wake = (ticket, None, False)
    # Numeric, constant-size diagnostics only: never retain input audio here.
    if isinstance(pcm, bytes) and pcm and len(pcm) % 2 == 0:
        stats = getattr(conn, 'audio_input_stats', None)
        if stats is None:
            stats = conn.audio_input_stats = {'frames': 0, 'pcmBytes': 0, 'voiceFrames': 0}
        now = time.monotonic()
        stats['frames'] += 1
        stats['pcmBytes'] += len(pcm)
        stats['lastPacket'] = now
        if now - stats.get('measuredAt', -1) >= .25:
            samples = memoryview(pcm).cast('h')
            stats['rms'] = round(math.sqrt(sum(int(x) ** 2 for x in samples) / len(samples)))
            stats['peak'] = max(abs(int(x)) for x in samples)
            stats['measuredAt'] = now
    if not dialogue_input_current(conn):
        return
    wake_audio_probe.observe(conn, pcm)
    diagnostic_audio.observe(conn, pcm)
    if not getattr(conn, 'audio_capture_ready', True):
        return
    from core.utils.speech_input import capture_playback
    try:
        received = time.perf_counter()
        snapshot = capture_playback(conn)
        acquired = capture_clock(conn, sample_end, len(pcm)//2, received)
        after_playback_gap = bool(getattr(conn, 's31_playback_pcm_gap', False)
                                  and capturing(conn) is None)
        conn.asr_audio_queue.put_nowait(AudioInputFrame(pcm, getattr(conn, 'audio_input_generation', 0),
                                                      snapshot, sample_end, acquired, received,
                                                      after_playback_gap))
        if after_playback_gap:
            conn.s31_playback_pcm_gap = False
    except Full:
        stats = getattr(conn, 'audio_input_stats', {})
        stats['overflows'] = stats.get('overflows', 0) + 1
        conn.audio_input_stats = stats
        # Dropping just the oldest packet could execute the suffix of a command.
        # Discard the whole epoch and resume only after a fresh quiet boundary.
        resync_capture(conn)


def audio_input_snapshot(conn):
    """Read-only capture state for the authenticated operator bridge."""
    stats = getattr(conn, 'audio_input_stats', {})
    now = time.monotonic()
    recognition = getattr(conn, 'recognition_dispatcher', None)
    routing = getattr(conn, 'recognized_turn_dispatcher', None)
    monitor = getattr(conn, 'monitor_turn_dispatcher', None)
    def working(dispatcher):
        active = getattr(dispatcher, 'active', None)
        return active is not None and not active.done()
    endpoint=getattr(getattr(conn,'vad',None),'_endpoint_silence_ms',None)
    endpoint_ms=endpoint(conn) if callable(endpoint) else None
    return {'frames': stats.get('frames', 0), 'pcmBytes': stats.get('pcmBytes', 0),
            'voiceFrames': stats.get('voiceFrames', 0), 'rms': stats.get('rms', 0),
            'peak': stats.get('peak', 0),
            'lastPacketAgeMs': max(0, round((now - stats['lastPacket']) * 1000)) if 'lastPacket' in stats else None,
            'lastFormalTiming': dict(getattr(getattr(conn, 'diagnostics', None), 'latest_formal_timing', {})),
            'frameDurationMs': getattr(conn, 'voice_frame_ms', 60),
            'captureSampleEnd': getattr(conn, 'processed_capture_sample_end', None),
            'captureReady': bool(getattr(conn, 'audio_capture_ready', True)) and dialogue_input_current(conn),
            'dialogueInputPhase': getattr(conn, 'dialogue_input_phase', 'listening'),
            'standbyBoundarySample': getattr(conn, 'dialogue_standby_sample', None),
            'listenMode': str(getattr(conn, 'client_listen_mode', 'auto'))[:16],
            'interruptionMode': str(getattr(conn, 'interruption_mode', 'vad'))[:16],
            'speaking': bool(getattr(conn, 'client_is_speaking', False)),
            'wakeGuard': time.monotonic() < getattr(conn, 'wake_guard_until', 0),
            'vadInputGain': round(getattr(conn, '_vad_last_input_gain', 1.0), 2),
            'vadProbability': round(getattr(conn, '_vad_last_probability', 0.0), 4),
            'vadAssisted': bool(getattr(conn, '_vad_last_assist', False)),
            'endpointSilenceMs': endpoint_ms,
            'activeSpeech': bool(getattr(conn, 'client_have_voice', False)),
            'endpoint': bool(getattr(conn, 'client_voice_stop', False)),
            'trailingSilenceMs': getattr(conn, 'vad_silence_samples', 0) // 16,
            'bufferedAudioMs': sum(map(len, getattr(conn, 'asr_audio', []))) // 32,
            'captureGeneration': getattr(conn, 'audio_input_generation', 0),
            'vadGeneration': getattr(conn, '_vad_capture_generation', None),
            'overflows': stats.get('overflows', 0),
            'captureGaps': stats.get('captureGaps', 0),
            'recognitionQueueRejected': stats.get('recognitionQueueRejected', 0),
            'recognitionQueueExpired': stats.get('recognitionQueueExpired', 0),
            'recognitionActive': working(recognition),
            'recognitionPending': len(getattr(recognition, 'pending', ())),
            'routingActive': working(routing),
            'routingPending': len(getattr(routing, 'pending', ())),
            'monitorWorkers': len(getattr(monitor, 'workers', ())),
            'monitorPending': getattr(monitor, 'pending', None) is not None,
            'routingQueueRejected': stats.get('routingQueueRejected', 0),
            'routingQueueExpired': stats.get('routingQueueExpired', 0),
            'routingTimeouts': stats.get('routingTimeouts', 0),
            'resyncing': bool(getattr(conn, 'audio_input_resyncing', False)),
            'resyncAudioMs': getattr(conn, 'audio_input_resync_samples', 0) // 16,
            'recoveryTimedOut': bool(getattr(conn, 'audio_input_resync_timed_out', False)),
            'queuedPcmBytes': getattr(getattr(conn, 'asr_audio_queue', None), 'pcm_bytes', 0),
            'queuedFrames': conn.asr_audio_queue.qsize() if isinstance(getattr(conn, 'asr_audio_queue', None), Queue) else 0}


def begin_capture(conn):
    conn.duplex_speech = None
    conn.duplex_microphone = None
    conn.duplex_capture_clock = None
    conn.audio_input_generation = getattr(conn, 'audio_input_generation', 0) + 1
    conn.s31_feature_prefix = None
    ticket = getattr(conn, 'early_child_input', None)
    if ticket is not None and getattr(ticket, 'task', None) is not None and not ticket.task.done():
        from core.utils.child_safety import cancel_pending_reviews
        cancel_pending_reviews(conn, stale_only=True)
        ticket.task.cancel()
    conn.asr_playback_snapshot = None
    conn.asr_preroll_playback = None
    conn.audio_capture_ready = True
    conn.audio_input_resyncing = False
    conn.audio_input_quiet_samples = 0
    conn.audio_input_resync_samples = 0
    conn.audio_input_resync_timed_out = False
    conn.audio_input_recovery_closing = False
    conn.audio_input_resync_sentence = None
    conn.audio_input_retry_notice = False
    dispatcher = getattr(conn, 'recognition_dispatcher', None)
    if dispatcher is not None:
        dispatcher.discard()
    routing = getattr(conn, 'recognized_turn_dispatcher', None)
    if routing is not None:
        routing.discard()
    # Everything already queued precedes this ordered WebSocket boundary,
    # including encoded wake-word audio. A running task checks its generation.
    queued = getattr(conn, 'asr_audio_queue', None)
    if isinstance(queued, Queue):
        while True:
            try:
                queued.get_nowait()
            except Empty:
                break
    conn.reset_audio_states()
