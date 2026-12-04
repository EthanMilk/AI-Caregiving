from collections import deque
from types import MethodType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.connection import ConnectionHandler
from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils.audio_input import begin_capture, endpoint_quiet_preroll


def connection():
    conn = SimpleNamespace(asr_audio=[], client_audio_buffer=bytearray(),
        client_voice_window=deque(), client_have_voice=False, client_voice_stop=False,
        client_listen_mode='realtime', interruption_mode='asr', client_abort=False,
        client_is_speaking=True, sentence_id='story', logger=MagicMock(),
        vad_silence_samples=0, last_is_voice=False)
    conn.reset_audio_states = MethodType(ConnectionHandler.reset_audio_states, conn)
    asr = SimpleNamespace(interface_type=InterfaceType.LOCAL, dispatch_voice_stop=AsyncMock())
    conn.asr = asr
    return conn, asr


@pytest.mark.asyncio
async def test_endpoint_preserves_weak_prefix_for_the_next_whole_recording_only():
    conn, asr = connection()
    old_voice = b'\x21\x00' * 3200
    weak_prefix = b'\x13\x00' * 16000
    conn.asr_audio = [old_voice, weak_prefix[:-1920]]
    conn.client_have_voice = conn.client_voice_stop = True
    conn.vad_silence_samples = 16000
    await ASRProviderBase.receive_audio(asr, conn, weak_prefix[-1920:], False)
    assert b''.join(asr.dispatch_voice_stop.call_args.args[1]) == old_voice + weak_prefix
    assert conn.asr_audio == []  # listen.stop cannot resubmit the prior utterance.
    assert conn.asr_endpoint_preroll == weak_prefix
    following = b'\x34\x00' * 3200
    conn.client_have_voice = conn.client_voice_stop = True
    conn.vad_silence_samples = 0
    await ASRProviderBase.receive_audio(asr, conn, following, True)
    assert b''.join(asr.dispatch_voice_stop.call_args.args[1]) == weak_prefix + following
    assert asr.dispatch_voice_stop.await_count == 2
    assert conn.asr_endpoint_preroll == b''


@pytest.mark.asyncio
async def test_new_quiet_history_expires_old_endpoint_audio_before_fresh_speech():
    conn, asr = connection()
    conn.asr_endpoint_preroll = b'\x13\x00' * 16000
    quiet = b'\x02\x00' * 32000
    conn.asr_audio = [quiet]
    conn.client_have_voice = conn.client_voice_stop = True
    word = b'\x34\x00' * 3200
    await ASRProviderBase.receive_audio(asr, conn, word, True)
    assert b''.join(asr.dispatch_voice_stop.call_args.args[1]) == quiet + word


@pytest.mark.parametrize('changes', [
    {'client_listen_mode': 'auto'}, {'client_listen_mode': 'manual'},
    {'interruption_mode': 'vad'}, {'client_abort': True},
])
def test_discontinuous_or_other_capture_modes_never_carry_endpoint_audio(changes):
    conn, _ = connection()
    conn.vad_silence_samples = 16000
    for name, value in changes.items():
        setattr(conn, name, value)
    assert endpoint_quiet_preroll(conn, b'\x13\x00' * 48000) == b''


def test_endpoint_history_is_bounded_and_explicit_capture_boundary_discards_it():
    conn, _ = connection()
    conn.vad_silence_samples = 160000
    pcm = b'\x13\x00' * 48000
    conn.asr_endpoint_preroll = endpoint_quiet_preroll(conn, pcm)
    assert len(conn.asr_endpoint_preroll) == 64000
    begin_capture(conn)
    assert conn.asr_endpoint_preroll == b''
