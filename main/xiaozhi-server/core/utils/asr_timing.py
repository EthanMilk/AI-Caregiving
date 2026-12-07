"""Content-free timings for the local ASR work behind one capture boundary."""
from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import blake2s
import os
import time
from uuid import uuid4

_CAPTURE = ContextVar("asr_capture_timing", default=None)
_NATIVE = ContextVar("asr_native_timing", default=None)
_SALT = os.urandom(16)
_SAMPLE_MASK = 0xffffffff


def _ms(seconds):
    return round(max(0, seconds) * 1000, 2)


class Segment:
    def __init__(self, conn, epoch):
        self.epoch, self.logger = epoch, getattr(conn, "logger", None)
        self.ident = uuid4().hex
        self.submissions = {}

    def event(self, name, **fields):
        if self.logger is not None:
            try:
                self.logger.bind(tag=__name__).info("asr_timing {}", {
                    "segment": self.ident, "event": name, "serverMonoMs": round(time.monotonic() * 1000, 2),
                    **fields,
                })
            except Exception:
                pass  # A diagnostic sink cannot interfere with inference or slot release.

    def count(self, reader, pcm_key, first, end, config):
        key = reader, pcm_key, first, end, config
        count = self.submissions.get(key, 0) + 1
        self.submissions[key] = count
        return count


def segment(conn):
    if (getattr(getattr(conn, "asr", None), "trace_local_recognition", False) is not True
            and not (getattr(conn,"device_id","").lower()==S31_DEVICE_MAC
                     and getattr(conn,"device_credential_revision",None))):
        return None
    from core.utils.fast_stop import capture_epoch
    epoch = capture_epoch(conn)
    active = getattr(conn, "asr_timing_segment", None)
    if active is None or active.epoch != epoch:
        active = conn.asr_timing_segment = Segment(conn, epoch)
    return active


def sample_end(conn):
    end = getattr(conn, "processed_capture_sample_end", None)
    return end if type(end) is int and getattr(conn, "voice_frame_ms", 60) == 20 else None


def _pcm_fields(pcm, end):
    return {
        "pcmKey": blake2s(pcm, key=_SALT, digest_size=8).hexdigest(),
        "samples": len(pcm) // 2, "audioMs": len(pcm) / 32,
        "firstSample": (end - len(pcm) // 2) & _SAMPLE_MASK if end is not None else None,
        "endSample": end,
    }


def vad_voice(conn, sample, assisted):
    from core.utils.fast_stop import capture_epoch
    epoch = capture_epoch(conn)
    previous = getattr(conn, 'asr_vad_position', None)
    if previous is None or previous[0] != epoch:
        conn.asr_first_vad_window = sample
    conn.asr_vad_position = (epoch, sample, 'ACOUSTIC_ASSIST' if assisted else 'SILERO_VOICE')
    conn.asr_vad_decision = None


def vad_endpoint(conn, sample, threshold_ms, *, continuation_ms=None):
    from core.utils.fast_stop import capture_epoch
    epoch = capture_epoch(conn)
    previous = getattr(conn, 'asr_vad_decision', None)
    if previous is None or previous[0] != epoch:
        reason = 'SILERO_CONFIRMED_QUIET' if continuation_ms is not None else 'SILERO_QUIET'
        conn.asr_vad_decision = (epoch, reason, sample, threshold_ms, time.monotonic())


def alternate_endpoint(conn, reason):
    from core.utils.fast_stop import capture_epoch
    conn.asr_vad_decision = (capture_epoch(conn), reason, sample_end(conn),
                             None, time.monotonic())


def observe_input_frame(conn, frame, voice):
    from core.utils.fast_stop import capture_epoch
    epoch = capture_epoch(conn)
    received = frame.received_at
    if received is None:
        return
    delay = _ms(time.perf_counter() - received)
    gap = getattr(conn, 'asr_vad_frame_delivery', None)
    if voice:
        conn.asr_vad_frame_delivery = (epoch, received, 0., delay)
    elif gap is not None and gap[0] == epoch:
        conn.asr_vad_frame_delivery = (epoch, received,
                                       max(gap[2], _ms(received - gap[1])), max(gap[3], delay))


def capture_details(conn, timing, end):
    from core.utils.fast_stop import capture_epoch
    epoch = capture_epoch(conn)
    timing['capture_epoch'] = epoch
    if type(end) is not int or timing.get('origin_kind') != 'SERVER_VAD_FRAME':
        return
    position = getattr(conn, 'asr_vad_position', None)
    if position is None or position[0] != epoch:
        return
    _, last_voice, reset = position
    decision = getattr(conn, 'asr_vad_decision', None)
    timing.update(vad_first_window_end=getattr(conn, 'asr_first_vad_window', None),
                  vad_end_sample=last_voice, vad_reset_reason=reset)
    if decision is not None and decision[0] == epoch:
        _, reason, sample, threshold_ms, evaluated = decision
        timing.update(endpoint_reason=reason, endpoint_eval=evaluated, endpoint_sample=sample,
                      vad_threshold_ms=threshold_ms)
        if threshold_ms is not None:
            timing['vad_deadline_sample'] = (last_voice + threshold_ms * 16) & _SAMPLE_MASK
    # The final submitted PCM may be longer than the quiet condition (partial
    # VAD window or an explicit interruption-tail check). Report both times.
    quiet = (end - last_voice) & _SAMPLE_MASK
    if 0 <= quiet <= 30 * 16000:
        timing['vad_quiet_ms'] = round(quiet / 16)
    gap = getattr(conn, 'asr_vad_frame_delivery', None)
    if gap is not None and gap[0] == epoch:
        timing['max_receive_gap_ms'], timing['max_vad_queue_ms'] = gap[2:]


def detach(conn, utterance):
    timing = utterance.timing if utterance.timing is not None else {}
    if (getattr(getattr(utterance, 'playback', None), 'client_is_speaking', None) is False
            and getattr(utterance, 'interrupt_boundary', None) is None
            and getattr(utterance, 'duplex_capture', None) is None):
        timing['capture_without_playback'] = True
    from core.utils.owner_interruption import remote_question
    if remote_question(conn, getattr(utterance, 'owner_pause', None)):
        timing['capture_during_owner_pause'] = True
    pcm = b"".join(utterance)
    timing['capture_ms'] = round(len(pcm) / 32)
    trace = segment(conn)
    if trace is None:
        return
    span = getattr(utterance, "duplex_capture", None)
    end = (span.end & _SAMPLE_MASK) if span else sample_end(conn)
    utterance.asr_timing = trace
    utterance.asr_timing_end = end
    if utterance.timing is not None:
        utterance.timing["asr_segment"] = trace.ident
    from core.utils.device_diagnostics import diagnostic
    diagnostic(conn, 'owner_stage', trace.ident, 'CAPTURE', 'ENDPOINT',
               {'captureVersion': 60, 'captureMs': timing['capture_ms']})
    from core.utils.s31_owner_turn import applies, window_open
    if applies(conn):
        # Read the window at the microphone endpoint, before the utterance waits in the ASR queue.
        utterance.owner_window_open = window_open(conn, len(pcm) / 32000)
        if utterance.owner_window_open:
            utterance.s31_listen_window = getattr(conn, 's31_listen_window', None)
    origin = timing.get('origin_kind')
    wait = (_ms(timing['asr_queued'] - timing['origin'])
            if origin in ('SERVER_VAD_FRAME', 'SERVER_MANUAL_STOP') else None)
    evaluated = timing.get('endpoint_eval')
    trace.event("ENDPOINT", captureEpoch=timing.get('capture_epoch'), origin=origin,
                firstVadVoiceWindowEndSample=timing.get('vad_first_window_end'),
                lastVadVoiceSample=timing.get('vad_end_sample'),
                quietDeadlineSample=timing.get('vad_deadline_sample'),
                quietThresholdMs=timing.get('vad_threshold_ms'),
                lastResetReason=timing.get('vad_reset_reason'),
                endpointReason=timing.get('endpoint_reason'),
                evaluatedSample=timing.get('endpoint_sample'),
                evaluatedMonoMs=round(evaluated * 1000, 2) if evaluated is not None else None,
                lastServerVadFrameMonoMs=round(timing['origin'] * 1000, 2) if origin == 'SERVER_VAD_FRAME' else None,
                evaluatedToDetachMs=_ms(timing['asr_queued'] - evaluated) if evaluated is not None else None,
                serverAnchorToEndpointMs=wait, captureQuietMs=timing.get('vad_quiet_ms'),
                maxReceiveGapMs=timing.get('max_receive_gap_ms'), maxVadQueueMs=timing.get('max_vad_queue_ms'),
                bargeProbeTimeout=bool(getattr(utterance, 'barge_probe_timeout', False)),
                postStopSpeech=bool(getattr(utterance, 'barge_probe_timeout', False)
                                    and not utterance.playback.client_is_speaking),
                **_pcm_fields(pcm, end))


def queued(utterance):
    trace = getattr(utterance, "asr_timing", None)
    if trace is not None:
        utterance.asr_dispatch_at = time.monotonic()
        trace.event("FINAL_QUEUE")


class Attempt:
    def __init__(self, trace, kind, pcm, end):
        self.trace, self.kind, self.pcm, self.end = trace, kind, pcm, end
        self.started = time.monotonic()
        self.primary_return = None

    def text_available(self, result):
        available = bool(result.get("content")) if isinstance(result, dict) else bool(result)
        self.trace.event("FINAL_TEXT", available=available,
                         recognitionWorkMs=_ms(time.monotonic() - self.started),
                         postModelMs=(_ms(time.monotonic() - self.primary_return)
                                      if self.primary_return is not None else None))

    def uses_preparation(self, span):
        self.trace.event("REUSE_PREPARED", preparedReturned=span.task.done())


@contextmanager
def attempt(trace, kind, pcm=b"", end=None, *, queued_at=None, handler_started=None):
    if trace is None:
        yield None
        return
    active = Attempt(trace, kind, pcm, end)
    token = _CAPTURE.set(active)
    trace.event("RECOGNITION_BEGIN", kind=kind,
                finalQueueMs=_ms(handler_started - queued_at) if queued_at is not None else None,
                preDecodeMs=_ms(active.started - handler_started) if handler_started is not None else None,
                **_pcm_fields(pcm, end))
    try:
        yield active
    except asyncio.CancelledError:
        trace.event("RECOGNITION_EXPIRED", kind=kind)
        raise
    finally:
        _CAPTURE.reset(token)


def prepared_reuse(span):
    active = _CAPTURE.get()
    if active is not None:
        active.uses_preparation(span)


class NativeCall:
    def __init__(self, parent, operation, args):
        self.parent = parent
        self.trace = parent.trace
        name = getattr(operation, "__name__", type(operation).__name__)
        self.primary = name == "_generate"
        reader = type(getattr(operation, "__self__", None)).__name__
        self.backend = "SenseVoice" if self.primary else f"{reader}.{name}"
        self.kind = parent.kind
        if not self.primary and parent.kind != "control_review":
            self.kind = "control_review" if name in {"recognize_control", "recognize"} and "Stop" in reader else "acoustic_review"
        pcm = args[0] if args and isinstance(args[0], bytes) else None
        # Prefix recovery or a different input supplied to a separate decoder
        # can have a different range. Report its PCM key and length without
        # assigning it a sample interval from the original scope.
        self.fields = (_pcm_fields(pcm, parent.end if pcm == parent.pcm else None)
                       if pcm is not None else {})
        self.config = bool(args[2]) if self.primary and len(args) >= 3 else None
        self.invoked = time.monotonic()
        self.started = self.ended = self.model_at = None

    def log(self, event, **values):
        self.trace.event(event, backend=self.backend, kind=self.kind, parentKind=self.parent.kind,
                         **self.fields, **values)

    def submitted(self):
        n = self.trace.count(self.backend, self.fields.get("pcmKey"), self.fields.get("firstSample"),
                             self.fields.get("endSample"), self.config)
        self.log("NATIVE_QUEUE", samePcmRangeSubmission=n, multilingual=self.config)

    def begin(self):
        self.started = time.monotonic()
        token = _NATIVE.set(self)
        self.log("NATIVE_BEGIN", executorQueueMs=_ms(self.started - self.invoked))
        return token

    def finish(self, token, expired):
        self.ended = time.monotonic()
        try:
            self.log("NATIVE_RETURN", nativeWorkMs=_ms(self.ended - self.started), expired=expired)
        finally:
            _NATIVE.reset(token)

    def waiter_expired(self):
        self.log("WAITER_ENDED", nativeEntered=self.started is not None,
                 nativeCompleted=self.ended is not None)


def native_call(operation, args):
    parent = _CAPTURE.get()
    return NativeCall(parent, operation, args) if parent is not None else None


@contextmanager
def model_run(model, language):
    work = _NATIVE.get()
    if work is None:
        yield
        return
    work.model_at = time.monotonic()
    instance = blake2s(str(id(model)).encode(), key=_SALT, digest_size=8).hexdigest()
    work.log("MODEL_BEGIN", modelInstance=instance, language=language,
             modelLockWaitMs=_ms(work.model_at - work.started))
    try:
        yield
    finally:
        returned = work.parent.primary_return = time.monotonic()
        work.log("MODEL_RETURN", modelInstance=instance, inferenceMs=_ms(returned - work.model_at))
