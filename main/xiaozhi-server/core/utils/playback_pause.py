"""Negotiated position-preserving pause notices and sentence-scoped audio."""
import asyncio
import re
import time

_SENTENCE = re.compile(r"[0-9a-f]{32}")
ABANDON_REASONS = {"PROBE_TIMEOUT", "CAPTURE_GAP", "DECODE_BACKLOG", "WRITE_FAILED"}


def supported(conn):
    return getattr(conn, "welcome_msg", {}).get("features", {}).get("playback_pause_v1") is True


def envelope(conn, sentence, duration, payload):
    if not supported(conn):
        return b"XF" + bytes([duration]) + payload
    if not isinstance(sentence, str) or not _SENTENCE.fullmatch(sentence):
        raise ValueError("S31 audio requires a valid sentence ID")
    return b"XG" + bytes([duration]) + bytes.fromhex(sentence) + payload


def board_probe_evidence(message):
    word = message.get("probe_evidence")
    def coordinate(key):
        value = message.get(key)
        return value if type(value) is int and 0 <= value <= 0xffffffff else None
    if type(word) is not int or not 0 < word < (1 << 21):
        return {"boardTriggerSample": None, "boardDecisionSample": None, "boardEvidence": None}
    return {"boardTriggerSample": coordinate("probe_trigger_sample"),
            "boardDecisionSample": coordinate("probe_sample_end"), "boardEvidence": word,
            "triggerFlags": word & 3,
            "pairedReferenceValid": bool(word & 4) if word & ~3 else None,
            "residualVad": bool(word & 8) if word & ~3 else None,
            "independentMic": bool(word & 16) if word & 4 else None,
            "pitchedMic": bool(word & 32) if word & 4 else None,
            "freshAfterDma": bool(word & 64) if word & 4 else None,
            "boardReferenceQuiet": bool(word & 128) if word & 4 else None,
            "nearWindows": (word >> 8) & 31, "vadWindows": (word >> 13) & 31,
            "quietWindows": (word >> 18) & 7}


def accept_probe_event(conn, message):
    if (not supported(conn) or getattr(conn, "client_abort", False)
            or message.get("session_id") != conn.session_id):
        return False
    sentence = message.get("sentence_id")
    if not isinstance(sentence, str) or not _SENTENCE.fullmatch(sentence) or sentence != conn.sentence_id:
        return False
    generation, command, board_ms = (message.get(k) for k in
        ("playback_generation", "command_id", "board_monotonic_ms"))
    if any(type(value) is not int or not 0 <= value <= 0xffffffff
           for value in (generation, command, board_ms)) or not command:
        return False
    first = getattr(conn, "device_audio_generation", None)
    if first != (sentence, generation):
        return False
    state, reason = message.get("state"), message.get("reason")
    last = getattr(conn, "playback_probe", None)
    if last and last[0] == sentence:
        if last[1] != generation:
            return False
        difference = (command - last[2]) & 0xffffffff
        if difference >= 0x80000000 or difference == 0 and last[3] != "playback_paused":
            return False
    else:
        difference = 1
    if state == "playback_paused":
        if not difference or reason != "TX_DRAINED":
            return False
    elif state == "playback_resumed":
        if difference or (reason != "QUIET_REFERENCE_NO_NEAR_SPEECH" and not (
                reason == "CONTROL_RESUME" and getattr(conn, "s31_control_runner", None) is not None)):
            return False
    elif state == "playback_pause_cancel":
        if reason not in ABANDON_REASONS:
            return False
    else:
        return False
    previous_waiter = getattr(conn, "playback_probe_done", None)
    from core.utils.fast_stop import capture_epoch
    conn.playback_probe = (sentence, generation, command, state)
    conn.playback_probe_capture = ((conn.playback_probe, capture_epoch(conn))
                                   if state == "playback_paused" else None)
    conn.playback_probe_done = asyncio.Event() if state == "playback_paused" else None
    if previous_waiter is not None:
        previous_waiter.set()
    counters = {key: message[key] for key in ("pcm_cursor", "dma_from", "dma_done", "queued",
                "stale_packets", "stale_commands") if type(message.get(key)) is int
                and 0 <= message[key] <= 0xffffffff}
    flow = getattr(conn, "audio_flow_control", {})
    sent = flow.get("packet_count") if flow.get("sentence_id") == sentence else None
    conn.logger.bind(tag=__name__).info(
        "playback_probe sessionId={} sentenceId={} generation={} commandId={} "
        "state={} reason={} boardMonotonicMs={} sentPackets={} counters={}",
        conn.session_id, sentence, generation, command, state, reason, board_ms, sent, counters)
    capture = getattr(conn, 'capture_wire_position', None)
    processed = getattr(conn, 'processed_capture_sample_end', None)
    # RX cursor is the receipt anchor. Firmware with probe evidence supplies
    # event-time ADC coordinates separately.
    controlled = getattr(conn, 's31_control_runner', None) is not None
    conn.logger.bind(tag=__name__).info(
        "playback_probe_origin {}", {
            "session": conn.session_id, "sentence": sentence, "generation": generation,
            "command": command, "state": state, "reason": reason,
            "source": ("BOARD_LOCAL_PROBE" if not controlled or reason == "QUIET_REFERENCE_NO_NEAR_SPEECH"
                       else "CONTROL_COMMAND" if reason == "CONTROL_RESUME" else "CONTROL_OR_BOARD"),
            "boardMonotonicMs": board_ms, "captureEpoch": capture_epoch(conn),
            "rxSampleAtReceipt": capture[1] if isinstance(capture, tuple) and len(capture) == 2 else None,
            "processedSampleAtReceipt": processed, "serverPlaying": bool(getattr(conn, 'client_is_speaking', False)),
            **board_probe_evidence(message),
        })
    return True


class OrderedOutput:
    def __init__(self, session, sentence):
        self.session = session
        self.sentence = sentence
        self.started = None
        self.finished = asyncio.Event()
        self.completed = False


def reserve_ordered_output(conn, sentence):
    if not supported(conn) or not sentence:
        return None
    current = getattr(conn, 'ordered_output', None)
    if current is not None and current.session == conn.session_id and current.sentence == sentence:
        return current
    if current is not None and not current.finished.is_set():
        current.finished.set()
    conn.ordered_output = OrderedOutput(conn.session_id, sentence)
    return conn.ordered_output


def begin_ordered_output(conn, sentence):
    current = reserve_ordered_output(conn, sentence)
    if current is not None and current.started is None:
        current.started = time.monotonic()


def end_ordered_output(conn, sentence, *, completed):
    current = getattr(conn, 'ordered_output', None)
    if (current is not None and current.session == conn.session_id and current.sentence == sentence
            and not current.finished.is_set()):
        current.completed = completed
        current.finished.set()


async def let_prior_output_finish(conn, timing):
    '''Keep an ordinary capture behind a committed reply through first playback.

    Explicit controls and inputs captured during an active playback retain
    their own interruption paths. The routing dispatcher bounds this wait.
    '''
    current = getattr(conn, 'ordered_output', None)
    if (current is None or current.session != conn.session_id or current.sentence != conn.sentence_id
            or not isinstance(timing, dict) or timing.get('capture_without_playback') is not True
            or timing.get('origin_kind') != 'SERVER_VAD_FRAME'
            or type(timing.get('asr_queued')) not in (int, float)
            or (current.started is not None and timing['asr_queued'] > current.started)):
        return True
    epoch = timing.get('capture_epoch')
    if not isinstance(epoch, tuple) or not epoch:
        return True
    if epoch[0] != getattr(conn, 'audio_input_generation', 0):
        return False
    if not current.finished.is_set():
        conn.logger.bind(tag=__name__).info(
            "voice_input_waits_for_output sessionId={} segment={} captureEpoch={} priorSentence={}",
            conn.session_id, timing.get('asr_segment'), epoch, current.sentence)
        await current.finished.wait()
    return (current.completed and conn.session_id == current.session
            and current is getattr(conn, 'ordered_output', None)
            and conn.sentence_id == current.sentence and not conn.stop_event.is_set()
            and epoch[0] == getattr(conn, 'audio_input_generation', 0))


def invalidate(conn, sentence):
    end_ordered_output(conn, sentence, completed=False)
    probe = getattr(conn, "playback_probe", None)
    if probe is None or probe[0] == sentence:
        done = getattr(conn, "playback_probe_done", None)
        conn.playback_probe = None
        conn.playback_probe_capture = None
        conn.playback_probe_done = None
        if done is not None:
            done.set()


async def can_finish(conn, sentence, timeout=.8):
    """Wait for this output only. Recheck after every wake, including another pause."""
    if not supported(conn):
        return True
    session = conn.session_id
    deadline = time.monotonic() + timeout
    while (conn.session_id == session and conn.sentence_id == sentence
           and not getattr(conn, "client_abort", False)):
        stopped = getattr(conn, "stop_event", None)
        if stopped is not None and stopped.is_set():
            return False
        probe = getattr(conn, "playback_probe", None)
        if not probe or probe[0] != sentence or probe[3] == "playback_resumed":
            return True
        if probe[3] != "playback_paused":
            return False
        try:
            await asyncio.wait_for(conn.playback_probe_done.wait(), max(0, deadline - time.monotonic()))
        except asyncio.TimeoutError:
            return False
    return False
