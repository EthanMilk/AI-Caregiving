"""Optional unprompted full-audio reader for an already identified phonics turn."""
from functools import lru_cache
from pathlib import Path
import threading
from core.utils.recognition_budget import native_work_allowed
from core.utils.bilingual_english import MAX_SPEECH_PCM_BYTES

# Match the complete-utterance review limit, not the five-second stop-probe
# limit. Onset history and trailing silence belong to the original recording.
MAX_PCM_BYTES = MAX_SPEECH_PCM_BYTES
_load_lock = threading.Lock()


@lru_cache(maxsize=1)
def _load(directory):
    import sherpa_onnx
    root = Path(directory)
    model = sherpa_onnx.OfflineRecognizer.from_fire_red_asr_ctc(
        model=str(root / 'model.int8.onnx'), tokens=str(root / 'tokens.txt'),
        num_threads=2, provider='cpu')
    return model, threading.Lock()


class PhonicsFormRecognizer:
    def __init__(self, directory):
        root = Path(directory).resolve()
        if not all((root / name).is_file() for name in ('model.int8.onnx', 'tokens.txt')):
            raise ValueError('PHONICS_FORM_MODEL_UNAVAILABLE')
        with _load_lock:
            self.model, self.lock = _load(str(root))

    def read_speech(self, pcm):
        if not isinstance(pcm, bytes) or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_PCM_BYTES:
            return {'status': 'INVALID_AUDIO'}
        if not native_work_allowed() or not self.lock.acquire(blocking=False):
            return {'status': 'BUSY'}
        try:
            import numpy as np
            # Use every original sample; no prompt, vocabulary bias, trimming,
            # resampling, padding, gain changes or retained audio/stream cache.
            samples = np.frombuffer(pcm, '<i2').astype(np.float32) / 32768
            stream = self.model.create_stream()
            stream.accept_waveform(16000, samples)
            if not native_work_allowed():
                return {'status': 'BUSY'}
            self.model.decode_stream(stream)
            text = str(stream.result.text).strip()
            if not native_work_allowed():
                return {'status': 'BUSY'}
            if not text or len(text) > 1000:
                return {'status': 'NO_TRANSCRIPT'}
            return {'status': 'SPEECH', 'text': text}
        except Exception:
            return {'status': 'UNAVAILABLE'}
        finally:
            self.lock.release()
