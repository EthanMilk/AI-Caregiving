"""One local, enrolled S31 owner match for a single captured turn."""
from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
from dataclasses import dataclass, replace
import json
import math
import os
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlsplit

import aiohttp
import numpy as np


LOCAL_OWNER_PORT = 18058
S31_COMPARISON_PORT = 18061
ACCEPTANCE_THRESHOLD = 0.10
DEFAULT_THRESHOLD = 0.50
TARGET_DEVICE = S31_DEVICE_MAC
PCM_BYTES_PER_SECOND = 32000
MAX_SAMPLE_BYTES = PCM_BYTES_PER_SECOND * 30
PROFILE_ID = re.compile('[0-9a-f]{32}')
REVISION = re.compile('[0-9a-f]{64}')

@dataclass(frozen=True)
class OwnerComparison:
    outcome: str
    score: float | None = None
    evidence: tuple = ()
    identity_matched: bool = False
    measurements: dict | None = None
    profile_version: int | None = None


def requires_owner_voice(conn):
    signed_s31 = getattr(conn, '_signed_s31_voice', None)
    return signed_s31 is not None and signed_s31() and not getattr(conn, 'need_bind', True)


def threshold_for(device):
    return ACCEPTANCE_THRESHOLD if device == TARGET_DEVICE else DEFAULT_THRESHOLD


def needs_replay_confirmation(comparison, device):
    return (comparison.outcome == 'PLAYBACK_OR_UNCERTAIN' and comparison.identity_matched
            and type(comparison.score) in (float, int) and math.isfinite(comparison.score)
            and threshold_for(device) <= comparison.score <= 1)


def condition_quiet_owner_sample(wav):
    """Raise very quiet canonical PCM for the speaker service's speech detector."""
    if (len(wav) < 46 or len(wav) % 2 or wav[:4] != b'RIFF'
            or wav[8:16] != b'WAVEfmt ' or wav[16:36] !=
            bytes.fromhex('10000000 0100 0100 803e0000 007d0000 0200 1000')
            or wav[36:40] != b'data' or int.from_bytes(wav[40:44], 'little') != len(wav)-44):
        return wav
    pcm = np.frombuffer(wav, dtype='<i2', offset=44).astype(np.int32)
    magnitude = np.abs(pcm)
    peak = int(magnitude.max())
    if not 32 <= peak < 5243:
        return wav
    q98 = float(np.percentile(magnitude, 98))
    if not 16 <= q98 < 1311:
        return wav
    gain = min(3., 3932. / q98, 32700. / peak)
    return wav[:44] + np.rint(pcm * gain).astype('<i2').tobytes()


def prepare_wake_owner_sample(wav):
    """Condition a weak or noise-limited wake follow-up once, before the enrolled comparison."""
    if (len(wav) < 44 + 16000 or len(wav) % 2 or wav[:4] != b'RIFF'
            or wav[8:36] != b'WAVEfmt ' + bytes.fromhex('10000000 0100 0100 803e0000 007d0000 0200 1000')
            or wav[36:40] != b'data' or int.from_bytes(wav[40:44], 'little') != len(wav) - 44):
        return wav
    pcm = np.frombuffer(wav, dtype='<i2', offset=44).astype(np.float32)
    # Estimate the room floor only from nonzero real frames. Right padding is digital silence.
    size, hop = 320, 160
    framed = np.lib.stride_tricks.sliding_window_view(pcm, size)[::hop]
    rms = np.sqrt(np.mean(framed * framed, axis=1))
    live = rms > 3.
    if np.count_nonzero(live) < 16:
        return condition_quiet_owner_sample(wav)
    floor, voiced = np.percentile(rms[live], (20, 85))
    if voiced < 1.8 * floor or voiced < 10:
        return condition_quiet_owner_sample(wav)
    quiet = live & (rms <= floor)
    if floor >= 10 and np.count_nonzero(quiet) >= 6 and voiced < 14 * floor:
        # Weighted overlap-add, with a bounded spectral gain to preserve speaker timbre.
        window = np.sqrt(np.hanning(size + 1)[:-1]).astype(np.float32)
        background = np.median(np.abs(np.fft.rfft(framed[quiet] * window, axis=1)) ** 2, axis=0)
        pad = np.pad(pcm, (hop, size))
        frames = np.lib.stride_tricks.sliding_window_view(pad, size)[::hop]
        spectrum = np.fft.rfft(frames * window, axis=1)
        power = np.abs(spectrum) ** 2
        gain = np.sqrt(np.maximum(.25, 1. - background / np.maximum(power, 1.)))
        cleaned = np.fft.irfft(spectrum * gain, n=size, axis=1) * window
        restored = np.zeros(len(pad), dtype=np.float32)
        for i, block in enumerate(cleaned):
            restored[i * hop:i * hop + size] += block
        pcm = restored[hop:hop + len(pcm)]
    magnitude = np.abs(pcm)
    peak = float(magnitude.max())
    q98 = float(np.percentile(magnitude, 98))
    gain = min(6., 3932. / max(q98, 1.), 30000. / max(peak, 1.)) if 16 <= q98 < 1966 else 1.
    return wav[:44] + np.rint(pcm * max(1., gain)).clip(-32768, 32767).astype('<i2').tobytes()


def question_cue_supported(conn):
    return (getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_question_cue_v1') is True


def question_acknowledgement_enabled(conn):
    return str(getattr(conn, 'device_id', '')).lower() != TARGET_DEVICE and question_cue_supported(conn)


def cue_overlap(conn, timing):
    cue = getattr(conn, 's31_last_question_cue', None)
    if not cue or not isinstance(timing, dict):
        return False
    first = timing.get('vad_first_window_end')
    if type(first) is not int:
        return False
    # The board reports the first audible write against the same 16 kHz clock.
    # Until then, allow for remote delivery but avoid a second cue from its own echo.
    delta = (first - cue['sample']) & 0xffffffff
    start = cue.get('elapsed_ms', 0) * 16
    return max(0, start - 1280) <= delta <= start + (24576 if 'elapsed_ms' in cue else 38400)


def question_cue_echo(conn, timing, result):
    if not cue_overlap(conn, timing):
        return False
    text = result.get('content', '') if isinstance(result, dict) else result
    return isinstance(text, str) and re.sub(r'[^\u3400-\u9fff]', '', text) in {
        '听到了', '嗯我听到了', '我听见了', '好听到了', '嗯听见了'}


async def acknowledge_question(conn, timing, utterance):
    if (not question_acknowledgement_enabled(conn) or not isinstance(timing, dict)
            or timing.get('origin_kind') != 'SERVER_VAD_FRAME' or cue_overlap(conn, timing)
            or getattr(conn, 'client_is_speaking', False) or not requires_owner_voice(conn)):
        return
    end, first = timing.get('vad_end_sample'), timing.get('vad_first_window_end')
    if type(end) is not int or type(first) is not int or not 3072 <= ((end - first) & 0xffffffff) <= 240000:
        return
    origin = timing.get('origin')
    if type(origin) not in (float, int) or not 0 <= time.monotonic() - origin <= 2.2:
        return
    previous = getattr(conn, 's31_last_question_cue', None)
    if previous and previous['sample'] == end:
        return
    segment = getattr(getattr(utterance, 'asr_timing', None), 'ident', None)
    pending = {'sample': end, 'segment': segment, 'generation': getattr(conn, 'audio_input_generation', 0)}
    conn.s31_last_question_cue = pending
    try:
        await conn.websocket.send(json.dumps({'type':'s31_question_cue', 'session_id':conn.session_id,
                                              'speech_end':end}))
    except Exception:
        if conn.s31_last_question_cue is pending:
            conn.s31_last_question_cue = None
        return
    conn.logger.bind(tag=__name__).info('S31_QUESTION_CUE_SENT segment={} sample={}', segment, end)


async def acknowledge_local_question(conn, timing, utterance, playback, readback, current):
    """Only a lexical read of this complete, owner-verified utterance can prompt the local cue."""
    from core.utils.early_input_review import owner_question
    from core.utils.speech_intents import complete_arithmetic
    try:
        result = await asyncio.shield(readback[1])
        if not current() or not isinstance(result, dict) or result.get('status') != 'SPEECH':
            return
        text = result.get('text', '')
        if isinstance(text, str) and (complete_arithmetic(text) or owner_question(
                {'content': text, 'event':'Speech', 'language':'zh'}, playback, 'zh')):
            await acknowledge_question(conn, timing, utterance)
    except (RuntimeError, ValueError, TypeError, OSError, asyncio.TimeoutError):
        return


def prepare_owner_reply(conn):
    tts = getattr(conn, 'tts', None)
    warm = getattr(tts, 'prewarm_owner_reply', None)
    if getattr(conn, 's31_quality_session', False) and requires_owner_voice(conn):
        from core.utils.child_safety import prepare_review_settings
        prepare_review_settings(conn)
        model = getattr(getattr(conn, 'llm', None), 'prewarm_http', None)
        if callable(model):
            model(voice_reply=True)
        warm = warm or getattr(tts, 'preconnect_on_wake', None)
    if callable(warm):
        try:
            warm()
        except (RuntimeError, ValueError, TypeError) as exc:
            conn.logger.bind(tag=__name__).debug('S31 owner reply voice warmup: {}', type(exc).__name__)


def record_question_cue(conn, message):
    cue = getattr(conn, 's31_last_question_cue', None)
    elapsed, clip = message.get('elapsed_ms'), message.get('clip')
    if (not question_cue_supported(conn) or not cue or cue['sample'] != message.get('speech_end')
            or 'elapsed_ms' in cue or type(elapsed) is not int or not 0 <= elapsed <= 10000
            or type(clip) is not int or not 0 <= clip < 5):
        return
    cue['elapsed_ms'] = elapsed
    from core.utils.device_diagnostics import diagnostic
    diagnostic(conn, 'owner_stage', cue['segment'], 'CUE', 'WRITTEN', {'cueMs': elapsed})
    conn.logger.bind(tag=__name__).info('S31_QUESTION_CUE_WRITTEN segment={} sample={} clip={} elapsedMs={}',
                                       cue['segment'], cue['sample'], clip, elapsed)


def decide_owner_match(response, profiles, threshold=DEFAULT_THRESHOLD):
    if not isinstance(response, dict):
        return OwnerComparison("PROVIDER_ERROR")
    kind = response.get("kind")
    if kind == "no_speech":
        return OwnerComparison("NO_SPEECH")
    score = response.get("score")
    if (kind not in ("owner", "other") or type(score) not in (float, int)
            or not math.isfinite(score) or not -1 <= score <= 1):
        return OwnerComparison("PROVIDER_ERROR")
    if score >= threshold:
        if kind == "owner" and response.get("speaker_id") in profiles:
            return OwnerComparison("MATCH", float(score))
        return OwnerComparison("PROVIDER_ERROR")
    return OwnerComparison("NO_MATCH", float(score))


def supplemental_store():
    root = os.environ.get('XIAOZHI_S31_VOICE_ROOT')
    return Path(root) / 'data' / 's31-owner-supplement' if root else None


def read_owner_metadata(path):
    try:
        with path.open('rb') as source:
            payload = source.read(2049)
        if len(payload) <= 2048:
            value = json.loads(payload)
            if isinstance(value, dict):
                return value
    except (OSError, UnicodeError, ValueError):
        pass
    return {}


def owner_signal_levels(pcm):
    """Content-free levels for a rejected speaker comparison, measured before gain or padding."""
    samples = np.frombuffer(pcm, dtype='<i2')
    if not samples.size:
        return 0, 0, 0
    magnitude = np.abs(samples.astype(np.int32))
    return (round(float(np.sqrt(np.mean(magnitude * magnitude)))), int(magnitude.max()),
            int(np.count_nonzero(magnitude >= 32767)))


def owner_sample_start(total, capture_end, speech_start, prompt_end=None):
    """Compute the same leading margin during capture and at its endpoint."""
    onset = (capture_end - speech_start) & 0xffffffff
    if onset > total:
        return None
    first = max(0, total - onset - 5120)
    # Keep a first voiced window that overlaps the greeting receipt.
    if type(prompt_end) is int:
        after_prompt = (capture_end - prompt_end) & 0xffffffff
        if onset + 512 <= after_prompt <= total:
            first = max(first, total - after_prompt)
    return first


def owner_sample(pcm, timing, capture_end, prompt_end=None, *, tail_samples=2560):
    """Keep speech and a short margin from an ordinary, sample-clocked turn."""
    if (not isinstance(timing, dict) or not (timing.get('capture_without_playback') is True
                                            or timing.get('capture_during_owner_pause') is True)
            or timing.get('origin_kind') != 'SERVER_VAD_FRAME' or type(capture_end) is not int):
        return pcm
    speech_end = timing.get('vad_end_sample')
    if type(speech_end) is not int:
        return pcm
    total = len(pcm) // 2
    quiet = (capture_end - speech_end) & 0xffffffff
    if quiet > total:
        return pcm
    last = min(total, total - quiet + tail_samples)
    first = 0
    speech_start = timing.get('vad_first_window_end')
    if type(speech_start) is int:
        onset = (capture_end - speech_start) & 0xffffffff
        if quiet <= onset:
            start = owner_sample_start(total, capture_end, speech_start, prompt_end)
        else:
            start = None
        if start is not None:
            first = start
            # Preserve real tail context on a short word instead of synthesizing missing microphone samples.
            last = min(total, max(last, first + 16000))
            return pcm[first * 2:last * 2]
    if last - first < 19200:
        return pcm
    return pcm[first * 2:last * 2]


def local_recognition_pcm(pcm, timing, capture_end):
    """Trim only quiet leading context for text decoding. Keep the entire ending."""
    if (not isinstance(timing, dict) or not timing.get('capture_without_playback')
            or timing.get('origin_kind') != 'SERVER_VAD_FRAME'
            or timing.get('vad_reset_reason') != 'SILERO_VOICE' or type(capture_end) is not int):
        return pcm
    first, last = timing.get('vad_first_window_end'), timing.get('vad_end_sample')
    if type(first) is not int or type(last) is not int or len(pcm) % 2:
        return pcm
    samples = np.frombuffer(pcm, dtype='<i2')
    onset = len(samples) - ((capture_end - first) & 0xffffffff) - 512
    stop = len(samples) - ((capture_end - last) & 0xffffffff)
    if not 0 <= onset < stop <= len(samples) or stop - onset < 8000:
        return pcm
    frame = 320
    guard = 6400  # Keep 400 ms before the first positive 32 ms VAD window.
    cut = max(0, (onset - guard) // frame) * frame
    if cut < 3200:
        return pcm
    speech = samples[onset:stop].astype(np.float32)
    level = float(np.sqrt(np.mean(speech * speech)))
    if level < 380:  # Keep every sample of a quiet or distant question.
        return pcm
    prefix = samples[:cut].astype(np.float32).reshape(-1, frame)
    rms = np.sqrt(np.mean(prefix * prefix, axis=1))
    floor = float(np.percentile(rms, 20))
    # Preserve a weak early word or transient even if the VAD missed it.
    voiced = (rms > min(210., level * .10, max(30., floor * 2.2))) | (np.max(np.abs(prefix),axis=1) > 950)
    if np.any(voiced):
        cut = min(cut, max(0, int(np.flatnonzero(voiced)[0]) * frame - guard))
    return pcm[cut * 2:] if cut >= 3200 else pcm


def prepare_owner_comparison(conn, voiced, make_wav):
    """Overlap local speaker verification with the trailing silence of the same utterance."""
    from core.utils import asr_timing, owner_interruption
    from core.utils.fast_stop import capture_epoch
    previous = getattr(conn, 's31_owner_preparation', None)
    position = getattr(conn, 'asr_vad_position', None)
    owner = getattr(conn, 's31_owner_voiceprint', None)
    mode = bool(owner_interruption.wake_followup(conn))
    key = (capture_epoch(conn), position, owner, mode)
    if previous is not None:
        if not voiced and previous[0] == key:
            return
        previous[2].cancel()
        conn.s31_owner_preparation = None
    if (voiced or owner is None or (owner_interruption.fixed_prompt_playing(conn) and not question_cue_supported(conn))
            or not position or position[0] != key[0]
            or getattr(conn, 'vad_silence_samples', 0) < 2560
            or getattr(conn, 'owner_interruption', None) is not None
            or getattr(getattr(conn, 'asr_playback_snapshot', None), 'client_is_speaking', True)):
        return
    end = asr_timing.sample_end(conn)
    if end is None:
        return
    timing = {'capture_without_playback': True, 'origin_kind': 'SERVER_VAD_FRAME'}
    asr_timing.capture_details(conn, timing, end)
    pcm = b''.join(conn.asr_audio)
    cutoff = getattr(conn, 's31_owner_prompt_end', None) if mode else None
    sample = owner_sample(pcm, timing, end, cutoff)
    if sample is pcm or not 5760 <= len(sample) <= MAX_SAMPLE_BYTES:
        return
    wav = make_wav(sample)
    task = asyncio.create_task(owner.compare(wav, during_pause=mode, conversation_turn=True))
    conn.s31_owner_preparation = (key, wav, task)


async def finish_owner_comparison(owner, wav, mode, utterance):
    prepared = getattr(utterance, 'owner_preparation', None)
    if prepared is not None:
        key, sample, task = prepared
        epoch = (getattr(utterance, 'timing', None) or {}).get('capture_epoch')
        if (key[0] == epoch and key[2] is owner and key[3] == mode
                and sample == wav and not task.cancelled()):
            return await task
        task.cancel()
    return await owner.compare(wav, during_pause=mode, conversation_turn=True)


class S31OwnerVoiceprint:
    def __init__(self, config, *, device=None, revision=None, manager=None):
        url = urlsplit(config.get('url', ''))
        key, = parse_qs(url.query).get('key', [''])
        # The Manager may retain the computer's previous WLAN address.
        # Always use the registered local provider, including after an IP change.
        if (url.scheme != 'http' or not url.hostname or url.port != LOCAL_OWNER_PORT
                or url.username or url.password or not key):
            raise ValueError('The enrolled speaker service must run on this computer')
        ids = set()
        for record in config.get('speakers') or []:
            if not isinstance(record, str):
                continue
            fields = record.split(',', 2)
            if len(fields) < 2 or not PROFILE_ID.fullmatch(fields[0]):
                continue
            if (fields[0] == config.get('ownerProfileId') if device == TARGET_DEVICE
                    else fields[1].strip() == '主人'):
                ids.add(fields[0])
        # The general speaker roster omits paused profiles. The separately
        # bound owner ID allows this signed connection to observe a later enable.
        if device == TARGET_DEVICE and isinstance(config.get('ownerProfileId'), str) and PROFILE_ID.fullmatch(config['ownerProfileId']):
            ids = {config['ownerProfileId']}
        if len(ids) != 1:
            raise ValueError('Expected a single enrolled owner')
        self.speaker_id, = ids
        self.origin = f'http://127.0.0.1:{url.port}/voiceprint'
        self.key = key
        self.device = device
        self.revision = revision
        self.manager = manager or {}
        self.companion_reply_until = 0.0
        self.supplement = None
        self.supplement_verified = False
        directory = supplemental_store()
        self.profile_dir = directory / self.speaker_id if directory is not None else None
        if self.profile_dir is not None:
            record = read_owner_metadata(self.profile_dir / 'sample.json')
            if self.accepts_metadata(record):
                self.supplement = record['supplement']
                self.supplement_verified = record.get('identityVersion') == 2

    def accepts_metadata(self, record):
        supplement = record.get('supplement', '')
        return (self.device == TARGET_DEVICE
                and isinstance(self.revision, str) and REVISION.fullmatch(self.revision) is not None
                and record.get('device') == self.device and record.get('revision') == self.revision
                and record.get('original') == self.speaker_id
                and isinstance(supplement, str) and PROFILE_ID.fullmatch(supplement) is not None
                and supplement != self.speaker_id)

    @property
    def headers(self):
        return {'Authorization': 'Bearer ' + self.key}

    async def availability(self):
        from core.utils.child_review_http import lease_review_client
        import httpx
        url, secret = self.manager.get('url'), self.manager.get('secret')
        if not url or not secret:
            return None
        try:
            async with lease_review_client(time.monotonic() + 0.75) as client:
                reply = await client.post(url.rstrip('/') + '/config/s31-owner-comparison/availability',
                    json={'mac': self.device, 'revision': self.revision, 'speakerId': self.speaker_id},
                    headers={'Authorization': 'Bearer ' + secret}, timeout=0.75, follow_redirects=False)
                reply.raise_for_status()
                payload = reply.json()
                state = payload.get('data') if isinstance(payload, dict) and payload.get('code') == 0 else None
                if isinstance(state, dict) and state.get('speakerId') == self.speaker_id and type(state.get('enabled')) is bool:
                    # Manager serializes Java long values as decimal strings to preserve precision in browsers.
                    version = state.get('version')
                    if isinstance(version, str) and re.fullmatch('[0-9]{1,19}', version):
                        version = int(version)
                    if type(version) is int and 0 <= version <= 2**63-1:
                        return {**state, 'version':version}
        except (httpx.HTTPError, OSError, asyncio.TimeoutError, ValueError, RuntimeError):
            pass
        return None

    async def permits(self, version, *, enabled=True):
        if self.device != TARGET_DEVICE:
            return True
        if version is None:
            return False
        state = await self.availability()
        return bool(state and state['enabled'] is enabled and state['version'] == version)

    async def register_supplement(self, record, wav):
        self.last_enrollment_outcome = 'PROVIDER_UNAVAILABLE'
        if (self.supplement_verified or not self.accepts_metadata(record)
                or record.get('replaces') != self.supplement):
            return False
        form = aiohttp.FormData()
        headers = {**self.headers, 'X-S31-Device':self.device, 'X-S31-Primary':self.speaker_id,
                   'X-S31-Revision':self.revision}
        form.add_field('speaker_id', record['supplement'])
        form.add_field('file', wav, filename='enrollment.wav', content_type='audio/wav')
        try:
            timeout = aiohttp.ClientTimeout(total=4, connect=.5)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
                async with session.post(f'http://127.0.0.1:{S31_COMPARISON_PORT}/voiceprint/register', data=form,
                                        allow_redirects=False, headers=headers) as response:
                    if response.status != 200:
                        return False
                    data = await response.json()
                    if isinstance(data,dict) and data.get('reason') in ('SPEAKER','SPEAKER_CHANGE','PLAYBACK_OR_UNCERTAIN','NO_SPEECH'):
                        self.last_enrollment_outcome = data['reason']
                    return isinstance(data, dict) and data.get('success') is True
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
            return False

    def short_companion_reply(self, wav):
        return (self.device == TARGET_DEVICE and time.monotonic() < self.companion_reply_until
                and 5804 <= len(wav) <= 2 * PCM_BYTES_PER_SECOND + 44)

    async def confirm_question_speaker(self, question_wav, spoken_pcm, *, after_wake):
        # Both payloads are in-memory mono 16 kHz PCM from this signed device.
        if self.device != TARGET_DEVICE or not 5804 <= len(question_wav) <= MAX_SAMPLE_BYTES+44:
            return False
        if not 32000 <= len(spoken_pcm) <= 8*32000:
            return False
        profiles = [self.speaker_id]
        params = {'mode':'pause'} if after_wake or self.short_companion_reply(question_wav) else {}
        if self.supplement_verified:
            profiles.append(self.supplement)
            params['supplement'] = 'verified'
        headers = {**self.headers, 'X-S31-Device':self.device, 'X-S31-Revision':self.revision,
                   'X-S31-Profiles':','.join(profiles), 'X-S31-Question-Bytes':str(len(question_wav)-44),
                   'Content-Type':'application/octet-stream'}
        try:
            timeout = aiohttp.ClientTimeout(total=5,connect=.3)
            async with aiohttp.ClientSession(timeout=timeout,trust_env=False) as session:
                async with session.post(f'http://127.0.0.1:{S31_COMPARISON_PORT}/voiceprint/confirm-question',
                                        headers=headers,params=params,data=question_wav[44:]+spoken_pcm,
                                        allow_redirects=False) as reply:
                    return reply.status==200 and (await reply.json()).get('sameSpeaker') is True
        except (aiohttp.ClientError,asyncio.TimeoutError,ValueError,AttributeError):
            return False

    async def assess(self, wav):
        return (await self.compare(wav)).outcome

    async def compare(self, wav, *, during_pause=False, primary_only=False, conversation_turn=False):
        version = None
        if self.device == TARGET_DEVICE:
            state = await self.availability()
            if state is None:
                return OwnerComparison('OWNER_UNAVAILABLE')
            version = state['version']
            if not state['enabled']:
                return OwnerComparison('VOICEPRINT_SKIPPED', profile_version=version)
        result = await self._compare(wav, during_pause=during_pause, primary_only=primary_only,
                                     conversation_turn=conversation_turn)
        if result.outcome == 'MATCH' or result.identity_matched:
            # For complete questions ASR checks the version when it consumes the result,
            # including early comparisons produced during trailing silence.
            if not conversation_turn and not await self.permits(version):
                return OwnerComparison('OWNER_UNAVAILABLE')
            return replace(result, profile_version=version)
        return result

    async def _compare(self, wav, *, during_pause, primary_only, conversation_turn):
        form = aiohttp.FormData()
        short_reply = conversation_turn and self.short_companion_reply(wav)
        profiles = (self.speaker_id,) if primary_only or not self.supplement_verified else (self.speaker_id, self.supplement)
        headers = self.headers
        if self.device == TARGET_DEVICE:
            headers['X-S31-Device'] = self.device
            headers['X-S31-Revision'] = self.revision
        if 5804 <= len(wav) < PCM_BYTES_PER_SECOND + 44:
            real_bytes = len(wav) - 44
            if (wav[:4] != b'RIFF' or wav[36:40] != b'data' or real_bytes % 2
                    or int.from_bytes(wav[40:44], 'little') != real_bytes):
                return OwnerComparison('INVALID_SAMPLE')
            if self.device == TARGET_DEVICE:
                headers['X-S31-Real-Samples'] = str(real_bytes // 2)
            # Only the transport is padded. Keep the caller's sample and the one-shot code pair exact.
            wav = (wav[:4] + (36 + PCM_BYTES_PER_SECOND).to_bytes(4, 'little') + wav[8:40]
                   + PCM_BYTES_PER_SECOND.to_bytes(4, 'little') + wav[44:].ljust(PCM_BYTES_PER_SECOND, b'\0'))
        params = {'mode': 'pause'} if during_pause or short_reply else {}
        if self.supplement_verified and not primary_only:
            params['supplement'] = 'verified'
        form.add_field('speaker_ids', ','.join(profiles))
        form.add_field('file', wav, filename='audio.wav', content_type='audio/wav')
        try:
            # A completed turn can wait for the local speaker model to return a verdict.
            # Live interruption and speculative streaming checks have a shorter deadline.
            turn = conversation_turn and self.device == TARGET_DEVICE
            timeout = aiohttp.ClientTimeout(total=4.0 if turn else 1.2, connect=0.25)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=False) as session:
                async with session.post(f'http://127.0.0.1:{S31_COMPARISON_PORT}/voiceprint/identify', data=form,
                                        params=params,
                                        allow_redirects=False, headers=headers) as response:
                    if response.status in (401, 403):
                        return OwnerComparison('ACCESS_DENIED')
                    if response.status == 422:
                        return OwnerComparison('INVALID_SAMPLE')
                    if response.status != 200:
                        return OwnerComparison('PROVIDER_ERROR')
                    result = await response.json()
        except asyncio.TimeoutError:
            return OwnerComparison("PROVIDER_TIMEOUT")
        except (aiohttp.ClientError, ValueError):
            return OwnerComparison("PROVIDER_ERROR")
        if self.device != TARGET_DEVICE:
            return decide_owner_match(result, profiles, threshold_for(self.device))
        if not isinstance(result, dict) or result.get('evidenceVersion') != 1:
            return OwnerComparison('PROVIDER_ERROR')
        if result.get('reason') == 'NO_PRIMARY':
            return OwnerComparison('OWNER_UNAVAILABLE')
        if result.get('encoder') != '3d-speaker-campp-512':
            return OwnerComparison('PROVIDER_ERROR')
        reason = result.get('reason')
        metrics = result.get('measurements') or {}
        measurements = {k:v for k,v in metrics.items() if k in (
            'voicedMs','windowStartMs','windowScoreMilli','windowMarginMilli','windowMarginCutMilli')
            and type(v) is int and -2000 <= v <= 30000} if isinstance(metrics, dict) else {}
        if reason == 'NO_SPEECH':
            return OwnerComparison('NO_SPEECH', measurements=measurements)
        fields = ('primaryScore', 'supplementScore', 'cohortMargin', 'liveScore')
        evidence = tuple(result.get(k) for k in fields)
        if (not all(type(v) in (float, int) and math.isfinite(v) for k,v in zip(fields,evidence)
                    if k != 'supplementScore' or v is not None)):
            return OwnerComparison('PROVIDER_ERROR')
        if reason in ('SPEAKER', 'SPEAKER_CHANGE', 'PLAYBACK_OR_UNCERTAIN'):
            identity = result.get('identityDecision')
            if reason == 'PLAYBACK_OR_UNCERTAIN' and identity in ('SPEAKER', 'SPEAKER_CHANGE'):
                reason = identity
            score = result.get('score')
            if score is not None and (type(score) not in (float, int) or not math.isfinite(score)):
                return OwnerComparison('PROVIDER_ERROR')
            return OwnerComparison(reason, score, evidence, identity == 'MATCH', measurements)
        if reason != 'MATCH':
            return OwnerComparison('PROVIDER_ERROR')
        accepted = decide_owner_match(result, profiles, threshold_for(self.device))
        return OwnerComparison(accepted.outcome, accepted.score, evidence, measurements=measurements)
