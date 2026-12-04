from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils.audio_input import retain_pcm_preroll


class Recorder(ASRProviderBase):
    interface_type = InterfaceType.LOCAL

    async def speech_to_text(self, *args):
        return '', None


def connection(asr):
    return SimpleNamespace(asr=asr, asr_audio=[], client_listen_mode='realtime',
                           client_have_voice=False, client_voice_stop=False,
                           client_is_speaking=False, logger=MagicMock())


@pytest.mark.parametrize('packet_ms', [20, 60, 100])
@pytest.mark.asyncio
async def test_late_vad_confirmation_retains_the_beginning_of_a_spoken_command(packet_ms):
    asr = Recorder()
    conn = connection(asr)
    # The first 1.6s is audible but too weak to satisfy VAD yet. Its first
    # samples must still reach ASR once the stronger end of the command starts.
    prefix = b'\x12\x00' * (packet_ms * 16)
    for _ in range(1600 // packet_ms):
        await asr.receive_audio(conn, prefix, False)
    conn.client_have_voice = True
    await asr.receive_audio(conn, b'\x34\x00' * (packet_ms * 16), True)
    assert b''.join(conn.asr_audio).startswith(prefix)
    assert sum(map(len, conn.asr_audio)) >= (1600 // packet_ms + 1) * len(prefix)


@pytest.mark.parametrize('packet_bytes', [640, 1920, 8192])
def test_long_idle_keeps_a_strict_byte_bound_and_the_exact_latest_samples(packet_bytes):
    frames = []
    history = b''
    for index in range(140):
        frame = bytes([index % 128, 0]) * (packet_bytes // 2)
        history += frame
        frames = retain_pcm_preroll(frames + [frame])
        assert sum(map(len, frames)) <= 64000
    assert b''.join(frames) == history[-64000:]


@pytest.mark.asyncio
async def test_active_multiword_utterance_is_never_trimmed_to_the_onset_window():
    asr = Recorder()
    conn = connection(asr)
    conn.client_have_voice = True
    pcm = b'\x01\x00' * 16000
    for _ in range(5):
        await asr.receive_audio(conn, pcm, True)
    assert b''.join(conn.asr_audio) == pcm * 5
