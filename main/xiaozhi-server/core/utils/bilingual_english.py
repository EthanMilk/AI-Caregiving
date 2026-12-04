"""Bounded bilingual acoustic readback shared by dictionary and barge-in.

General readback uses no hotword prompt, text rewriting, device tools or audio
retention. Fixed dictionary-context subclasses share weights and the inference
lock, with options attached only to each new stream. A busy verifier preserves
uncertainty rather than promoting it to chat or device actions.
"""
from functools import lru_cache
from pathlib import Path
import re
import threading
from core.utils.english_words import normalize_english_word
from core.utils.recognition_budget import native_work_allowed

_load_lock = threading.Lock()
MAX_SPEECH_PCM_BYTES = 480000  # 15 seconds of mono PCM16 at 16 kHz.


@lru_cache(maxsize=1)
def _load(directory):
    import sherpa_onnx
    root = Path(directory)
    model = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(root / 'conv_frontend.onnx'), encoder=str(root / 'encoder.int8.onnx'),
        decoder=str(root / 'decoder.int8.onnx'), tokenizer=str(root / 'tokenizer'),
        num_threads=4, max_new_tokens=48, max_total_len=512, hotwords='', provider='cpu')
    return model, threading.Lock()


class BilingualEnglishVerifier:
    stream_hotwords = ''
    stream_max_new_tokens = 24

    def __init__(self, directory):
        root = Path(directory).resolve()
        for name in ('conv_frontend.onnx', 'encoder.int8.onnx', 'decoder.int8.onnx',
                     'tokenizer/vocab.json', 'tokenizer/merges.txt', 'tokenizer/tokenizer_config.json'):
            if not (root / name).is_file():
                raise ValueError('BILINGUAL_ENGLISH_MODEL_UNAVAILABLE')
        with _load_lock:
            self.model, self.lock = _load(str(root))

    def read_speech(self, pcm):
        # Match the explicit-lookup budget used by the first decoder. The
        # shared nonblocking lock still allows at most one inference at a time.
        if not isinstance(pcm, bytes) or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_SPEECH_PCM_BYTES:
            return {'status': 'INVALID_AUDIO'}
        if not native_work_allowed() or not self.lock.acquire(blocking=False):
            return {'status': 'BUSY'}
        try:
            import numpy as np
            samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
            # Leading and trailing context prevent subsecond input being lost
            # at the feature extractor boundary; this never waits on the device.
            samples = np.pad(samples, (4800, 4800))
            stream = self.model.create_stream()
            # sherpa-onnx 1.13.8 applies these to this stream only. Explicitly
            # clear context for open readback after a contextual call, including
            # when that earlier call failed or its owning turn was cancelled.
            stream.set_option('hotwords', self.stream_hotwords)
            stream.set_option('max_new_tokens', str(self.stream_max_new_tokens))
            stream.accept_waveform(16000, samples)
            if not native_work_allowed():
                return {'status': 'BUSY'}
            self.model.decode_stream(stream)
            text = str(stream.result.text).strip()[:1000]
            return {'status': 'SPEECH', 'text': text}
        except Exception:
            return {'status': 'UNAVAILABLE'}
        finally:
            self.lock.release()

    def read_word(self, pcm, primary=''):
        result = self.read_speech(pcm)
        if result.get('status') != 'SPEECH':
            return result
        text = result['text']
        if not text.strip():
            return {'status': 'NO_TRANSCRIPT'}
        try:
            lookup = re.fullmatch(r'(?:请)?(?:帮我)?(?:查一下|查查|查询|查完|查一个|查个|查)(?:英文)?(?:单词|字母)[：:，,。\.\s]*(.{1,66}?)[。.!！?？]*', text)
            token = re.sub(r'[。.!！?？]+$', '', lookup.group(1) if lookup else text).strip()
            # Some decoders insert quotation marks around a correctly heard
            # English word. Accept only a complete, balanced quoted token.
            for opening, closing in [('“', '”'), ('‘', '’'), ('"', '"'), ("'", "'")]:
                if token.startswith(opening) and token.endswith(closing) and len(token) > 2:
                    token = token[1:-1].strip()
                    break
            word = normalize_english_word(token)
            if word:
                return {'status': 'WORD', 'word': word}
            clean = lambda value: re.sub(r'[\s，,。.!！?？、]+', '', value)
            if (re.fullmatch(r'[\u4e00-\u9fff]{1,3}', clean(str(primary)))
                    and clean(text) == clean(str(primary))):
                return {'status': 'PRIMARY_CHINESE'}
            return {'status': 'UNRESOLVED'}
        except Exception:
            return {'status': 'UNAVAILABLE'}

    def verify(self, pcm, primary, candidate):
        result = self.read_word(pcm, primary)
        if result.get('status') == 'WORD':
            return 'MATCH' if result.get('word') == candidate else 'UNRESOLVED'
        return result['status']
