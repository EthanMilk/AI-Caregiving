from collections import deque
from types import SimpleNamespace

import numpy as np
import pytest

from core.providers.vad.silero import VADProvider


class SampleSession:
    def run(self, _, inputs):
        speech = np.max(np.abs(inputs['input'][0, -512:])) > .1
        return np.array([[.99 if speech else .01]], dtype=np.float32), inputs['state']


def detector():
    vad = object.__new__(VADProvider)
    vad.session = SampleSession()
    vad.vad_threshold, vad.vad_threshold_low = .5, .2
    vad.silence_threshold_ms, vad.frame_window_threshold = 700, 3
    return vad


def connection():
    return SimpleNamespace(client_listen_mode='realtime', client_audio_buffer=bytearray(),
        client_have_voice=False, client_voice_stop=False, last_is_voice=False,
        client_voice_window=deque(maxlen=5), vad_last_voice_time=0.)


def feed(vad, conn, speech, windows):
    pcm = np.full(512 * windows, 10000 if speech else 0, dtype='<i2').tobytes()
    return vad.is_vad(conn, pcm)


def test_network_delay_does_not_turn_short_audio_silence_into_an_endpoint(monkeypatch):
    wall = [100.]
    monkeypatch.setattr('core.providers.vad.silero.time.time', lambda: wall[0])
    vad, conn = detector(), connection()
    assert feed(vad, conn, True, 10)
    feed(vad, conn, False, 2)
    wall[0] += 5  # Wi-Fi delivery stalls; only 192 ms of silence was recorded.
    feed(vad, conn, False, 4)
    assert not conn.client_voice_stop
    assert feed(vad, conn, True, 10)
    assert not conn.client_voice_stop


def test_buffered_audio_ends_a_turn_without_waiting_for_wall_clock(monkeypatch):
    monkeypatch.setattr('core.providers.vad.silero.time.time', lambda: 100.)
    vad, conn = detector(), connection()
    feed(vad, conn, True, 10)
    feed(vad, conn, False, 30)  # 960 ms of actual trailing silence, delivered in a burst.
    assert conn.client_voice_stop


def test_mid_sentence_pause_is_preserved_and_other_connections_are_independent(monkeypatch):
    monkeypatch.setattr('core.providers.vad.silero.time.time', lambda: 100.)
    vad, first, second = detector(), connection(), connection()
    feed(vad, first, True, 10)
    feed(vad, first, False, 12)
    feed(vad, second, False, 60)
    assert not first.client_voice_stop and not second.client_voice_stop
    feed(vad, first, True, 10)
    feed(vad, first, False, 30)
    assert first.client_voice_stop and not second.client_voice_stop


def test_fresh_speech_resets_silence_accumulation(monkeypatch):
    monkeypatch.setattr('core.providers.vad.silero.time.time', lambda: 100.)
    vad, conn = detector(), connection()
    for _ in range(4):
        feed(vad, conn, True, 10)
        feed(vad, conn, False, 12)
        assert not conn.client_voice_stop
    feed(vad, conn, False, 30)
    assert conn.client_voice_stop


def test_realtime_pause_setting_preserves_a_short_pause_without_changing_other_modes(monkeypatch):
    monkeypatch.setattr('core.providers.vad.silero.time.time', lambda: 100.)
    vad, realtime, automatic = detector(), connection(), connection()
    vad.realtime_silence_threshold_ms = 1000
    automatic.client_listen_mode = 'auto'
    for conn in (realtime, automatic):
        feed(vad, conn, True, 10)
        feed(vad, conn, False, 27)  # 864 ms, ordinary hesitation within one sentence.
    assert not realtime.client_voice_stop
    assert automatic.client_voice_stop
    feed(vad, realtime, True, 10)
    assert not realtime.client_voice_stop
    feed(vad, realtime, False, 35)
    assert realtime.client_voice_stop


def test_open_answer_keeps_an_explanation_and_example_in_one_capture():
    vad,answer,ordinary=detector(),connection(),connection()
    vad.realtime_silence_threshold_ms=1000
    answer.education_mode={'kind':'lesson','answerMinChars':4}
    for conn in (answer,ordinary):
        feed(vad,conn,True,10)
        feed(vad,conn,False,40)  # 1.28s sentence pause, not end of the answer.
    assert not answer.client_voice_stop
    assert ordinary.client_voice_stop
    feed(vad,answer,True,20)
    assert not answer.client_voice_stop and answer.vad_silence_samples==0
    feed(vad,answer,False,60)
    assert answer.client_voice_stop


@pytest.mark.parametrize('mode,speaking',[
    ({'kind':'lesson','answerMinChars':0},False),
    ({'kind':'lesson','answerMinChars':2},False),
    ({'kind':'lesson','answerMinChars':4},True),
    ({'kind':'lesson','answerMinChars':4,'query':'今'},False),
    ({'kind':'dictionary','query':'今'},False),
    ({'kind':'story','answerMinChars':4},False),
])
def test_open_answer_pause_does_not_slow_exact_questions_dictionary_or_playback(mode,speaking):
    vad,conn=detector(),connection()
    vad.realtime_silence_threshold_ms=1000
    conn.education_mode=mode;conn.client_is_speaking=speaking
    feed(vad,conn,True,10);feed(vad,conn,False,40)
    assert conn.client_voice_stop


def test_resumed_speech_in_the_same_opus_packet_cancels_a_provisional_endpoint():
    vad, conn = detector(), connection()
    conn.client_have_voice = True
    conn.vad_silence_samples = 11008  # 688 ms, just below this detector's endpoint.
    conn.client_voice_window.extend([False, False, False, True, True])
    # 4 ms carried from the previous packet + one 60 ms/960-sample Opus frame.
    conn.client_audio_buffer.extend(np.zeros(64, dtype='<i2').tobytes())
    frame = np.concatenate([np.zeros(448), np.full(512, 10000)]).astype('<i2').tobytes()
    assert vad.is_vad(conn, frame)
    assert not conn.client_voice_stop, 'new speech later in this packet must keep the sentence open'
    assert conn.vad_silence_samples == 0


@pytest.mark.parametrize('kind,query,card,short', [
    ('dictionary','今天',{'id':'confirmed'},True),
    ('dictionary','cat',{'id':'confirmed'},False),
    ('lesson','今天',{'id':'confirmed'},False),
    ('story','',{'id':'confirmed'},False),
    ('read','今天',{'id':'confirmed'},False),
    ('dictionary','今天',None,True),
    ('dictionary','今天',{},True),
    ('dictionary','',{'id':'awaiting'},False),
])
def test_only_confirmed_chinese_query_uses_shorter_endpoint_even_after_lcd_timeout(kind,query,card,short):
    vad,conn=detector(),connection()
    vad.realtime_silence_threshold_ms=1000
    vad.dictionary_silence_threshold_ms=480
    conn.education_mode={'kind':kind,'query':query};conn.last_education_card=card
    feed(vad,conn,True,10)
    feed(vad,conn,False,24) # 768ms including the established VAD window tail.
    assert conn.client_voice_stop is short
    if not short:
        feed(vad,conn,True,10)
        assert not conn.client_voice_stop
        feed(vad,conn,False,40)
        assert conn.client_voice_stop


def test_dictionary_short_endpoint_preserves_a_300ms_pause_within_negated_request():
    vad,conn=detector(),connection()
    vad.realtime_silence_threshold_ms=1000;vad.dictionary_silence_threshold_ms=480
    conn.education_mode={'kind':'dictionary','query':'今天'};conn.last_education_card={'id':'confirmed'}
    feed(vad,conn,True,10) # The child's negation.
    feed(vad,conn,False,10)
    assert not conn.client_voice_stop
    feed(vad,conn,True,20) # The requested object remains in the same recording.
    assert not conn.client_voice_stop
    feed(vad,conn,False,30)
    assert conn.client_voice_stop


def test_speech_at_the_start_of_a_packet_is_not_hidden_by_its_last_silent_window():
    vad, conn = detector(), connection()
    conn.client_have_voice = True
    conn.client_voice_window.extend([False, True, True, False, False])
    conn.client_audio_buffer.extend(np.full(64, 10000, dtype='<i2').tobytes())
    frame = np.concatenate([np.full(448, 10000), np.zeros(512)]).astype('<i2').tobytes()
    assert vad.is_vad(conn, frame), 'whole-packet speech must invalidate an older ASR preview'
    assert not conn.last_is_voice and not conn.client_voice_stop


@pytest.mark.parametrize('mode', ['auto', 'realtime'])
def test_continuous_capture_refreshes_neural_state_only_while_idle(mode):
    vad = detector()
    idle, playing, in_turn = (connection() for _ in range(3))
    playing.client_is_speaking = True
    in_turn.client_have_voice = True
    for conn in (idle, playing, in_turn):
        conn.client_listen_mode = mode
        vad._init_connection_state(conn)
        conn._vad_state.fill(1)
        feed(vad, conn, False, 63)
        assert conn._vad_state.any()
        feed(vad, conn, False, 1)
    assert not idle._vad_state.any()
    assert all(conn._vad_state.any() for conn in (playing, in_turn))


@pytest.mark.parametrize('mode', ['auto', 'realtime'])
def test_speech_after_long_background_noise_is_not_suppressed_by_stale_state(mode):
    class NoiseAdaptingSession:
        def run(self, _, inputs):
            state = inputs['state'].copy()
            speech = np.max(np.abs(inputs['input'][0, -512:])) > .1
            probability = .99 if speech and state[0, 0, 0] < 128 else .01
            if not speech:
                state[0, 0, 0] += 1
            return np.array([[probability]], dtype=np.float32), state

    vad, conn = detector(), connection()
    vad.session = NoiseAdaptingSession()
    conn.client_listen_mode = mode
    assert not feed(vad, conn, False, 480)
    assert feed(vad, conn, True, 10)
    assert conn.client_have_voice and not conn.client_voice_stop


def test_new_capture_epoch_discards_previous_neural_context_and_peak_envelope():
    vad, conn = detector(), connection()
    conn.audio_input_generation = 3
    vad._init_connection_state(conn)
    conn._vad_state.fill(100)
    conn._vad_context.fill(.9)
    conn._vad_input_peak = .9
    conn._vad_idle_samples = 10000
    conn.audio_input_generation = 4  # ordered listen.start after device playback
    received = []
    class Session:
        def run(self, _, inputs):
            received.append(inputs)
            probability = .99 if not inputs['state'].any() else .01
            return np.array([[probability]], dtype=np.float32), inputs['state']
    vad.session = Session()
    vad.max_input_gain = 8
    assert feed(vad, conn, True, 5)
    assert not received[0]['state'].any()
    assert not received[0]['input'][0, :64].any()
    assert conn._vad_input_peak < .9
    assert conn.client_have_voice


def test_contiguous_capture_retains_neural_state_between_packets():
    vad, conn = detector(), connection()
    conn.audio_input_generation = 5
    vad._init_connection_state(conn)
    conn._vad_state.fill(2)
    feed(vad, conn, True, 3)
    assert np.all(conn._vad_state == 2)


def test_completed_utterance_cannot_poison_detection_of_the_next_short_command():
    vad, conn = detector(), connection()
    conn.audio_input_generation = 5
    conn.asr_utterance_generation = 7
    vad._init_connection_state(conn)
    conn._vad_state.fill(100)
    conn._vad_context.fill(.8)
    class AdaptedSession:
        def run(self, _, inputs):
            probability = .99 if not inputs['state'].any() else .001
            return np.array([[probability]], dtype=np.float32), inputs['state']
    vad.session = AdaptedSession()
    conn.asr_utterance_generation += 1  # Finished endpoint; stream itself stays open.
    assert feed(vad, conn, True, 5)
    assert conn.client_have_voice
    assert conn._vad_capture_generation == 5


def test_quiet_asr_duplex_refreshes_detector_while_legacy_playback_keeps_its_state():
    vad = detector()
    duplex, legacy, speaking = connection(), connection(), connection()
    for conn in (duplex,legacy,speaking):
        conn.client_is_speaking = True
        vad._init_connection_state(conn)
        conn._vad_state.fill(1)
    duplex.interruption_mode = speaking.interruption_mode = 'asr'
    speaking.client_have_voice = True
    for conn in (duplex,legacy,speaking):feed(vad,conn,False,64)
    assert not duplex._vad_state.any()
    assert legacy._vad_state.any() and speaking._vad_state.any()
