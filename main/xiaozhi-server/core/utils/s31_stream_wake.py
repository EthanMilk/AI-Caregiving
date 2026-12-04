"""Local streaming recognition of the registered name over S31 echo-cancelled playback input."""
import asyncio
from collections import deque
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
lock = threading.Lock()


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
        keywords_file=str(root/'xiaoying-two-tones.txt'), num_threads=1, keywords_score=1.0,
        keywords_threshold=.25, num_trailing_blanks=1)


async def warm(conn):
    try:
        await asyncio.to_thread(spotter)
    except Exception as error:
        conn.logger.bind(tag=__name__).warning('S31_STREAM_WAKE_INIT_FAILED kind={}', type(error).__name__)


class PlaybackKeyword:
    def __init__(self, conn, key):
        self.conn = conn
        self.key = key
        self.frames = deque()
        self.task = None
        self.stream = None
        self.last_sample = None
        self.last_notice = None
        self.retry_at = 0.
        self.total_frames = self.gaps = self.hits = self.sent = self.peak = 0
        conn.logger.bind(tag=__name__).info('S31_STREAM_WAKE_WINDOW scope={}', 'greeting' if key[3] else 'answer')

    def decode(self, data, last):
        # Only one worker owns a stream. Multiple reconnecting clients may share the model.
        with lock:
            engine = spotter()
            first = (last - len(data)//2) & MASK
            if self.stream is None or first != self.last_sample:
                self.stream = engine.create_stream()
            self.last_sample = last
            samples = np.frombuffer(data,dtype='<i2').astype(np.float32) / 32768.
            self.stream.accept_waveform(16000,samples)
            while engine.is_ready(self.stream):
                engine.decode_stream(self.stream)
                if engine.get_result(self.stream) == NAME:
                    engine.reset_stream(self.stream)
                    return True
        return False

    def offer(self, pcm, sample):
        self.total_frames += 1
        if self.total_frames % 8 == 1:
            values = np.frombuffer(pcm,dtype='<i2')
            if len(values):
                self.peak = max(self.peak,int(values.max()),-int(values.min()))
        if time.monotonic() < self.retry_at: return
        if len(self.frames) >= 32:
            self.gaps += 1
            self.frames.clear()
        if self.frames and ((sample - self.frames[-1][0]) & MASK) != len(pcm)//2:
            self.frames.clear()
        self.frames.append((sample,pcm))
        if (self.task is None or self.task.done()) and len(self.frames) >= 4:
            self.task = asyncio.create_task(self.run())

    async def run(self):
        conn = self.conn
        try:
            while len(self.frames) >= 4 and current_key(conn) == self.key and conn.s31_stream_listener is self:
                batch = list(self.frames)
                self.frames.clear()
                last = batch[-1][0]
                started = time.monotonic()
                matched = await asyncio.to_thread(self.decode, b''.join(pcm for _,pcm in batch), last)
                if not matched: continue
                if (current_key(conn) != self.key or conn.s31_stream_listener is not self or
                        time.monotonic()-started > .45): return
                self.hits += 1
                if self.last_notice is not None and ((last-self.last_notice) & MASK) < 9600:
                    continue
                if not self.key[3] and rendering_name(conn):
                    continue
                self.last_notice = last
                name, revision = self.key[2]
                # Keep the beginning of a question that immediately follows the last wake syllable.
                sample = (last - 10240) & MASK
                await conn.websocket.send(json.dumps(dict(type='s31_stream_wake',session_id=conn.session_id,
                    sentence_id=self.key[0], name=name,wake_revision=revision,capture_sample=sample, parent_ticket=self.key[3])))
                self.sent += 1
                conn.logger.bind(tag=__name__).info('S31_STREAM_WAKE_SENT sample={} processingMs={}',
                                                     sample,round((time.monotonic()-started)*1000))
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
        conn.logger.bind(tag=__name__).info('S31_STREAM_WAKE_CLOSED scope={} frames={} peak={} hits={} sent={} gaps={}',
            'greeting' if old.key[3] else 'answer',old.total_frames,old.peak,old.hits,old.sent,old.gaps)
        conn.s31_stream_listener = None
        old = None
    if key is None: return
    if old is None:
        old = conn.s31_stream_listener = PlaybackKeyword(conn,key)
    old.offer(pcm,sample)
