"""A wake opens capture. The selected mode authorizes only the current utterance."""
from dataclasses import dataclass
from hashlib import sha256
import asyncio
import hmac
import json
import time


@dataclass(frozen=True)
class VoiceTurn:
    segment: str
    profile: str
    revision: str
    generation: int
    version: int
    voiceprint: bool

    def receipt(self, secret, device, session, content):
        end = int(time.time()) + 25
        digest = sha256(content.encode('utf-8')).hexdigest()
        values = ('s31-voice-turn-v2', device.lower(), session, self.segment, self.profile, self.revision,
                  str(self.voiceprint).lower(), str(self.version), digest, str(end))
        signature = hmac.digest(secret.encode('utf-8'), '\n'.join(values).encode('utf-8'), 'sha256').hex()
        return {'profile':self.profile, 'revision':self.revision, 'version':self.version,
                'voiceprint':self.voiceprint, 'expires':end, 'signature':signature}


def applies(conn):
    from core.utils.s31_owner_voiceprint import TARGET_DEVICE, requires_owner_voice
    return str(getattr(conn, 'device_id', '')).lower() == TARGET_DEVICE and requires_owner_voice(conn)


LISTEN_SECONDS = 15
REPEAT_TEXT = '请再说一遍。'
# Index order is the original firmware's WakePromptAudio::kClips.
COLD_GREETING_LINES = ('我在这里，今天有什么想聊的吗？', '我在听', '你说吧，我在听。',
                       '我来啦，有什么想和我聊的吗', '你好呀')


class ListenWindow:
    def __init__(self, kind, ticket, now, generation):
        self.kind, self.ticket = kind, ticket
        self.generation = generation
        self.greeting_end = None
        self.greeting_clip = None
        self.deadline = now + LISTEN_SECONDS
        self.voice_epoch = None
        self.retried = self.idle = False
        self.idle_receipt = asyncio.Event()

    def current(self, conn):
        return (getattr(conn, 's31_listen_window', None) is self
                and not conn.stop_event.is_set())

    async def send(self, conn, state):
        await conn.websocket.send(json.dumps({
            'type': 's31_listen_window', 'session_id': conn.session_id,
            'wake_kind': self.kind, 'ticket': self.ticket, 'state': state,
        }))


def open_for_wake(conn, kind=None, ticket=None):
    # A new wake can never approve an earlier ambiguous question.
    if getattr(conn,'s31_question_challenge',None) is not None:
        from core.utils.s31_question_challenge import cancel
        cancel(conn)
    # The board greeting and the following question may overlap.
    now = time.monotonic()
    conn.s31_wake_capture_until = now + LISTEN_SECONDS
    features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
    if not (kind and type(ticket) is int and 0 < ticket <= 0xffffffff
            and features.get('s31_listen_window_v1') is True and applies(conn)):
        return
    previous = getattr(conn, 's31_listen_window_task', None)
    if previous is not None and not previous.done():
        previous.cancel()
    notice = getattr(conn, 's31_repeat_notice_task', None)
    if notice is not None and not notice.done():
        notice.cancel()
    conn.s31_owner_active_until = 0.
    conn.s31_listen_window = window = ListenWindow(
        kind, ticket, now, getattr(conn, 'audio_input_generation', 0))
    conn.s31_listen_window_task = asyncio.create_task(_expire_window(conn, window))


def window_open(conn, duration=0):
    now = time.monotonic()
    window = getattr(conn, 's31_listen_window', None)
    if window is not None:
        from core.utils.fast_stop import capture_epoch
        return (not window.idle and (now <= window.deadline
                                    or window.voice_epoch == capture_epoch(conn)))
    began = now - min(max(0., duration), 30.)
    return max(getattr(conn, 's31_wake_capture_until', 0.),
               getattr(conn, 's31_owner_active_until', 0.)) >= began


def accept_words(conn):
    until = time.monotonic() + max(1, int(conn.config.get('close_connection_no_voice_time', 120)))
    conn.s31_owner_active_until = until
    window = getattr(conn, 's31_listen_window', None)
    if window is not None and not window.idle:
        window.deadline = until
    conn.last_activity_time = time.time() * 1000
    conn.last_voice_activity_time = conn.last_activity_time


def observe_voice(conn, frame):
    window = getattr(conn, 's31_listen_window', None)
    if window is None or window.idle:
        return
    from core.utils.fast_stop import capture_epoch
    epoch = capture_epoch(conn)
    if window.voice_epoch == epoch:
        return
    first = getattr(conn, 'asr_first_vad_window', None)
    sample = getattr(frame, 'sample_end', None)
    acquired = getattr(frame, 'acquired_at', None)
    if type(first) is not int or type(sample) is not int or acquired is None:
        return
    # A first voiced window is marked on confirmation, after its physical onset.
    samples = (sample - first) & 0xffffffff
    if samples < 480000 and acquired - samples / 16000 - .064 <= window.deadline:
        window.voice_epoch = epoch


def _busy(conn, window):
    from core.utils.fast_stop import capture_epoch
    from core.utils.owner_interruption import fixed_prompt_playing
    if (getattr(conn, 'client_is_speaking', False) or fixed_prompt_playing(conn)
            or (getattr(conn, 'client_have_voice', False) and window.voice_epoch == capture_epoch(conn))
            or getattr(conn, 's31_endpoint_continuation', None) is not None):
        return True
    processing = getattr(conn, 'audio_processing_task', None)
    if processing is not None and not processing.done():
        return True
    output = getattr(conn, 'ordered_output', None)
    if output is not None and output.sentence == conn.sentence_id and not output.finished.is_set():
        return True
    for name in ('recognition_dispatcher', 'recognized_turn_dispatcher'):
        worker = getattr(conn, name, None)
        if worker is not None and (worker.pending or worker.active is not None):
            return True
    return False


async def _expire_window(conn, window):
    from core.utils.audio_input import dialogue_input_current, enter_standby
    from websockets.exceptions import ConnectionClosed
    try:
        while window.current(conn) and dialogue_input_current(conn):
            # Leave time for indexed frames already crossing the microphone/VAD
            # boundary. This does not renew the window for later speech.
            remaining = window.deadline + .128 - time.monotonic()
            if remaining > 0:
                await asyncio.sleep(remaining)
                continue
            if _busy(conn, window):
                await asyncio.sleep(.05)
                continue
            if not enter_standby(conn, closing=False, reason='WAKE_WINDOW_EXPIRED'):
                return
            window.idle = True
            conn.reset_audio_states()
            for _ in range(2):
                if not window.current(conn) or conn.dialogue_input_phase != 'idle':
                    return
                await window.send(conn, 'idle')
                try:
                    await asyncio.wait_for(window.idle_receipt.wait(), 1.2)
                    return
                except asyncio.TimeoutError:
                    pass
            conn.logger.bind(tag=__name__).info('S31_WINDOW_IDLE_UNCONFIRMED ticket={}', window.ticket)
            return
    except (ConnectionClosed, OSError):
        return


def receive_window_ack(conn, msg):
    window = getattr(conn, 's31_listen_window', None)
    if (window is None or msg.get('session_id') != conn.session_id
            or msg.get('wake_kind') != window.kind or msg.get('ticket') != window.ticket):
        return
    status = msg.get('result')
    if status not in ('idle', 'repeat_shown', 'repeat_queued', 'stale'):
        return
    if status in ('idle', 'stale') and window.idle:
        window.idle_receipt.set()
    conn.logger.bind(tag=__name__).info(
        'S31_LISTEN_WINDOW_ACK ticket={} kind={} result={} wakeReady={}',
        window.ticket, window.kind, status, msg.get('wake_ready') is True)


def receive_cold_greeting_end(conn, msg):
    features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
    window = getattr(conn, 's31_listen_window', None)
    ticket, sample, clip = msg.get('ticket'), msg.get('playback_end_sample'), msg.get('clip')
    if (features.get('s31_cold_greeting_end_v1') is not True or window is None
            or not window.current(conn) or window.kind != 'idle' or window.idle
            or window.greeting_end is not None or not msg.get('session_id')
            or msg['session_id'] != conn.session_id
            or type(ticket) is not int or ticket != window.ticket
            or window.generation != getattr(conn, 'audio_input_generation', 0)
            or type(sample) is not int or not 0 <= sample <= 0xffffffff
            or type(clip) is not int or not 0 <= clip < len(COLD_GREETING_LINES)):
        return
    window.greeting_end = sample
    window.greeting_clip = clip
    conn.logger.bind(tag=__name__).info(
        'S31_COLD_GREETING_BOUNDARY ticket={} sample={} clip={}', ticket, sample, clip)


def remember_listening_greeting_end(conn, ticket, sample):
    window = getattr(conn, 's31_listen_window', None)
    if (window is not None and window.kind == 'listening' and window.ticket == ticket
            and window.current(conn) and window.generation == getattr(conn, 'audio_input_generation', 0)):
        window.greeting_end = sample


def opening_contains(conn, generation, sample):
    window = getattr(conn, 's31_listen_window', None)
    return (window is not None and window.current(conn) and not window.idle
            and window.generation == generation and window.greeting_end is not None
            and type(sample) is int and ((window.greeting_end - sample) & 0xffffffff) < 0x80000000)


def _cold_greeting_overlaps(window, timing):
    capture = timing.get('capture_epoch')
    first = timing.get('vad_first_window_end')
    return (window.greeting_end is not None and capture and capture[0] == window.generation
            and type(first) is int and type(timing.get('vad_end_sample')) is int
            and ((window.greeting_end - first) & 0xffffffff) < 0x80000000)


def cold_greeting_overlap(conn, utterance):
    window = getattr(utterance, 's31_listen_window', None)
    if (window is None or window.kind != 'idle' or window.idle or not window.current(conn)
            or getattr(utterance, 'wake_followup', None) != 'idle'
            or not _cold_greeting_overlaps(window, getattr(utterance, 'timing', None) or {})):
        return None
    return window


def matches_cold_greeting_echo(conn, utterance, result):
    window = cold_greeting_overlap(conn, utterance)
    if window is None or window.greeting_clip is None:
        return False
    from core.utils.speech_semantics import echo_text
    from core.utils.speech_intents import text_content
    # Only a transcript containing the board's own words is discarded. A new
    # question with any additional words can overlap the end of playback.
    words = echo_text(text_content(result))
    # Following a native wake, a standalone listening/greeting check in the
    # same acoustic span is already fulfilled by the board's active prompt.
    if words in ('你在吗', '在吗'):
        return True
    words = words.rstrip('呀啊哟哦啦呢吧吗')
    return len(words) >= 2 and words in echo_text(COLD_GREETING_LINES[window.greeting_clip])


def offer_repeat(conn, utterance):
    window = getattr(utterance, 's31_listen_window', None)
    from core.utils.owner_interruption import fixed_prompt_playing
    if (window is None or not window.current(conn) or window.idle or window.retried
            or getattr(conn, 'client_is_speaking', False) or fixed_prompt_playing(conn)):
        return False
    timing = getattr(utterance, 'timing', None) or {}
    first, last = timing.get('vad_first_window_end'), timing.get('vad_end_sample')
    exact_end = getattr(conn, 's31_owner_prompt_end_exact', None)
    if (window.kind == 'listening' and type(last) is int and type(exact_end) is int
            and ((exact_end - last) & 0xffffffff) <= 64000):
        conn.logger.bind(tag=__name__).info('S31_EMPTY_GREETING_CAPTURE ticket={} vadEnd={} promptEnd={}',
                                          window.ticket, last, exact_end)
        return False
    prompt_end = exact_end
    if window.kind == 'idle' and getattr(utterance, 'wake_followup', None) == 'idle':
        end = window.greeting_end
        capture = timing.get('capture_epoch')
        if (end is None or not capture or capture[0] != window.generation
                or type(first) is not int or type(last) is not int):
            conn.logger.bind(tag=__name__).info(
                'S31_EMPTY_COLD_GREETING_UNCONFIRMED ticket={} vadFirst={} vadEnd={}',
                window.ticket, first, last)
            return False
        # A NON_SPEECH VAD segment may straddle the last sound of the cue.
        # Suppress its repeat if the detected activity began during playback.
        # Only retry is gated; ASR and accepted input do not wait for this receipt.
        if _cold_greeting_overlaps(window, timing):
            conn.logger.bind(tag=__name__).info(
                'S31_EMPTY_COLD_GREETING ticket={} vadFirst={} vadEnd={} promptEnd={}',
                window.ticket, first, last, end)
            return False
        prompt_end = end
    live = getattr(utterance, 'verified_live_capture', None)
    preview = getattr(live, 'partial', None)
    # An empty final can ask for a repeat when the live recognizer saw words
    # from this question. A bare VAD hit cannot extend any listening window.
    if (not preview or type(preview[1]) is not int or (type(prompt_end) is int and
            ((prompt_end - preview[1]) & 0xffffffff) < 0x80000000)):
        conn.logger.bind(tag=__name__).info(
            'S31_NO_QUESTION_RETRY ticket={} vadFirst={} vadEnd={} promptEnd={}',
            window.ticket, first, last, prompt_end)
        return False
    window.retried = True
    window.deadline = time.monotonic() + LISTEN_SECONDS
    conn.s31_wake_capture_until = window.deadline
    conn.last_activity_time = time.time() * 1000
    conn.s31_repeat_notice_task = asyncio.create_task(_send_repeat(conn, window))
    conn.logger.bind(tag=__name__).info('S31_EMPTY_ASR_RETRY ticket={}', window.ticket)
    return True


async def _send_repeat(conn, window):
    from core.utils import child_safety
    from core.utils.audio_input import dialogue_input_current
    from core.utils.fast_stop import capture_epoch
    from websockets.exceptions import ConnectionClosed
    epoch = capture_epoch(conn)

    def current():
        return (window.current(conn) and not window.idle and dialogue_input_current(conn, epoch[0])
                and capture_epoch(conn) == epoch and window.voice_epoch != epoch
                and not getattr(conn, 'client_is_speaking', False))

    try:
        if not current():
            return
        await window.send(conn, 'repeat')
        if not child_safety.required(conn):
            child_safety.prepare_review_settings(conn)
            await asyncio.sleep(0)
            pending = getattr(conn, 's31_review_settings_task', None)
            if pending is not None:
                await asyncio.wait_for(asyncio.shield(pending), .9)
        if not current() or not child_safety.required(conn):
            return
        reviewed = await child_safety.review(conn, REPEAT_TEXT, 'OUTPUT', deadline=time.monotonic() + 2.)
        if (current() and reviewed.get('allowed') is True and reviewed.get('reviewId')
                and reviewed.get('reviewSource') == 'MODEL'
                and reviewed.get('_reviewSnapshot') == child_safety.snapshot(conn)):
            await window.send(conn, 'repeat_audio')
    except (asyncio.TimeoutError, ConnectionClosed, OSError):
        return

