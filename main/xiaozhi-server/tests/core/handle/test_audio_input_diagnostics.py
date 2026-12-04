import json
import queue
import struct
from types import SimpleNamespace

from core.utils.audio_input import enqueue_audio, audio_input_snapshot


def test_diagnostics_distinguish_received_pcm_from_disabled_capture_without_retaining_audio():
    conn = SimpleNamespace(audio_capture_ready=False, client_listen_mode='realtime',
                           client_is_speaking=False, asr_audio_queue=queue.Queue())
    pcm = struct.pack('<hhhh', -32768, 32767, -100, 100)
    enqueue_audio(conn, pcm)
    state = audio_input_snapshot(conn)
    assert state['frames'] == 1 and state['pcmBytes'] == len(pcm)
    assert state['rms'] > 0 and state['peak'] == 32768
    assert state['captureReady'] is False and state['queuedFrames'] == 0
    assert state['lastPacketAgeMs'] is not None
    assert all(not isinstance(value, (bytes, bytearray, memoryview)) for value in conn.audio_input_stats.values())
    assert 'lastPacket' not in state and 'pcm' not in state
    assert json.loads(json.dumps(state)) == state


def test_snapshot_does_not_invent_received_input_for_an_uninitialized_connection():
    state = audio_input_snapshot(SimpleNamespace())
    assert state['frames'] == state['pcmBytes'] == state['voiceFrames'] == 0
    assert state['lastPacketAgeMs'] is None


def test_snapshot_exposes_bounded_endpoint_progress_without_audio_content():
    state = audio_input_snapshot(SimpleNamespace(client_have_voice=True,
        client_voice_stop=False, vad_silence_samples=3200, asr_audio=[b'\0'*1920]*3,
        audio_input_generation=7, _vad_capture_generation=7))
    assert state['activeSpeech'] and not state['endpoint']
    assert state['trailingSilenceMs'] == 200 and state['bufferedAudioMs'] == 180
    assert state['captureGeneration'] == state['vadGeneration'] == 7
    assert all(not isinstance(value, (bytes, bytearray, list)) for value in state.values())


def test_listening_capture_can_still_have_pending_recognition_or_routing():
    pending=object()
    conn=SimpleNamespace(client_is_speaking=False,client_have_voice=False,
        recognition_dispatcher=SimpleNamespace(active=SimpleNamespace(done=lambda:False),pending=[pending]),
        recognized_turn_dispatcher=SimpleNamespace(active=SimpleNamespace(done=lambda:True),pending=[pending,pending]))
    state=audio_input_snapshot(conn)
    assert not state['speaking'] and not state['activeSpeech']
    assert state['recognitionActive'] and state['recognitionPending']==1
    assert not state['routingActive'] and state['routingPending']==2
    assert pending in conn.recognition_dispatcher.pending
    empty=audio_input_snapshot(SimpleNamespace())
    assert not any(empty[k] for k in ['recognitionActive','recognitionPending','routingActive','routingPending'])
