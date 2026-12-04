import itertools
import math
import threading
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from core.utils.dictionary_ctc_evidence import (
    PHRASES, DictionaryCTCEvidence, assess_control_scores, ctc_sequence_scores,
)


@pytest.mark.parametrize('sequence', [[1], [2], [1, 2], [1, 1], [2, 1, 2]])
def test_forward_sum_matches_all_alignments_and_repeated_syllables(sequence):
    probabilities = np.array([[.2, .6, .2], [.3, .4, .3], [.5, .1, .4], [.4, .4, .2], [.2, .3, .5]])
    expected = 0.
    for path in itertools.product(range(3), repeat=len(probabilities)):
        collapsed = [value for index, value in enumerate(path) if (index == 0 or path[index-1] != value) and value != 0]
        if collapsed == sequence:
            expected += math.prod(probabilities[index, value] for index, value in enumerate(path))
    actual = ctc_sequence_scores(np.log(probabilities), [sequence])[0]
    assert math.exp(actual) == pytest.approx(expected, abs=1e-12)


def scores(best=-3.61, dictation=-2.79):
    return {**dict.fromkeys(PHRASES, -30.), '听拼写': best, '听听写': dictation}


def test_near_acoustic_candidate_and_true_dictation_remain_distinct():
    assert assess_control_scores(scores(), -2.79)['text'] == '听拼写'
    true_dictation = assess_control_scores(scores(-5.64, -.35), -.35)
    assert true_dictation['status'] == 'UNRESOLVED' and 'text' not in true_dictation


@pytest.mark.parametrize('deficit,competitor_deficit,other_gap,eligible',[
    (1.89,-.77,12.,True),(2.08,-.77,12.,False),(1.89,-.5,12.,False),
    (1.89,.2,12.,False),(1.89,-.77,1.,False),(5.19,5.19,12.,False),
])
def test_review_candidate_is_unresolved_and_requires_competitor_margin(deficit,competitor_deficit,other_gap,eligible):
    evidence=scores(-3.,-3.+competitor_deficit);evidence['听拼读']=-3.-other_gap
    result=assess_control_scores(evidence,-3.+deficit)
    assert result['status']=='UNRESOLVED' and 'text' not in result
    assert bool(result.get('unpromptedAgreementRequired')) is eligible
    assert result.get('reviewCandidate')==('听拼写' if eligible else None)


@pytest.mark.parametrize('competitor', ['不要听拼写', '不用听拼写', '别听拼写', '天天写', '今天写', '听音乐', '听拼写是什么意思'])
def test_competing_whole_request_cannot_be_deleted_into_a_control(competitor):
    evidence = scores(); evidence[competitor] = -.1
    assert assess_control_scores(evidence, -.1)['status'] == 'UNRESOLVED'


def test_other_controls_nan_and_unrestricted_transcript_keep_uncertainty():
    evidence = scores(); evidence['听拼读'] = -3.7
    assert assess_control_scores(evidence, -2.79)['status'] == 'UNRESOLVED'
    assert assess_control_scores(scores(), float('nan'))['status'] == 'UNRESOLVED'
    evidence = scores(); evidence['听拼写'] = float('inf')
    assert assess_control_scores(evidence, -2.)['status'] == 'UNRESOLVED'
    assert assess_control_scores(scores(), -.01)['status'] == 'UNRESOLVED'


def fake_model(monkeypatch, fail=False):
    class Tensor:
        def __init__(self, values): self.values = np.asarray(values)
        @property
        def shape(self): return self.values.shape
        def __getitem__(self, index): return Tensor(self.values[index])
        def detach(self): return self
        def float(self): return self
        def cpu(self): return self
        def numpy(self): return self.values
    def log_softmax(value, dim):
        values = value.values - value.values.max(axis=dim, keepdims=True)
        return Tensor(values - np.log(np.exp(values).sum(axis=dim, keepdims=True)))
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(log_softmax=log_softmax))
    class Head:
        def __init__(self): self.hooks = {}
        def register_forward_hook(self, callback):
            self.hooks[1] = callback
            return SimpleNamespace(remove=lambda: self.hooks.pop(1))
        def __call__(self, value):
            for callback in self.hooks.values(): callback(self, (), value)
    chars = sorted(set(''.join(PHRASES)+'。'))
    mapping = {value: index+1 for index, value in enumerate(chars)}
    tokenizer = SimpleNamespace(encode=lambda text: [mapping[value] for value in text])
    head = Head()
    calls = []
    def generate(**kwargs):
        calls.append(kwargs)
        if fail:
            raise RuntimeError('model unavailable')
        ids = [mapping[value] for value in '听拼写']
        logits = np.full((1, 10, len(mapping)+1), -15.)
        logits[:, :4, 0] = 15.
        for index, value in enumerate(ids):
            logits[0, 4+index*2, value] = 15.
            logits[0, 5+index*2, 0] = 15.
        head(Tensor(logits))
    return SimpleNamespace(model=SimpleNamespace(ctc=SimpleNamespace(ctc_lo=head), blank_id=0),
                           kwargs={'tokenizer': tokenizer}, generate=generate), calls, head


def test_reader_scores_complete_unchanged_pcm_and_removes_hooks(monkeypatch):
    model, calls, head = fake_model(monkeypatch)
    lock = threading.Lock(); reader = DictionaryCTCEvidence(model, lock)
    pcm = b'\x01\x10' * 32000
    result = reader.read_speech(pcm)
    assert result['status'] == 'SPEECH' and result['text'] == '听拼写'
    assert result['sharedPrimaryAcousticModel'] is True
    assert calls[0]['input'] is pcm and calls[0]['language'] == 'auto'
    assert not head.hooks and not lock.locked()
    lock.acquire()
    assert reader.read_speech(pcm)['status'] == 'BUSY' and len(calls) == 1
    lock.release()
    assert reader.read_speech(pcm+b'\0')['status'] == 'INVALID_AUDIO'
    assert reader.read_speech(pcm*3)['status'] == 'INVALID_AUDIO'


def test_exception_releases_the_primary_model_and_temporary_hook(monkeypatch):
    model, calls, head = fake_model(monkeypatch, fail=True)
    lock = threading.Lock(); reader = DictionaryCTCEvidence(model, lock)
    assert reader.read_speech(bytes(64000))['status'] == 'UNAVAILABLE'
    assert not head.hooks and not lock.locked()
