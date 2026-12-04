"""In-process S31 adapter for xinnan VoiceprintService using its pinned CAM++ model."""
from hashlib import sha256
from pathlib import Path

import numpy as np
import torch
from modelscope.models.audio.sv.DTDNN import SpeakerVerificationCAMPPlus

from .voiceprint_service import VoiceprintService


MODEL = 'iic/speech_campplus_sv_zh-cn_3dspeaker_16k'
CHECKPOINT = 'campplus_cn_3dspeaker.bin'
WEIGHTS_SHA256 = '376211a17117461dadb06a1f1fc5dc41b45917ef9e02ecf26dde8e402b6cd84b'
DIMENSION = 512


class S31Encoder:
    """The S31 already supplies validated 16 kHz mono PCM. Keep it in memory."""

    def __init__(self, directory: Path, *, threshold=0.40):
        if sha256((directory / CHECKPOINT).read_bytes()).hexdigest() != WEIGHTS_SHA256:
            raise ValueError('Unexpected 3D-Speaker checkpoint')
        self.model = SpeakerVerificationCAMPPlus(
            str(directory), {'sample_rate': 16000, 'fbank_dim': 80, 'emb_size': DIMENSION},
            device='cpu', pretrained_model=CHECKPOINT,
        )
        self.model.eval()
        self.service = VoiceprintService(pcm_pipeline=self.pipeline, threshold=threshold)
        self.embedding(np.zeros(16000, dtype=np.float32))

    @torch.inference_mode()
    def pipeline(self, inputs, *, output_emb):
        sample, = inputs
        if not output_emb or sample.ndim != 1 or sample.dtype != np.float32:
            raise ValueError('Expected a mono PCM float buffer')
        return {'embs': self.model.forward(np.ascontiguousarray(sample))}

    def embedding(self, pcm):
        vector = self.service.extract_voiceprint(pcm)
        norm = np.linalg.norm(vector)
        if vector.shape != (DIMENSION,) or not np.isfinite(norm) or norm < 1e-6:
            raise ValueError('Invalid 3D-Speaker embedding')
        return vector / norm

    def similarities(self, refs, vector):
        return [float(np.clip(self.service.calculate_similarity(ref, vector), -1, 1)) for ref in refs]

