"""Local streaming recognition of the registered name over S31 echo-cancelled playback input."""
import asyncio
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from hashlib import sha256
import json
import os
from pathlib import Path
import threading
import time
import numpy as np

NAME = '小影'
MASK = 0xffffffff
MODEL_DIR = 'sherpa-onnx-kws-zipformer-wenetspeech-3.3M-2024-01-01'
MODEL_FILES = {
    "decoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx": "ed83454004d5bd16d831eaf00adcd181ed7734886aab6ef440f3ffa5aa3cfe3b",
    "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx": "dd784973fc9d2fabb3b800d6dcd20fc3b0ca84f8e2415afe54b032878e447f4d",
    "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx": "f79760052b87239e325f0567c752ad3130b30d92effb847d4307743c20c59a24",
    "tokens.txt": "72316508d9119696145abc6f1f8cdc46287535c34e5ce7e595f845cb1499cf2e",
    "xiaoying-two-tones.txt": "6c82addc19266b7314d110656f6f1bccd802f668c25eb9a170dc53e9427d0765"
}
# One S31 wake worker, outside the pool shared with synthesis and reviews.
worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="s31-wake")
lock = threading.Lock()
MAX_BACKLOG_FRAMES = 80
MIN_DECODE_FRAMES = 2
DECODE_BATCH_FRAMES = 12
CATCH_UP_BATCH_FRAMES = 24
MAX_CAPTURE_AGE = .72
MAX_CONTEXT_AGE = 1.55
MAX_DECODE_WAIT = .45
# Keep competing phonetic paths under playback interference at the same
# keyword threshold. A short batch lets a completed path report sooner.
PLAYBACK_ACTIVE_PATHS = 8


@lru_cache(maxsize=1)
def spotter():
    import sherpa_onnx
    root = Path(os.environ['XIAOZHI_S31_VOICE_ROOT'])/'models'/MODEL_DIR
    for filename, expected in MODEL_FILES.items():
        if sha256((root/filename).read_bytes()).hexdigest() != expected:
            raise ValueError('A speech model file differs from the installed release')
    suffix = '-epoch-12-avg-2-chunk-16-left-64.int8.onnx'
    return sherpa_onnx.KeywordSpotter(
        tokens=str(root/'tokens.txt'), encoder=str(root/('encoder'+suffix)),
        decoder=str(root/('decoder'+suffix)), joiner=str(root/('joiner'+suffix)),
        keywords_file=str(root/'xiaoying-two-tones.txt'), num_threads=1,
        max_active_paths=PLAYBACK_ACTIVE_PATHS, keywords_score=1.0,
        keywords_threshold=.25, num_trailing_blanks=1)


@lru_cache(maxsize=1)
def warm_decoder():
    engine = spotter()
    stream = engine.create_stream()
    stream.accept_waveform(16000, np.zeros(9600, dtype=np.float32))
    while engine.is_ready(stream):
        engine.decode_stream(stream)


async def warm(conn):
    try:
        await asyncio.get_running_loop().run_in_executor(worker, warm_decoder)
    except Exception as error:
        conn.logger.bind(tag=__name__).warning('S31_STREAM_WAKE_INIT_FAILED kind={}', type(error).__name__)


class PlaybackKeyword:
    def __init__(self, conn, key):
        self.conn = conn
        self.key = key
        self.frames = deque()
        self.capture_clock = None
        self.discard_ranges = deque(maxlen=8)
        self.task = None
        self.stream = None
        self.last_sample = None
        self.last_notice = None
        self.retry_at = 0.
        self.total_frames = self.gaps = self.overruns = self.expired = 0
        self.stale_frames = self.max_backlog = self.catch_up_batches = 0
        self.max_decode_ms = 0
        self.hits = self.sent = self.peak = 0
        conn.logger.bind(tag=__name__).info(
            'S31_STREAM_WAKE_WINDOW scope={} sentence={} epoch={}',
            'greeting' if key[3] else 'answer', key[0], key[1])

    def decode(self, data, last):
        # Only one worker owns a stream. Multiple reconnecting clients may share the model.
        with lock:
            engine = spotter()
            first = (last - len(data)//2) & MASK
            broken = self.last_sample is not None and first != self.last_sample
            if broken:
                self.gaps += 1
            if self.stream is None or broken:
                self.stream = engine.create_stream()
            self.last_sample = last
            samples = np.frombuffer(data, dtype='<i2').astype(np.float32)
            samples *= 1. / 32768.
            self.stream.accept_waveform(16000,samples)
            while engine.is_ready(self.stream):
                engine.decode_stream(self.stream)
                if engine.get_result(self.stream) == NAME:
                    engine.reset_stream(self.stream)
                    return True
        return False

    def discard(self, frame, reason, now):
        sample, pcm, acquired = frame
        first = (sample - len(pcm) // 2) & MASK
        tick = round(now * 1000)
        captured = round(acquired * 1000)
        previous = self.discard_ranges[-1] if self.discard_ranges else None
        if previous is not None and previous[0] == reason and previous[2] == first:
            previous[2] = sample
            previous[3] += 1
            previous[5] = captured
            previous[7] = tick
        else:
            self.discard_ranges.append([reason, first, sample, 1, captured, captured, tick, tick])
        if reason == 'CAPACITY':
            self.overruns += 1
        else:
            self.stale_frames += 1

    def offer(self, pcm, sample):
        self.total_frames += 1
        if self.total_frames % 8 == 1:
            values = np.frombuffer(pcm,dtype='<i2')
            if len(values):
                self.peak = max(self.peak,int(values.max()),-int(values.min()))
        now = time.monotonic()
        if now < self.retry_at:
            return
        previous = self.capture_clock
        acquired = now
        if previous is not None:
            distance = (sample - previous[0]) & MASK
            if 0 < distance <= 32000:
                acquired = min(now, previous[1] + distance / 16000 * 1.0005)
        self.capture_clock = sample, acquired
        if len(self.frames) == MAX_BACKLOG_FRAMES:
            self.discard(self.frames.popleft(), 'CAPACITY', now)
        self.frames.append((sample, pcm, acquired))
        self.max_backlog = max(self.max_backlog, len(self.frames))
        if (self.task is None or self.task.done()) and len(self.frames) >= MIN_DECODE_FRAMES:
            self.task = asyncio.create_task(self.run())

    async def run(self):
        conn = self.conn
        try:
            while (len(self.frames) >= MIN_DECODE_FRAMES and current_key(conn) == self.key
                   and conn.s31_stream_listener is self):
                started = time.monotonic()
                while self.frames and started - self.frames[0][2] > MAX_CONTEXT_AGE:
                    self.discard(self.frames.popleft(), 'STALE', started)
                if len(self.frames) < MIN_DECODE_FRAMES:
                    return
                # Spend less time handing small jobs to the worker when a
                # backlog has formed. Every batch remains sample-contiguous.
                limit = (CATCH_UP_BATCH_FRAMES if len(self.frames) > DECODE_BATCH_FRAMES
                         else DECODE_BATCH_FRAMES)
                batch = [self.frames.popleft()]
                fresh = started - batch[0][2] <= MAX_CAPTURE_AGE
                while self.frames and len(batch) < limit:
                    index, pcm, captured = self.frames[0]
                    if (((index - batch[-1][0]) & MASK) != len(pcm) // 2
                            or (started - captured <= MAX_CAPTURE_AGE) != fresh):
                        break
                    batch.append(self.frames.popleft())
                last = batch[-1][0]
                oldest = batch[0][2]
                if len(batch) > DECODE_BATCH_FRAMES:
                    self.catch_up_batches += 1
                loop = asyncio.get_running_loop()
                matched = await loop.run_in_executor(worker, self.decode,
                                                     b"".join(pcm for _, pcm, _ in batch), last)
                now = time.monotonic()
                self.max_decode_ms = max(self.max_decode_ms, round((now - started) * 1000))
                if not matched:
                    continue
                if current_key(conn) != self.key or conn.s31_stream_listener is not self:
                    return
                # Late audio can prime the phonetic context of a fresh batch.
                # A hit in the late batch cannot stop current playback.
                if not fresh or now - started > MAX_DECODE_WAIT or now - oldest > MAX_CAPTURE_AGE:
                    self.expired += 1
                    continue
                self.hits += 1
                if self.last_notice is not None and ((last-self.last_notice) & MASK) < 9600:
                    continue
                if not self.key[3] and rendering_name(conn):
                    continue
                # Keep the beginning of a question that immediately follows the last wake syllable.
                sample = (last - 10240) & MASK
                if not await send_wake(conn, self.key, sample, last):
                    continue
                self.last_notice = last
                self.sent += 1
                conn.logger.bind(tag=__name__).info(
                    'S31_STREAM_WAKE_SENT sentence={} sample={} decodedThrough={} processingMs={} captureAgeMs={} batchFrames={}',
                    self.key[0],
                    sample, last, round((now - started) * 1000),
                    round((now - oldest) * 1000), len(batch))
                continue
        except Exception as error:
            self.retry_at = time.monotonic() + 1.
            self.stream = None
            conn.logger.bind(tag=__name__).warning('S31_STREAM_WAKE_FAILED kind={}',type(error).__name__)


def rendering_name(conn):
    history = getattr(conn,'playback_echo_history',())
    if not history:
        return NAME in (getattr(conn,'playback_echo_current_text','') or '')
    stamp,text = history[-1]
    age = time.monotonic() - stamp
    if NAME in text and 0 <= age <= min(12.,.5+len(text)*.35):
        return True
    return any(NAME in value and 0 <= time.monotonic()-sent <= .35 for sent,value in history[-2:-1])


def extended_route(conn):
    return conn.welcome_msg.get('features', {}).get('s31_wake_route_v1') is True


async def send_wake(conn, key, cutoff, match):
    sentence, generation, (name, revision), parent = key
    if key != current_key(conn):
        return False
    if not sentence and not parent:
        from core.utils.s31_owner_turn import opening_contains
        if opening_contains(conn, generation, match):
            conn.logger.bind(tag=__name__).info('S31_WAKE_MERGED sample={} generation={}', match, generation)
            return False
    if extended_route(conn):
        previous = getattr(conn, 's31_peer_wake_sample', None)
        if previous is not None and previous[0] == generation:
            distance = (match - previous[1]) & MASK
            if distance >= 0x80000000 or distance < 6400:
                return False
        conn.s31_peer_wake_sample = (generation, match)
        conn.s31_peer_wake_boundary = (generation, cutoff, match, time.monotonic() + 2.0)
    elif not sentence and not parent:
        return False
    message = dict(type='s31_stream_wake', session_id=conn.session_id, sentence_id=sentence,
                   name=name, wake_revision=revision, capture_sample=cutoff, parent_ticket=parent)
    if extended_route(conn):
        message['matched_sample'] = match
    await conn.websocket.send(json.dumps(message))
    return True


async def offer_final_wake(conn, sample, *, first_voice=None):
    if type(sample) is not int or not extended_route(conn) or rendering_name(conn):
        return
    key = current_key(conn)
    if key and not key[0] and not key[3]:
        from core.utils.s31_owner_turn import opening_contains
        if opening_contains(conn, key[1], first_voice):
            conn.logger.bind(tag=__name__).info('S31_WAKE_MERGED sample={} generation={}', first_voice, key[1])
            return
        await send_wake(conn, key, sample, sample)


def matched_end(conn, cutoff):
    notice = getattr(conn, 's31_peer_wake_boundary', None)
    if (notice and notice[:2] == (getattr(conn, 'audio_input_generation', 0), cutoff)
            and time.monotonic() <= notice[3]):
        conn.s31_peer_wake_boundary = None
        return notice[2]
    return cutoff


def wake_tail_only(timing, boundary, generation):
    if boundary is None or boundary[0] != generation:
        return False
    first, last = timing.get('vad_first_window_end'), timing.get('vad_end_sample')
    if type(first) is not int or type(last) is not int:
        return False
    word_end = boundary[1]
    earliest = (word_end - 10240) & MASK
    # Keep the whole utterance when voice continues beyond the wake itself.
    # The margin covers one late VAD window and decoder alignment.
    offset = (first - earliest) & MASK
    return offset <= ((last - earliest) & MASK) <= 10240 + 1280


def current_key(conn):
    profile = getattr(conn,'s31_stream_wake_profile',None)
    if (not profile or profile[0] != NAME or
            getattr(conn,'dialogue_input_phase','listening') != 'listening'):
        return None
    generation = getattr(conn,'audio_input_generation',0)
    sentence = getattr(conn,'sentence_id',None)
    playing = getattr(conn,'client_is_speaking',False) and not getattr(conn,'client_abort',False)
    if playing and sentence:
        return sentence,generation,profile,0
    prompt = getattr(conn,'s31_interrupt_prompt',None)
    if prompt and prompt[1] == generation and time.monotonic() < prompt[2]:
        return '',generation,profile,prompt[0]
    if extended_route(conn):
        from core.utils.owner_interruption import wake_followup
        from core.utils.s31_owner_turn import window_open
        fixed = getattr(conn, 's31_listening_wake', None)
        if (not (fixed and fixed[2]) and getattr(conn, 'audio_capture_ready', False)
                and wake_followup(conn) is None and window_open(conn)):
            return '', generation, profile, 0
        return None
    prior = getattr(conn,'s31_stream_listener',None)
    if (sentence and not getattr(conn,'client_abort',False) and prior is not None and
            prior.key == (sentence,generation,profile,0) and
            0 <= time.monotonic()-(getattr(conn,'playback_stopped_at',0) or 0) <= 2.5):
        return prior.key
    return None


def observe(conn, pcm, sample):
    key = current_key(conn)
    old = getattr(conn,'s31_stream_listener',None)
    if old is not None and old.key != key:
        conn.logger.bind(tag=__name__).info(
            "S31_STREAM_WAKE_CLOSED scope={} frames={} peak={} hits={} sent={} gaps={} overruns={} expired={} "
            "sentence={} staleFrames={} maxBacklog={} catchUpBatches={} maxDecodeMs={}",
            "greeting" if old.key[3] else "answer" if old.key[0] else "listening",
            old.total_frames, old.peak,
            old.hits, old.sent, old.gaps, old.overruns, old.expired,
            old.key[0], old.stale_frames, old.max_backlog, old.catch_up_batches, old.max_decode_ms)
        for reason, first, end, count, captured_first, captured_last, drop_first, drop_last in old.discard_ranges:
            conn.logger.bind(tag=__name__).info(
                'S31_STREAM_WAKE_DISCARD sentence={} reason={} firstSample={} endSample={} frames={} '
                'captureMonoMs={}..{} discardMonoMs={}..{}',
                old.key[0], reason, first, end, count, captured_first, captured_last, drop_first, drop_last)
        conn.s31_stream_listener = None
        old = None
    if key is None: return
    if old is None:
        old = conn.s31_stream_listener = PlaybackKeyword(conn,key)
    old.offer(pcm,sample)
