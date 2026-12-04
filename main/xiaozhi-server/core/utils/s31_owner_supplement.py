'''Accept a locally approved S31 owner sample while preserving the original template.'''
import asyncio
import json
import os
import secrets
import time
from uuid import uuid4

from core.utils.s31_first_setup import FRAME_BYTES, PROMPT_PREFIX, spoken_digits
from core.utils.s31_initialization import READ_SECONDS, _current
from core.utils.s31_enrollment_capture import PhraseCapture, read_challenge
from core.utils.s31_owner_voiceprint import read_owner_metadata
from core.utils.s31_setup_screen import SetupScreen


def _local_reader(conn):
    for provider in (getattr(conn,'asr',None), getattr(conn,'_asr',None)):
        if type(provider).__module__ == 'core.providers.asr.fun_local':
            return provider


def _eligible(conn):
    owner = getattr(conn, 's31_owner_voiceprint', None)
    if (owner is not None and owner.profile_dir is not None and not owner.supplement_verified
            and getattr(conn, 's31_quality_session', False)
            and conn._signed_s31_voice() and not conn.need_bind
            and not conn.stop_event.is_set()
            and _local_reader(conn) is not None):
        return owner
    return None


def _valid(owner, grant):
    expires = grant.get('expires')
    current = read_owner_metadata(owner.profile_dir/'sample.json')
    return (grant.get('purpose') in ('primary','supplement') and owner.accepts_metadata(grant) and type(expires) in (int, float)
            and 0 < expires - time.time() <= 300
            and current.get('identityVersion') != 2 and grant.get('replaces') == owner.supplement
            and grant.get('replaces') == current.get('supplement')
            and (not current or owner.accepts_metadata(current)))


def arm_on_wake(conn):
    owner = _eligible(conn)
    if owner is None or getattr(conn, 's31_initialization_task', None) is not None:
        return
    grant = read_owner_metadata(owner.profile_dir/'approval.json')
    if _valid(owner, grant):
        conn.s31_owner_supplement_request = grant, time.monotonic() + 12


def capture_requested_supplement(conn, frame):
    capture = getattr(conn, 's31_supplement_capture', None)
    if capture is None:
        pending = getattr(conn, 's31_owner_supplement_request', None)
        if pending is None:
            return False
        request, expires = pending
        if expires <= time.monotonic():
            conn.s31_owner_supplement_request = None
            return False
        if frame.sample_end is None or len(frame.pcm) != FRAME_BYTES or not _current(conn, frame.generation):
            return False
        conn.s31_owner_supplement_request = None
        owner = _eligible(conn)
        if owner is None or not _valid(owner, request):
            return False
        approval = owner.profile_dir/'approval.json'
        claimed = owner.profile_dir/(request['supplement'] + '.claimed.json')
        try:
            if read_owner_metadata(approval) != request or claimed.exists():
                return False
            # Atomically consume the locally authorized request before accepting sound.
            approval.rename(claimed)
        except OSError:
            return False
        capture = PhraseCapture(frame.generation)
        conn.s31_supplement_capture = capture
        conn.s31_initialization_task = asyncio.create_task(_record(conn, capture, owner, request))
        return True

    if (not _current(conn, capture.generation) or frame.generation != capture.generation):
        capture.invalid = True
        capture.done.set()
        return True
    if capture.invalid or capture.start == float('inf'):
        return True
    if type(capture.screen_sample) is int and type(frame.sample_end) is int:
        since = (frame.sample_end-capture.screen_sample) & 0xffffffff
        if not 2400 <= since < 0x80000000:
            capture.before+=1
            return True
    elif frame.acquired_at is None or frame.acquired_at<capture.start:
        capture.before+=1
        return True
    if (frame.sample_end is None or len(frame.pcm) != FRAME_BYTES
            or getattr(frame.playback, 'client_is_speaking', False)
            or (capture.last_end is not None and
                frame.sample_end != ((capture.last_end + FRAME_BYTES // 2) & 0xffffffff))):
        capture.invalid = True
        capture.done.set()
        return True
    capture.last_end = frame.sample_end
    capture.add(conn, frame.pcm)
    return True


def _commit_sample(owner, request):
    record = {name: request[name] for name in ('device', 'revision', 'original', 'supplement')}
    record['identityVersion'] = 2
    temporary = owner.profile_dir/('.sample-' + uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(record, stream)
            stream.flush()
            os.fsync(stream.fileno())
        from filelock import FileLock
        with FileLock(str(owner.profile_dir/'enrollment.lock'),timeout=1):
            if not _valid(owner,request):
                raise ValueError('Owner enrollment changed')
            os.replace(temporary, owner.profile_dir/'sample.json')
        owner.supplement = record['supplement']
        owner.supplement_verified = True
    finally:
        temporary.unlink(missing_ok=True)


async def _record(conn, capture, owner, request):
    from core.handle.sendAudioHandle import send_display_message
    from core.providers.asr.base import ASRProviderBase

    screen = SetupScreen(conn)
    digits = f'{secrets.randbelow(10000):04d}'
    reason = 'DISPLAY_UNAVAILABLE'

    async def hear_prompt(device, pcm):
        frames = [pcm]
        audio = ASRProviderBase.AudioArtifacts(pcm_frames=frames, pcm_bytes=pcm, file_path=None, temp_path=None)
        text, _ = await _local_reader(device).speech_to_text(frames, device.session_id, audio)
        if isinstance(text, dict) and text.get('_asrStatus') == 'BUSY':
            return 'recognizer-busy'
        return 'matched' if spoken_digits(text, digits) else 'other-utterance'

    try:
        primary = request.get('purpose') == 'primary'
        receipt = await screen.present('请读出主人声纹口令' if primary else '补录主人声纹', PROMPT_PREFIX + '\n' + ' '.join(digits), (READ_SECONDS + 8)*1000)
        if receipt is not None and _current(conn, capture.generation) and not capture.invalid:
            conn.reset_audio_states()
            clock_mark=getattr(conn,'duplex_capture_clock',None)
            capture.screen_sample=clock_mark[0] if clock_mark else None
            capture.start = time.perf_counter() + .15
            conn.logger.bind(tag=__name__).info('S31_OWNER_SUPPLEMENT_READY')
            sample, read_reason = await read_challenge(conn, capture, hear_prompt, _current, READ_SECONDS)
            reason = read_reason or 'READ_NOT_CONFIRMED'
            if sample is not None and _valid(owner, request) and _current(conn, capture.generation):
                reason = 'PROVIDER_UNAVAILABLE'
                if await owner.register_supplement(request, _local_reader(conn)._pcm_to_wav(sample)):
                    reason = 'STATE_UNAVAILABLE'
                    if _valid(owner, request) and _current(conn, capture.generation):
                        if not primary:
                            _commit_sample(owner, request)
                        reason = 'PRIMARY_ADDED' if primary else 'ADDED'
                else:
                    reason = getattr(owner,'last_enrollment_outcome','PROVIDER_UNAVAILABLE')
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    finally:
        conn.logger.bind(tag=__name__).info('S31_ENROLLMENT_CAPTURE frames={} before={} reads={} peak={} lastRead={}',
            capture.total,capture.before,capture.reads,capture.peak,capture.final_read)
        capture.clear()
        try:
            await screen.clear()
        finally:
            if getattr(conn, 's31_supplement_capture', None) is capture:
                if _current(conn, capture.generation):
                    conn.reset_audio_states()
                conn.s31_supplement_capture = None
            conn.s31_initialization_task = None
        conn.logger.bind(tag=__name__).info('S31_OWNER_SUPPLEMENT_DONE result={}', reason)
        if not conn.stop_event.is_set():
            notice = {'PRIMARY_ADDED':'3D主人声纹已保存','ADDED':'3D远距离声纹已保存'}.get(reason,'本次未保存3D声纹')
            await send_display_message(conn, notice)
            # An acknowledged LCD card is visible after the normal listening face returns.
            result_screen = SetupScreen(conn)
            receipt = await result_screen.present('声纹识别', notice, 5500)
            conn.logger.bind(tag=__name__).info('S31_ENROLLMENT_RESULT_LCD visible={}', bool(receipt))
