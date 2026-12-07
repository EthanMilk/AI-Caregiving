"""A signed S31 can park its speaker while one new question is authenticated."""
import asyncio
from collections import deque
from dataclasses import dataclass, field
import json
from queue import Empty
import re
import time
from websockets.exceptions import ConnectionClosed

from core.utils.s31_owner_voiceprint import requires_owner_voice


CLOCK_MASK = 0xffffffff
BEFORE_HALF_WRAP = 0x80000000
PREFIX_SAMPLES = 9600
# The board resumes on its own after eight seconds if this service disappears.
QUESTION_SECONDS = 3.5
EMPTY_PROBE_SECONDS = .72
TURN_SECONDS = 6.5
WAKE_FOLLOWUP_SECONDS = 8.0


@dataclass
class OwnerInterruption:
    ticket: int
    sentence: str
    prompt: int
    sample: int
    generation: int
    wake: bool
    opened: float
    keep_capture: bool = False
    quiet: bool = False
    post_drain_voice: bool = False
    detached: bool = False
    compared: bool = False
    committed: bool = False
    released: asyncio.Event = field(default_factory=asyncio.Event)
    resolved: asyncio.Event = field(default_factory=asyncio.Event)

    def valid(self, conn):
        return (getattr(conn, 'owner_interruption', None) is self and not self.released.is_set()
                and self.generation == getattr(conn, 'audio_input_generation', 0)
                and getattr(conn, 'dialogue_input_phase', 'listening') == 'listening')


def supported(conn):
    return ((getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_owner_pause_v1') is True
            and getattr(conn, 'client_listen_mode', None) == 'realtime')


def wake_flow_supported(conn):
    features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
    return features.get('s31_wake_flow_v1') is True


def arm_wake_followup(conn, source, ticket=None):
    from core.utils.s31_owner_turn import open_for_wake
    open_for_wake(conn, source, ticket)
    conn.s31_wake_followup = (getattr(conn, 'audio_input_generation', 0),
                              time.monotonic() + WAKE_FOLLOWUP_SECONDS, source)


def wake_followup(conn):
    pending = getattr(conn, 's31_wake_followup', None)
    if (pending and pending[0] == getattr(conn, 'audio_input_generation', 0)
            and time.monotonic() < pending[1]
            and getattr(conn, 'dialogue_input_phase', 'listening') == 'listening'):
        return pending[2]
    return None


def finish_wake_followup(conn):
    conn.s31_wake_followup = None


def fixed_prompt_playing(conn):
    fixed = getattr(conn, 's31_listening_wake', None)
    return bool(fixed and fixed[2])


def _uint32(value):
    return type(value) is int and 0 <= value <= CLOCK_MASK


def _recent_pcm(conn):
    generation = getattr(conn, 'audio_input_generation', 0)
    old = getattr(conn, 'owner_pause_prefix', None)
    if old is None or old[0] != generation:
        features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
        # Preserve the decoder lookahead and one network round trip for an immediate question.
        limit = 65 if features.get('s31_stream_wake_v1') is True else 31
        old = conn.owner_pause_prefix = (generation, deque(maxlen=limit))
    return old[1]


def post_wake_frames(conn, cutoff):
    # A mic packet can reach the server before the native wake notice.
    return [(end, pcm) for end, pcm in _recent_pcm(conn)
            if 0 < ((end - cutoff) & CLOCK_MASK) < BEFORE_HALF_WRAP]


def contiguous_suffix(frames):
    """Keep only the indexed PCM that actually reaches the current sample."""
    first = len(frames) - 1
    while first > 0:
        end, pcm = frames[first]
        if ((end - frames[first - 1][0]) & CLOCK_MASK) != len(pcm) // 2:
            break
        first -= 1
    return frames[first:]


def admit_frame(conn, pcm, sample):
    """Buffer the onset without sending playback-contaminated input to ASR."""
    if not supported(conn) or not _uint32(sample):
        return True
    boundary = getattr(conn, 's31_named_capture_boundary', None)
    if boundary and boundary[0] == getattr(conn, 'audio_input_generation', 0):
        after = (sample - boundary[1]) & CLOCK_MASK
        if not 0 < after < BEFORE_HALF_WRAP:
            return False
        if after > 32000:
            conn.s31_named_capture_boundary = None
    if (getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_stream_wake_v1') is True:
        from core.utils.s31_stream_wake import observe
        observe(conn, pcm, sample)
    _recent_pcm(conn).append((sample, pcm))
    selected = getattr(conn, 'owner_interruption', None)
    if selected is not None and selected.valid(conn):
        return (not selected.detached and
                (selected.keep_capture or
                 ((sample - (selected.sample - PREFIX_SAMPLES)) & CLOCK_MASK) < BEFORE_HALF_WRAP))
    if (getattr(conn, 'client_is_speaking', False) or
            (fixed_prompt_playing(conn) and not wake_flow_supported(conn))):
        conn.s31_playback_pcm_gap = True
        conn.duplex_microphone = None
        return False
    return True


def capturing(conn):
    selected = getattr(conn, 'owner_interruption', None)
    return selected if selected and selected.valid(conn) and not selected.detached else None


def remote_question(conn, selected):
    return (selected is not None and bool(selected.sentence) and not selected.wake
            and not selected.keep_capture and selected.valid(conn)
            and conn.sentence_id == selected.sentence
            and not getattr(conn, 'client_abort', False))


def greeting_question(conn, selected):
    # The board sends a matching quiet receipt after its local playback fence.
    # Retain the approved capture when the matching greeting end arrives later.
    fixed = getattr(conn, 's31_listening_wake', None)
    return (selected is not None and selected.keep_capture and selected.quiet
            and not selected.sentence and not selected.wake and selected.prompt
            and fixed is not None and fixed[0] == selected.prompt and selected.valid(conn)
            and not getattr(conn, 'client_is_speaking', False))


def defer_endpoint(selected):
    return selected is not None and selected.wake and time.monotonic() - selected.opened < 1.35


async def _command(conn, selected, action):
    await conn.websocket.send(json.dumps({
        'type': 's31_owner_pause', 'session_id': conn.session_id,
        'ticket': selected.ticket, 'action': action,
    }))


def _release(conn, selected):
    if getattr(conn, 'owner_interruption', None) is not selected:
        return
    selected.released.set()
    selected.resolved.set()
    conn.owner_interruption = None
    _recent_pcm(conn).clear()


async def resume(conn, selected):
    if getattr(conn, 'owner_interruption', None) is not selected or selected.committed:
        return
    try:
        await _command(conn, selected, 'resume')
    finally:
        _release(conn, selected)
        if not selected.detached and not selected.keep_capture:
            conn.reset_audio_states()
        conn.logger.bind(tag=__name__).info('S31_OWNER_PAUSE_RESUME ticket={}', selected.ticket)


async def _timeout(conn, selected):
    try:
        await asyncio.wait_for(selected.released.wait(), EMPTY_PROBE_SECONDS)
        return
    except asyncio.TimeoutError:
        if (selected.valid(conn) and selected.quiet and not selected.wake and not selected.detached
                and not selected.post_drain_voice and not getattr(conn, 'client_have_voice', False)):
            try:
                await resume(conn, selected)
            except (ConnectionClosed, OSError, RuntimeError):
                pass
            return
    try:
        await asyncio.wait_for(selected.released.wait(), QUESTION_SECONDS - EMPTY_PROBE_SECONDS)
        return
    except asyncio.TimeoutError:
        if (selected.detached or selected.post_drain_voice) and not selected.released.is_set():
            try:
                await asyncio.wait_for(selected.released.wait(), TURN_SECONDS - QUESTION_SECONDS)
                return
            except asyncio.TimeoutError:
                pass
    try:
        await resume(conn, selected)
    except (ConnectionClosed, OSError, RuntimeError):
        pass


async def named_cut(conn, message, ticket, sentence, prompt, sample):
    features = conn.welcome_msg['features']
    if features.get('s31_named_wake_cut_v1') is not True or message.get('wake') is not True:
        return
    last = getattr(conn, 'owner_pause_last_ticket', 0)
    if last and not 0 < ((ticket - last) & CLOCK_MASK) < BEFORE_HALF_WRAP:
        return
    cue_sample = message.get('cue_sample')
    fixed = getattr(conn, 's31_listening_wake', None)
    parent = message.get('parent_ticket', 0)
    if not _uint32(parent): return
    if parent:
        active = getattr(conn,'s31_interrupt_prompt',None)
        if (features.get('s31_repeat_wake_v1') is not True or sentence or prompt or cue_sample is not None or
                not active or active[0] != parent or active[1] != getattr(conn,'audio_input_generation',0)
                or time.monotonic() >= active[2] or
                getattr(conn,'client_is_speaking',False) and not getattr(conn,'client_abort',False)):
            return
        kind = 'repeat_greeting'
    elif sentence:
        if sentence != getattr(conn, 'sentence_id', None) or cue_sample is not None:
            return
        kind = 'answer'
    elif cue_sample is not None:
        cue = getattr(conn, 's31_last_question_cue', None)
        if (prompt or not _uint32(cue_sample) or not cue or cue['sample'] != cue_sample
                or cue.get('generation') != getattr(conn, 'audio_input_generation', 0)
                or (sample - cue_sample) & CLOCK_MASK > 64000):
            return
        kind = 'cue'
    else:
        if (getattr(conn, 'client_is_speaking', False) or
                (not fixed or fixed[0] != prompt) and (prompt or wake_followup(conn) != 'idle')):
            return
        kind = 'greeting'

    from core.utils.audio_input import begin_capture, enqueue_audio
    lead = post_wake_frames(conn, sample)
    selected = getattr(conn, 'owner_interruption', None)
    if selected is not None:
        _release(conn, selected)
    else:
        _recent_pcm(conn).clear()
    conn.owner_pause_last_ticket = ticket
    conn.s31_named_cut_receipt = (ticket, sentence, sample)
    if features.get('s31_greeting_handoff_v1') is True:
        conn.s31_local_cut_scope = (conn.session_id, ticket, sentence)
    board_tick = message.get('board_ms')
    conn.logger.bind(tag=__name__).info(
        'S31_NAMED_WAKE_BEGIN ticket={} target={} sample={} boardSendMs={}',
        ticket, kind, sample, board_tick if _uint32(board_tick) else None)
    # Fence prior ASR, routing and queued microphone work before accepting the new question.
    word_end = None
    if features.get('s31_wake_route_v1') is True:
        from core.utils.s31_stream_wake import matched_end
        word_end = matched_end(conn, sample)
    begin_capture(conn)
    if word_end is not None:
        conn.s31_wake_word_end = (conn.audio_input_generation, word_end)
    conn.s31_playback_pcm_gap = False
    conn.s31_named_capture_boundary = (conn.audio_input_generation, sample)
    conn.s31_owner_prompt_end = None
    conn.s31_owner_prompt_end_exact = None
    arm_wake_followup(conn, 'interrupt', ticket)
    if features.get('s31_repeat_wake_v1') is True:
        repeat = features.get('s31_greeting_handoff_v1') is True
        conn.s31_interrupt_prompt = ((ticket, conn.audio_input_generation, time.monotonic() + 4.5)
                                     if repeat or not parent else None)
    conn.last_activity_time = time.time() * 1000
    if sentence or kind == 'cue':
        from core.handle.abortHandle import handleAbortMessage
        await handleAbortMessage(conn, preserve_input=True)
    if conn.s31_named_capture_boundary == (conn.audio_input_generation, sample):
        for end, pcm in lead:
            enqueue_audio(conn, pcm, end)
    conn.logger.bind(tag=__name__).info('S31_NAMED_WAKE_CUT ticket={} target={} retainedFrames={}',
                                        ticket, kind, len(lead))


async def receive(conn, message):
    if (not supported(conn) or not requires_owner_voice(conn)
            or message.get('session_id') != conn.session_id
            or getattr(conn, 'dialogue_input_phase', 'listening') != 'listening'):
        return
    ticket, prompt, sample = (message.get(key) for key in ('ticket', 'prompt_ticket', 'capture_sample'))
    sentence, phase = message.get('sentence_id'), message.get('phase')
    if (not all(map(_uint32, (ticket, prompt, sample))) or not ticket
            or not isinstance(sentence, str)
            or (sentence and (prompt or not re.fullmatch('[a-f0-9]{32}', sentence)))):
        return
    selected = getattr(conn, 'owner_interruption', None)
    if phase == 'named_cut':
        await named_cut(conn, message, ticket, sentence, prompt, sample)
        return
    if phase == 'named_drained':
        cut = getattr(conn, 's31_named_cut_receipt', None)
        elapsed = message.get('elapsed_ms')
        board_tick = message.get('board_ms')
        if (message.get('wake') is True and cut is not None and cut[:2] == (ticket, sentence)
                and _uint32(elapsed) and elapsed <= 2000 and _uint32(board_tick)
                and ((sample - cut[2]) & CLOCK_MASK) <= 32000):
            conn.s31_named_cut_receipt = None
            if (getattr(conn, 's31_local_cut_scope', None) == (conn.session_id, ticket, sentence)
                    and sentence):
                pending = getattr(conn, 'playback_stop_pending', None)
                if (isinstance(pending, dict) and pending.get('session_id') == conn.session_id
                        and pending.get('sentence_id') == sentence):
                    # This is the same old writer's actual hardware fence.
                    # A replacement greeting can now be audible while STOP arrives.
                    pending['state'] = 'named_drained'
                    if not pending['future'].done():
                        pending['future'].set_result(True)
                    conn.playback_stop_pending = None
            conn.logger.bind(tag=__name__).info(
                'S31_NAMED_WAKE_DRAINED ticket={} sample={} boardSendMs={} elapsedMs={}',
                ticket, sample, board_tick, elapsed)
        return
    if phase == 'begin':
        previous = getattr(conn, 'owner_pause_last_ticket', 0)
        if selected is not None or (previous and not 0 < ((ticket - previous) & CLOCK_MASK) < BEFORE_HALF_WRAP):
            return
        fixed = getattr(conn, 's31_listening_wake', None)
        if sentence:
            if (sentence != conn.sentence_id or not getattr(conn, 'client_is_speaking', False)
                    or getattr(conn, 'client_abort', False)):
                return
        elif (prompt and (not fixed or fixed[0] != prompt or not fixed[2])
              or getattr(conn, 'client_is_speaking', False)):
            return
        from core.utils.audio_input import enqueue_audio
        keep_capture = not sentence and wake_flow_supported(conn) and wake_followup(conn) is not None
        selected = conn.owner_interruption = OwnerInterruption(
            ticket, sentence, prompt, sample, getattr(conn, 'audio_input_generation', 0),
            message.get('wake') is True, time.monotonic(), keep_capture=keep_capture)
        conn.owner_pause_last_ticket = ticket
        if not keep_capture:
            lead = contiguous_suffix([(end, frame) for end, frame in _recent_pcm(conn)
                                     if ((end - (sample - PREFIX_SAMPLES)) & CLOCK_MASK) < BEFORE_HALF_WRAP])
            _recent_pcm(conn).clear()
            # Reuse the bounded prefix of a remote interruption exactly once.
            while True:
                try:
                    conn.asr_audio_queue.get_nowait()
                except Empty:
                    break
            conn.reset_audio_states()
            conn.s31_playback_pcm_gap = False
            conn.duplex_microphone = None
            conn.asr_playback_snapshot = None
            for end, frame in lead:
                enqueue_audio(conn, frame, end)
        conn.audio_capture_ready = True
        conn.logger.bind(tag=__name__).info('S31_OWNER_PAUSE_BEGIN ticket={} trigger={} local={}',
                                         ticket, 'wake' if selected.wake else 'speech', not sentence)
        asyncio.create_task(_timeout(conn, selected))
        return
    if selected is None or (ticket, sentence, prompt) != (selected.ticket, selected.sentence, selected.prompt):
        return
    if phase == 'quiet' and selected.valid(conn):
        selected.quiet = True
        elapsed = message.get('elapsed_ms')
        conn.logger.bind(tag=__name__).info(
            'S31_OWNER_PAUSE_QUIET ticket={} drainMs={} prior={} onsetSample={} quietSample={}', ticket,
            elapsed if _uint32(elapsed) else None, selected.sentence, selected.sample, sample)
    elif phase == 'wake' and selected.valid(conn):
        if not selected.wake:
            selected.wake = True
            conn.logger.bind(tag=__name__).info('S31_OWNER_PAUSE_WAKE ticket={}', ticket)
    elif phase == 'accepted' and selected.committed:
        selected.resolved.set()
    elif phase in ('expired', 'resumed', 'closed'):
        _release(conn, selected)
        if not selected.detached and not selected.keep_capture:
            conn.reset_audio_states()


async def permit_output(conn, sentence):
    selected = getattr(conn, 'owner_interruption', None)
    if selected is not None and selected.sentence and selected.sentence == sentence:
        await selected.released.wait()
        return conn.sentence_id == sentence and not getattr(conn, 'client_abort', False)
    return True


async def accept(conn, selected):
    if not selected.valid(conn) or not selected.quiet:
        return False
    selected.committed = True
    try:
        if selected.sentence:
            if conn.sentence_id != selected.sentence or getattr(conn, 'client_abort', False):
                return False
            if getattr(conn, 'client_is_speaking', False):
                from core.handle.abortHandle import handleAbortMessage
                await handleAbortMessage(conn, preserve_input=True)
        else:
            await _command(conn, selected, 'accept')
            try:
                await asyncio.wait_for(selected.resolved.wait(), .7)
            except asyncio.TimeoutError:
                selected.committed = False
                await resume(conn, selected)
                return False
            if selected.released.is_set() or selected.generation != getattr(conn, 'audio_input_generation', 0):
                return False
        conn.logger.bind(tag=__name__).info('S31_OWNER_PAUSE_ACCEPTED ticket={}', selected.ticket)
        return True
    finally:
        _release(conn, selected)
