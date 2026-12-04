"""Local streaming Mandarin recognition for a single provisional owner capture."""
import asyncio
import json
import re
from dataclasses import dataclass, field

from core.utils.fast_stop import capture_epoch
from core.utils import owner_interruption


@dataclass
class Capture:
    epoch: tuple
    owner: object
    followup: bool
    comparison: asyncio.Task
    decoder: object = None
    work: asyncio.Task = None
    chunks: int = 0
    prefix: bytearray = field(default_factory=bytearray)
    segments: list = field(default_factory=list)
    partial: str = ''
    stable_end: int = 0
    processed: int = 0
    proof_bytes: int = 0
    retried: bool = False
    primary: object = None
    primary_attempts: int = 0

    def feed(self, recognizer, data):
        if self.decoder is None:
            self.decoder = recognizer.decoder_type(recognizer.model, 16000)
        if self.decoder.AcceptWaveform(data):
            words = json.loads(self.decoder.Result()).get('text', '')
            self.segments.append(words)
        else:
            words = json.loads(self.decoder.PartialResult()).get('partial', '')
        words = ''.join(words.split())
        self.processed += len(data)
        self.stable_end = self.processed if words and words == self.partial else 0
        self.partial = words

    def finish(self, recognizer, tail):
        if tail:
            self.feed(recognizer, tail)
        self.segments.append(json.loads(self.decoder.FinalResult()).get('text', ''))
        return ' '.join(self.segments).strip()


def local_review_provider(conn, provider):
    if getattr(provider, '_stop_recognizer', None) is not None:
        return provider
    if (getattr(provider, 'local_review_on_cloud', False)
            and getattr(conn, 's31_quality_session', False)):
        return getattr(conn, '_asr', None)


def prepare(conn, provider, voiced, make_wav):
    owner = getattr(conn, 's31_owner_voiceprint', None)
    recognizer = getattr(local_review_provider(conn,provider), '_stop_recognizer', None)
    if (owner is None or recognizer is None or not getattr(conn, 's31_quality_session', False)
            or not conn.client_have_voice or getattr(conn, 'owner_interruption', None) is not None
            or getattr(getattr(conn, 'asr_playback_snapshot', None), 'client_is_speaking', True)):
        return
    epoch, mode = capture_epoch(conn), bool(owner_interruption.wake_followup(conn))
    capture = getattr(conn, 's31_streaming_input', None)
    chunks = conn.asr_audio
    size = sum(map(len, chunks))
    if size > 480000:
        conn.s31_streaming_input = None
        return
    if capture is None or (capture.epoch, capture.owner, capture.followup) != (epoch, owner, mode):
        if not voiced or size < 32000:
            return
        # Speaker matching runs locally with the same enrolled profile and threshold.
        # This proof only permits a private decoder to receive this capture.
        proof = asyncio.create_task(owner.compare(make_wav(b''.join(chunks)), during_pause=mode))
        conn.s31_streaming_input = Capture(epoch, owner, mode, proof, proof_bytes=size)
        return
    if not capture.comparison.done() or capture.comparison.cancelled():
        return
    if capture.comparison.exception() or capture.comparison.result().outcome != 'MATCH':
        if voiced and not capture.retried and size >= capture.proof_bytes + 19200:
            capture.retried = True
            capture.comparison = asyncio.create_task(owner.compare(make_wav(b''.join(chunks)), during_pause=mode))
        return
    prepare = getattr(provider, 'prepare_owner_primary', None)
    position = getattr(conn, 'asr_vad_position', None)
    playback = conn.asr_playback_snapshot
    kind = getattr(conn, 'education_mode', {}).get('kind')
    if (callable(prepare) and position and position[0] == epoch and not voiced
            and getattr(conn, 'vad_silence_samples', 0) >= 1536
            and not getattr(playback, 'preroll_playback_reference', None)
            and not getattr(playback, 'setting_kind', None)
            and (not kind or kind == 'dictionary' and standalone_question(capture.partial))
            and capture.primary_attempts < 2
            and (capture.primary is None or capture.primary[0] != position and capture.primary[3].done())):
        pcm = b''.join(chunks)
        capture.primary = position, playback, pcm, asyncio.create_task(prepare(pcm, playback))
        capture.primary_attempts += 1
    if capture.work is not None and (not capture.work.done() or capture.work.cancelled() or capture.work.exception()):
        return
    if size - len(capture.prefix) < 6400:
        return
    part = b''.join(chunks[capture.chunks:])
    if len(capture.prefix) + len(part) != size:
        return
    capture.chunks = len(chunks)
    capture.prefix.extend(part)
    capture.work = asyncio.create_task(asyncio.to_thread(capture.feed, recognizer, part))


def standalone_question(text):
    """Recognize a self-contained new topic without consuming a card follow-up."""
    from core.utils.speech_intents import complete_arithmetic
    value = re.sub(r'[\s，。！？,!?]', '', text or '')
    if complete_arithmetic(value):
        return True
    if re.search(r'这个|那个|这句|那句|这个字|单词|拼写|拼读|怎么读|什么意思|怎么写|字典|词典|翻译|上一|下一|刚才', value):
        return False
    return bool(re.fullmatch(r'(?:请问)?[\u3400-\u9fff]{1,16}(?:为什么.{2,24}|是怎么.{2,24}的|'
                             r'是怎样.{2,24}的|有(?:多少|几).{1,8}|是什么|在哪里)', value))


def owner_left_dictionary(conn):
    if getattr(conn, 'education_mode', {}).get('kind') != 'dictionary':
        return False
    capture = getattr(conn, 's31_streaming_input', None)
    return bool(capture and capture.epoch == capture_epoch(conn) and standalone_question(capture.partial))


def has_stable_question_end(conn, epoch):
    """A soft endpoint hint only for unambiguous sentence-final particles."""
    capture = getattr(conn, 's31_streaming_input', None)
    if not capture or capture.epoch != epoch or not capture.work or not capture.work.done():
        return False
    if capture.work.cancelled() or capture.work.exception() is not None:
        return False
    return (capture.stable_end == len(capture.prefix) and capture.stable_end > 0
            and (re.fullmatch(r'[\u3400-\u9fff]{4,}(?:吗|么呢|的呢)', capture.partial) is not None
                 or standalone_question(capture.partial) and capture.partial.endswith(('的', '几', '多少', '哪里', '什么'))))


def primary_at_endpoint(capture, position, playback, pcm):
    if not capture or not capture.primary:
        return None
    last, expected, prefix, task = capture.primary
    if (last != position or expected != playback or task.cancelled()
            or len(pcm) - len(prefix) > 48000 or not pcm.startswith(prefix)):
        return None
    return task


def review_agreement(words, readback, review, active):
    """Two whole-audio local decoders can overlap the primary final transcription."""
    if words is None or readback is None:
        return
    independent = readback[1]
    def completed(_):
        if not active() or not all(job.done() and not job.cancelled() for job in (words, independent)):
            return
        if any(job.exception() is not None for job in (words, independent)):
            return
        from core.utils.s31_mandarin_review import compact
        reading = independent.result()
        if not isinstance(reading, dict) or reading.get('status') != 'SPEECH':
            return
        text = reading.get('text', '')
        if isinstance(text, str) and 4 <= len(text) <= 600 and compact(text) == compact(words.result() or ''):
            review({'content': text, 'event': 'Speech', 'language': 'zh'})
    words.add_done_callback(completed)
    independent.add_done_callback(completed)


def final_candidate(capture, owner, mode, utterance, pcm, recognizer):
    # Called after the definitive full-sample owner MATCH. The word stream is
    # useful only for the exact captured bytes, including everything after a pause.
    if (capture is None or capture.owner is not owner or capture.followup != mode
            or capture.epoch != (utterance.timing or {}).get('capture_epoch')
            or capture.work is None or not pcm.startswith(capture.prefix)):
        return None

    async def finish():
        try:
            await capture.work
            return await asyncio.to_thread(capture.finish, recognizer, pcm[len(capture.prefix):])
        except (ValueError, TypeError, OSError, RuntimeError):
            return ''
    return asyncio.create_task(finish())
