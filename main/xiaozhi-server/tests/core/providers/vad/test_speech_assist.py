from core.providers.vad.speech_assist import SpeechAssist
from test_silero_endpoint import detector, connection
import numpy as np


class Acoustic:
    def __init__(self, values):
        self.values = iter(values)
    def is_speech(self, pcm, rate):
        assert rate == 16000 and len(pcm) == 640
        return next(self.values)


def test_startup_transient_and_neural_only_noise_cannot_open_an_utterance():
    assist = SpeechAssist(Acoustic([True]*3 + [False]*30))
    assert not any(assist.observe(bytes(640), .4) for _ in range(33))
    assist = SpeechAssist(Acoustic([True]*100))
    assert not any(assist.observe(bytes(640), .01) for _ in range(100))


def test_sustained_acoustic_speech_and_neural_evidence_are_both_required():
    assist = SpeechAssist(Acoustic([True]*6 + [False] + [True]*5))
    assert not any(assist.observe(bytes(640), .25) for _ in range(5))
    assert assist.observe(bytes(640), .25)
    assert not assist.observe(bytes(640), .25)
    assert all(assist.observe(bytes(640), .01) for _ in range(5))


def test_weak_continuation_survives_a_pause_but_a_new_noise_epoch_needs_consensus():
    assist = SpeechAssist(Acoustic([True]*6 + [False]*15 + [True]*20 + [False]*50 + [True]*20))
    for _ in range(6):assist.observe(bytes(640), .3)
    assert not any(assist.observe(bytes(640), .01) for _ in range(15))
    assert all(assist.observe(bytes(640), .01) for _ in range(20))
    assert not any(assist.observe(bytes(640), .01) for _ in range(50))
    assert not any(assist.observe(bytes(640), .01) for _ in range(20))


def test_stationary_noise_cannot_hold_an_utterance_open_after_neural_speech_ends():
    assist = SpeechAssist(Acoustic([True]*300), 200, .05)
    for _ in range(10):assist.observe(bytes(640), .4)
    assert assist.trusted
    results = [assist.observe(bytes(640), .003) for _ in range(200)]
    assert any(results[:10]) and not any(results[60:])
    assert len(assist.pending) < 640 and assist.evidence_age_ms <= 1000
    for _ in range(10):result = assist.observe(bytes(640), .3)
    assert result, 'a later real utterance must rearm without reconnecting'


def test_frame_splitting_preserves_decisions_and_memory_is_bounded():
    whole = SpeechAssist(Acoustic([True]*160))
    split = SpeechAssist(Acoustic([True]*160))
    for _ in range(100):
        expected = whole.observe(bytes(1024), .3)
        split.observe(bytes(400), .3)
        actual = split.observe(bytes(624), .3)
        assert expected == actual
        assert len(split.pending) < 640 and len(split.probabilities) <= 10
    assert split.speech_ms <= 1000


def test_capture_epochs_and_connections_have_independent_acoustic_state():
    vad = detector()
    vad.speech_assist_factory = lambda: Acoustic([True]*100)
    first, second = connection(), connection()
    first.audio_input_generation = 1
    vad._init_connection_state(first)
    vad._init_connection_state(second)
    old = first._vad_assist
    for _ in range(6):old.observe(bytes(640), .3)
    assert old.speech_ms == 120 and second._vad_assist.speech_ms == 0
    first.audio_input_generation = 2
    vad._init_connection_state(first)
    assert first._vad_assist is not old and first._vad_assist.speech_ms == 0


def test_validated_short_speech_does_not_require_a_second_onset_window():
    class QuietSession:
        def run(self, _, inputs):
            return np.array([[.16]], dtype=np.float32), inputs['state']
    vad, conn = detector(), connection()
    vad.session = QuietSession()
    vad.speech_assist_factory = lambda: Acoustic([True]*6 + [False]*40)
    for _ in range(3):
        assert not vad.is_vad(conn, bytes(1024))  # only 80 ms of full WebRTC frames
    assert vad.is_vad(conn, bytes(1024))  # sustained 120 ms consensus, no extra delay
    assert conn.client_have_voice
