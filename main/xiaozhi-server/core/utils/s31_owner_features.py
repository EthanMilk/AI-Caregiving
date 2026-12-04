"""Prepare acoustic frames while listening. Only the admitted final turn runs the decoder."""
import asyncio
from contextvars import ContextVar
import threading

from core.utils.fast_stop import capture_epoch


active = ContextVar('s31_owner_features', default=None)
_slot = threading.BoundedSemaphore(1)


def _frames(frontend, pcm):
    import torch
    from funasr.utils.load_utils import load_bytes
    wave = torch.from_numpy(load_bytes(pcm)).unsqueeze(0)
    return frontend.forward_fbank(wave, torch.tensor([wave.shape[1]]))[0]


def _prepare(frontend, pcm, previous):
    import torch
    if not _slot.acquire(blocking=False):
        return None
    try:
        with torch.inference_mode():
            if previous is None:
                return _frames(frontend, pcm)
            tail = pcm[previous.shape[1] * 320:]
            if len(tail) < 800:
                return previous
            return torch.cat((previous, _frames(frontend, tail)), dim=1)
    except (RuntimeError, TypeError, ValueError):
        return None
    finally:
        _slot.release()


def prepare(conn, provider, voiced):
    if (not getattr(conn, 'client_have_voice', False)
            or getattr(getattr(conn, 'asr_playback_snapshot', None), 'client_is_speaking', True)):
        return
    model = getattr(provider, 'model', None)
    frontend = getattr(model, 'kwargs', {}).get('frontend')
    if (type(frontend).__name__ != 'WavFrontend' or not frontend.snip_edges
            or not frontend.upsacle_samples or frontend.fs != 16000
            or frontend.frame_length != 25 or frontend.frame_shift != 10
            or getattr(model, 'vad_model', None) is not None):
        return
    epoch = capture_epoch(conn)
    pending = getattr(conn, 's31_feature_prefix', None)
    chunks = conn.asr_audio
    size = sum(map(len, chunks))
    if not 8000 <= size <= 480000:
        return
    previous = None
    if pending is not None and pending[0] == epoch and pending[1] is frontend:
        if not pending[3].done() or size < len(pending[2]) + 12800:
            return
        # Leave the latest completed prefix available throughout endpointing.
        if not voiced:
            return
        if not pending[3].cancelled() and pending[3].exception() is None:
            previous = pending[3].result()
    pcm = b''.join(chunks)
    if previous is not None and not pcm.startswith(pending[2]):
        previous = None
    conn.s31_feature_prefix = (epoch, frontend, pcm, asyncio.create_task(
        asyncio.to_thread(_prepare, frontend, pcm, previous)))


def finish(frontend, pcm):
    import torch
    pending = active.get()
    if pending is None or pending[1] is not frontend or not pcm.startswith(pending[2]):
        return None
    task = pending[3]
    if not task.done() or task.cancelled() or task.exception() is not None:
        return None
    features = task.result()
    if features is None:
        return None
    # snip_edges makes each 25 ms window independent. Start at the first
    # uncomputed 10 ms hop, including the overlap and every new speech sample.
    tail = pcm[features.shape[1] * 160 * 2:]
    # SenseVoice increments the returned lengths while adding its control
    # tokens. Its decoder runs under no_grad and needs ordinary tensors here.
    with torch.inference_mode(False), torch.no_grad():
        if len(tail) >= 400 * 2:
            features = torch.cat((features, _frames(frontend, tail)), dim=1)
        return frontend.forward_lfr_cmvn(features, torch.tensor([features.shape[1]]))
