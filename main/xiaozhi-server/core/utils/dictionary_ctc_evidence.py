"""Whole-audio CTC evidence, with fixed competing phrases and a free transcript.

This shares SenseVoice's acoustic model. It is not an independent third ASR.
The caller must also obtain agreement from a separate whole-audio recognizer.
"""
import math

import numpy as np

from core.utils.recognition_budget import native_work_allowed

CONTROLS = ('听拼读', '听拼写', '听拼音')
COMPETITORS = ('听听写', '听写', '天天写', '今天写', '听音乐', '听录音', '听声音',
               '听回音', '拼图', '听拼图', '停止播放', '停止播报', '下一题')
PHRASES = CONTROLS + COMPETITORS + tuple(
    prefix + word for prefix in ('请', '不要', '不用', '别') for word in CONTROLS
) + tuple(word + '是什么意思' for word in CONTROLS)
MAX_FREE_DEFICIT = math.log(4)
MIN_CONTROL_GAP = math.log(8)
MAX_PCM_BYTES = 160000


def ctc_sequence_scores(log_probs, sequences, blank=0):
    """Sum all CTC alignments, including repeated-token blank transitions."""
    if (log_probs.ndim != 2 or len(log_probs) == 0 or not sequences
            or any(not ids for ids in sequences)):
        raise ValueError('Invalid CTC evidence')
    lengths = np.array([2 * len(ids) + 1 for ids in sequences])
    states = np.full((len(sequences), int(max(lengths))), blank, dtype=np.int64)
    for index, ids in enumerate(sequences):
        states[index, 1:len(ids)*2:2] = ids
    valid = np.arange(states.shape[1])[None, :] < lengths[:, None]
    skip = (states != blank) & (states != np.roll(states, 2, axis=1))
    skip[:, :2] = False
    alpha = np.full(states.shape, -np.inf, dtype=np.float64)
    alpha[:, 0] = log_probs[0, blank]
    alpha[:, 1] = log_probs[0, states[:, 1]]
    for frame in log_probs[1:]:
        one = np.roll(alpha, 1, axis=1); one[:, 0] = -np.inf
        two = np.roll(alpha, 2, axis=1); two[:, :2] = -np.inf; two[~skip] = -np.inf
        alpha = np.logaddexp(np.logaddexp(alpha, one), two) + frame[states]
        alpha[~valid] = -np.inf
    rows = np.arange(len(sequences))
    return np.logaddexp(alpha[rows, lengths-1], alpha[rows, lengths-2])


def assess_control_scores(scores, free_score):
    # -inf is a valid zero likelihood when a competing phrase has more
    # tokens than the available frames; NaN and +inf are invalid evidence.
    if not math.isfinite(free_score) or any(
            math.isnan(scores.get(word, -math.inf)) or scores.get(word) == math.inf for word in PHRASES):
        return {'status': 'UNRESOLVED'}
    ranked = sorted(CONTROLS, key=lambda word: scores[word], reverse=True)
    best, other = ranked[:2]
    if not math.isfinite(scores[best]):
        return {'status': 'UNRESOLVED'}
    deficit = free_score - scores[best]
    competitor = max(scores[word] for word in PHRASES if word not in CONTROLS)
    gap = scores[best]-scores[other]
    competitor_deficit = competitor-scores[best]
    evidence = {'freeLogDeficit': deficit, 'otherControlLogGap': gap if math.isfinite(gap) else None,
                'competitorLogDeficit': competitor_deficit if math.isfinite(competitor_deficit) else None,
                'maxFreeLogDeficit': MAX_FREE_DEFICIT, 'minControlLogGap': MIN_CONTROL_GAP}
    accepted = (deficit <= MAX_FREE_DEFICIT and competitor-scores[best] <= MAX_FREE_DEFICIT
                and gap >= MIN_CONTROL_GAP)
    # This remains unresolved evidence, never a standalone decoded command.
    # A separate unprompted full-audio recognizer must agree exactly. Unlike
    # the strict contextual route, it must beat every competing request.
    independent_candidate = (not accepted and best in {'听拼读','听拼写'}
                             and deficit <= math.log(8) and gap >= MIN_CONTROL_GAP
                             and competitor_deficit <= -math.log(2))
    return {'status': 'SPEECH' if accepted else 'UNRESOLVED',
            **({'text': best} if accepted else {}),
            **({'reviewCandidate': best, 'unpromptedAgreementRequired': True}
               if independent_candidate else {}), **evidence}


class DictionaryCTCEvidence:
    def __init__(self, model, inference_lock):
        self.model, self.lock = model, inference_lock
        self.head = model.model.ctc.ctc_lo
        self.blank = model.model.blank_id
        self.tokenizer = model.kwargs['tokenizer']
        self.texts = tuple(word + punctuation for word in PHRASES for punctuation in ('', '。'))
        self.ids = [self.tokenizer.encode(text) for text in self.texts]
        if not all(self.ids):
            raise ValueError('Dictionary CTC tokenizer unavailable')

    def read_speech(self, pcm):
        if not isinstance(pcm, bytes) or len(pcm)%2 or not 5760 <= len(pcm) <= MAX_PCM_BYTES:
            return {'status': 'INVALID_AUDIO'}
        if not native_work_allowed() or not self.lock.acquire(blocking=False):
            return {'status': 'BUSY'}
        hook = None
        try:
            import torch
            captured = []
            hook = self.head.register_forward_hook(lambda module, args, output: captured.append(output.detach()))
            self.model.generate(input=pcm, cache={}, language='auto', use_itn=True,
                                batch_size_s=60, output_timestamp=False)
            if not native_work_allowed():
                return {'status': 'BUSY'}
            if len(captured) != 1 or captured[0].shape[0] != 1 or captured[0].shape[1] <= 4:
                return {'status': 'UNAVAILABLE'}
            # SenseVoice prepends four non-audio tag frames. Every speech
            # frame remains in the scoring window; PCM is never cropped.
            lp = torch.log_softmax(captured[0][0, 4:].float(), dim=-1).cpu().numpy()
            greedy = lp.argmax(-1)
            greedy = greedy[np.r_[True, greedy[1:] != greedy[:-1]]]
            greedy = greedy[greedy != self.blank].tolist()
            if not greedy:
                return {'status': 'NO_TRANSCRIPT'}
            values = ctc_sequence_scores(lp, self.ids + [greedy], self.blank)
            scores = {word: max(float(values[2*i]), float(values[2*i+1])) for i, word in enumerate(PHRASES)}
            return {**assess_control_scores(scores, float(values[-1])),
                    'scope': 'COMPLETE_UNCHANGED_PCM', 'sharedPrimaryAcousticModel': True}
        except Exception:
            return {'status': 'UNAVAILABLE'}
        finally:
            if hook is not None:
                hook.remove()
            self.lock.release()
