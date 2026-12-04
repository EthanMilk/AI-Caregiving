"""Bind one local, visible challenge to an ambiguous owner's original question."""
import asyncio
import re
import secrets
import time

from core.utils.recognition_dispatcher import current_recognition
from core.utils.s31_enrollment_capture import PhraseCapture, read_challenge
from core.utils.s31_first_setup import FRAME_BYTES, TRANSCRIPT
from core.utils.s31_initialization import _current
from core.utils.s31_setup_screen import SetupScreen

READ_SECONDS = 20
REOFFER_SECONDS = 60
_offer_after = {}


def code_reading(text, digits):
    if isinstance(text, dict):
        if text.get('_asrStatus') or text.get('event') in ('Noise','Music','BGM'):
            return 'other-utterance'
        text = text.get('content')
    if not isinstance(text, str):
        return 'other-utterance'
    value = re.sub(r'[\s，。！？、；：,.!?:;]', '', text).translate(TRANSCRIPT)
    value = re.sub(r'^(?:我是主人|确认|口令是|口令)', '', value)
    if re.fullmatch(r'[0-9]{4}', value):
        return 'matched' if secrets.compare_digest(value,digits) else 'different-code'
    from core.utils.s31_streaming_input import standalone_question
    return 'new-question' if standalone_question(text) else 'other-utterance'


def cancel(conn):
    active = getattr(conn, 's31_question_challenge', None)
    if active is not None:
        active.invalid = True
        active.done.set()


def capture_frame(conn, frame):
    capture = getattr(conn, 's31_question_challenge', None)
    if capture is None:
        return False
    if not _current(conn,capture.generation) or frame.generation != capture.generation:
        cancel(conn)
        return False
    from core.utils.audio_input import resync_capture
    from core.utils.duplex_capture import IndexedMicrophone

    microphone = getattr(conn, 'duplex_microphone', None)
    if microphone is None or microphone.generation != frame.generation:
        microphone = conn.duplex_microphone = IndexedMicrophone(frame.generation)
    if len(frame.pcm) != FRAME_BYTES or not microphone.add(frame.sample_end, frame.pcm, private=True):
        cancel(conn)
        resync_capture(conn)
        return True
    conn.processed_capture_sample_end = frame.sample_end
    if capture.invalid or capture.start == float('inf'):
        return True
    delta = (frame.sample_end-capture.screen_sample) & 0xffffffff
    if delta < 1920 or delta >= 0x80000000:
        return True
    if (getattr(frame.playback,'client_is_speaking', False) or
            (capture.last_end is not None and frame.sample_end != ((capture.last_end+FRAME_BYTES//2)&0xffffffff))):
        cancel(conn)
        return True
    capture.last_end = frame.sample_end
    capture.add(conn,frame.pcm)
    return True


async def confirm(conn, owner, utterance, question_wav, segment, *, after_wake, profile_version):
    from core.providers.asr.base import ASRProviderBase
    from core.utils.s31_owner_supplement import _local_reader
    local = _local_reader(conn)
    device = conn.device_id.lower()
    generation = utterance.generation
    def same_turn():
        return (current_recognition(conn,utterance) and _current(conn,generation)
                and getattr(conn,'s31_owner_voiceprint',None) is owner
                and conn.device_credential_revision == owner.revision and conn._signed_s31_voice()
                and not conn.need_bind)
    if (not same_turn() or not segment or local is None
            or getattr(conn,'s31_initialization_task',None) is not None
            or getattr(conn,'s31_question_challenge',None) is not None
            or _offer_after.get(device,0)>time.monotonic()):
        return False
    # One potential authorization and one guess per displayed code. A new wake,
    # profile, discontinuity or connection invalidates this local operation.
    digits = f'{secrets.randbelow(10000):04d}'
    capture = PhraseCapture(generation)
    screen = SetupScreen(conn)
    conn.s31_question_challenge = capture
    _offer_after[device] = time.monotonic() + REOFFER_SECONDS
    started = time.monotonic()
    reason = 'DISPLAY_UNAVAILABLE'
    async def watch_availability():
        while not capture.done.is_set():
            await asyncio.sleep(.75)
            if not await owner.permits(profile_version):
                capture.invalid = True
                capture.done.set()
                return
    watcher = asyncio.create_task(watch_availability())
    async def read(_, pcm):
        artifacts = ASRProviderBase.AudioArtifacts(pcm_frames=[pcm],pcm_bytes=pcm,file_path=None,temp_path=None)
        text, _ = await local.speech_to_text([pcm],conn.session_id,artifacts)
        decision = code_reading(text,digits)
        if decision in ('different-code','new-question'):
            capture.invalid = True
            capture.done.set()
        return decision
    try:
        shown = await screen.present('确认刚才的问题','请只读这四个数字\n'+'  '.join(digits),(READ_SECONDS+2)*1000)
        mark = getattr(conn,'duplex_capture_clock',None)
        if not shown or not same_turn() or capture.invalid or not mark or type(mark[0]) is not int:
            return False
        capture.screen_sample = mark[0]
        capture.start = time.perf_counter()
        conn.reset_audio_states()
        conn.logger.bind(tag=__name__).info('S31_QUESTION_CHALLENGE segment={} stage=DISPLAYED',segment)
        pcm, failure = await read_challenge(conn,capture,read,lambda c,g:same_turn() and not capture.invalid,READ_SECONDS)
        if pcm is None or capture.invalid or not same_turn():
            reason = 'CANCELED' if capture.invalid or not same_turn() else (failure or 'CODE_UNVERIFIED')
            return False
        reason = 'SPEAKER_PAIR_NOT_CONFIRMED'
        if not await owner.permits(profile_version) or not await owner.confirm_question_speaker(question_wav,pcm,after_wake=after_wake):
            return False
        if capture.invalid or not same_turn() or time.monotonic()-capture.start > READ_SECONDS+5:
            reason = 'EXPIRED'
            return False
        reason = 'VERIFIED'
        return True
    finally:
        watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)
        capture.start = float('inf')
        capture.clear()
        try:
            await screen.clear()
        finally:
            if getattr(conn,'s31_question_challenge',None) is capture:
                conn.s31_question_challenge = None
                if _current(conn,generation):
                    conn.reset_audio_states()
            conn.logger.bind(tag=__name__).info('S31_QUESTION_CHALLENGE segment={} stage={} elapsedMs={}',
                                                segment,reason,round(1000*(time.monotonic()-started)))

