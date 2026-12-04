from types import SimpleNamespace

import numpy as np

from core.providers.vad.silero import VADProvider
from test_silero_endpoint import detector, connection


def test_weak_input_conditioning_preserves_original_asr_pcm():
    vad, conn = detector(), connection()
    vad.max_input_gain = 8
    raw = np.full(512, .004, dtype=np.float32)
    original = raw.copy()
    conditioned = vad._condition_input(conn, raw)
    np.testing.assert_array_equal(raw, original)
    np.testing.assert_allclose(conditioned, raw * 8)
    assert conn._vad_last_input_gain == 8


def test_nearby_loud_speech_is_never_clipped_or_attenuated():
    vad, conn = detector(), connection()
    vad.max_input_gain = 8
    samples = np.linspace(-.9, .9, 512, dtype=np.float32)
    np.testing.assert_array_equal(vad._condition_input(conn, samples), samples)
    assert conn._vad_last_input_gain == 1


def test_peak_limit_attacks_immediately_and_releases_between_packets():
    vad, conn = detector(), connection()
    vad.max_input_gain = 8
    quiet = np.full(512, .001, dtype=np.float32)
    assert np.max(vad._condition_input(conn, quiet)) < .01
    loud = np.full(512, .2, dtype=np.float32)
    assert np.max(vad._condition_input(conn, loud)) <= .250001
    previous = conn._vad_last_input_gain
    for _ in range(8):
        vad._condition_input(conn, quiet)
        assert previous <= conn._vad_last_input_gain <= previous / .95 + 1e-6
        previous = conn._vad_last_input_gain


def test_one_loud_device_cannot_change_another_devices_gain():
    vad, first, second = detector(), connection(), connection()
    vad.max_input_gain = 8
    vad._condition_input(first, np.full(512, .8, dtype=np.float32))
    vad._condition_input(second, np.full(512, .004, dtype=np.float32))
    assert first._vad_last_input_gain == 1
    assert second._vad_last_input_gain == 8
    vad.release_conn_resources(second)
    assert not hasattr(second, '_vad_input_peak')
    assert not hasattr(second, '_vad_last_input_gain')


def test_default_conditioning_preserves_existing_detector_behavior():
    vad, conn = detector(), connection()
    raw = np.full(512, .004, dtype=np.float32)
    assert vad._condition_input(conn, raw) is raw
    assert not hasattr(conn, '_vad_input_peak')


def test_disabled_conditioning_reports_current_unity_gain_instead_of_stale_gain():
    vad,conn=detector(),connection();vad.max_input_gain=4
    samples=np.full(512,.004,dtype=np.float32)
    vad._condition_input(conn,samples)
    assert conn._vad_last_input_gain==4
    vad.max_input_gain=1
    assert vad._condition_input(conn,samples) is samples
    assert conn._vad_last_input_gain==1


def test_neural_context_contains_the_conditioned_previous_packet():
    vad, conn = detector(), connection()
    vad.max_input_gain = 8
    received = []
    class Session:
        def run(self, _, inputs):
            received.append(inputs['input'].copy())
            return np.array([[.99]], dtype=np.float32), inputs['state']
    vad.session = Session()
    pcm = np.full(1024, 150, dtype='<i2').tobytes()
    vad.is_vad(conn, pcm)
    np.testing.assert_allclose(received[1][0, :64], 150 / 32768 * 8)
    assert pcm == np.full(1024, 150, dtype='<i2').tobytes()
