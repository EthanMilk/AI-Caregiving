import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.utils.fast_stop import explicit_stop, probe_short_stop, confirmed_stop_result
from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils.speech_input import remember_playback


def connection(result='停一下。'):
    return SimpleNamespace(
        asr=SimpleNamespace(recognize_stop_probe=AsyncMock(return_value=result)),
        client_is_speaking=True, client_abort=False, interruption_mode='asr',
        client_listen_mode='realtime', client_have_voice=True, client_voice_stop=False,
        vad_silence_samples=5632, last_is_voice=False, asr_audio=[b'\x01\0' * 8000],
        audio_input_generation=2, asr_utterance_generation=5, sentence_id='story',
        session_id='test', stop_event=threading.Event(), logger=MagicMock())


async def finish(conn):
    if getattr(conn, 'short_stop_probe', None) and conn.short_stop_probe.task:
        await conn.short_stop_probe.task


@pytest.mark.parametrize('text', ['停一下。', '你先停一下', '请先停止播报吧', {'content':'别讲了！'}])
def test_explicit_stop_accepts_only_complete_requests(text):
    assert explicit_stop(text)


@pytest.mark.parametrize('text', ['停', '“停一下”', '他说停一下', '停一下现在音量是多少',
    '不停地讲下去', '不要停下来', '暂停记录', '把音量调到七十', None])
def test_partial_negated_quoted_and_non_stop_commands_never_trigger(text):
    assert not explicit_stop(text)


@pytest.mark.asyncio
async def test_early_stop_keeps_the_complete_buffer_and_runs_only_once():
    conn = connection()
    audio = list(conn.asr_audio)
    with patch('core.utils.fast_stop.handleAbortMessage', new_callable=AsyncMock) as abort:
        probe_short_stop(conn, False)
        await finish(conn)
        abort.assert_awaited_once_with(conn)
        for _ in range(4):
            probe_short_stop(conn, False)
        await finish(conn)
    assert conn.asr_audio == audio and not conn.client_voice_stop
    assert conn.asr.recognize_stop_probe.await_count == 1
    assert confirmed_stop_result(conn) == '停一下。'
    probe_short_stop(conn, True)
    assert confirmed_stop_result(conn) is None


@pytest.mark.asyncio
async def test_an_earlier_echo_probe_does_not_consume_a_later_real_stop():
    conn=connection(None)
    conn.asr.recognize_stop_probe.side_effect=[None,'停一下']
    original=list(conn.asr_audio)
    with patch('core.utils.fast_stop.handleAbortMessage',new_callable=AsyncMock) as abort:
        probe_short_stop(conn,False)
        await finish(conn)
        abort.assert_not_awaited()
        probe_short_stop(conn,True)
        probe_short_stop(conn,False)
        await finish(conn)
        abort.assert_awaited_once()
    assert conn.asr.recognize_stop_probe.await_count==2 and conn.asr_audio==original
    assert confirmed_stop_result(conn)=='停一下'


@pytest.mark.asyncio
async def test_rearming_has_a_strict_budget_and_silence_alone_cannot_retry():
    conn=connection(None)
    for _ in range(6):
        probe_short_stop(conn,True)
        probe_short_stop(conn,False)
        await finish(conn)
        probe_short_stop(conn,False)
        await finish(conn)
    assert conn.asr.recognize_stop_probe.await_count==3


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['speech', 'capture', 'utterance', 'reply', 'close'])
async def test_late_probe_cannot_cancel_new_speech_capture_or_reply(change):
    conn, entered, release = connection(), asyncio.Event(), asyncio.Event()
    async def recognize(*_):
        entered.set()
        await release.wait()
        return '停一下'
    conn.asr.recognize_stop_probe.side_effect = recognize
    with patch('core.utils.fast_stop.handleAbortMessage', new_callable=AsyncMock) as abort:
        probe_short_stop(conn, False)
        await entered.wait()
        if change == 'speech':
            probe_short_stop(conn, True)
        elif change == 'capture':
            conn.audio_input_generation += 1
        elif change == 'utterance':
            conn.asr_utterance_generation += 1
        elif change == 'reply':
            conn.sentence_id = 'new'
        else:
            conn.stop_event.set()
        release.set()
        await finish(conn)
        abort.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('result,echo', [('现在的音量', False), (None, False),
    ({'content':'停一下', 'event':'Music'}, False), ('停一下', True)])
async def test_echo_noise_non_stop_or_busy_model_leaves_normal_endpointing_untouched(result, echo):
    conn = connection(result)
    if echo:
        remember_playback(conn, '小兔子说，停一下，等等我。')
    with patch('core.utils.fast_stop.handleAbortMessage', new_callable=AsyncMock) as abort:
        probe_short_stop(conn, False)
        await finish(conn)
        abort.assert_not_awaited()
    assert conn.asr_audio and not conn.client_voice_stop


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['short_pause', 'long_audio', 'manual', 'vad', 'not_playing', 'ended'])
async def test_no_probe_for_unsafe_or_unnecessary_paths(change):
    conn = connection()
    if change == 'short_pause':
        conn.vad_silence_samples = 5120
    elif change == 'long_audio':
        conn.asr_audio *= 11
    elif change == 'manual':
        conn.client_listen_mode = 'manual'
    elif change == 'vad':
        conn.interruption_mode = 'vad'
    elif change == 'not_playing':
        conn.client_is_speaking = False
    else:
        conn.client_voice_stop = True
    probe_short_stop(conn, False)
    await finish(conn)
    conn.asr.recognize_stop_probe.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('decoded,should_pause', [('停止播报', True), ('不要停止播报', False)])
async def test_preroll_and_quiet_negation_are_kept_in_a_four_second_stop_probe(decoded, should_pause):
    conn = connection(decoded)
    # The leading context is still supplied verbatim; no slicing to manufacture
    # a short command by dropping its negation or its first syllable.
    conn.asr_audio = [b'\x01\x00' * 32000, b'\x02\x00' * 32000]
    complete = b''.join(conn.asr_audio)
    with patch('core.utils.fast_stop.handleAbortMessage', new_callable=AsyncMock) as abort:
        probe_short_stop(conn, False)
        await finish(conn)
        assert abort.await_count == int(should_pause)
    conn.asr.recognize_stop_probe.assert_awaited_once_with(complete, conn.session_id)
    assert b''.join(conn.asr_audio) == complete


class FinalASR(ASRProviderBase):
    interface_type = InterfaceType.LOCAL
    language = 'zh'
    async def speech_to_text(self,*args,**kwargs):
        return '',None


@pytest.mark.asyncio
@pytest.mark.parametrize('continued', [False, True])
async def test_early_stop_only_pauses_and_complete_final_audio_is_always_decoded(continued):
    conn=connection()
    asr=FinalASR()
    asr.recognize_stop_probe=conn.asr.recognize_stop_probe
    asr.speech_to_text_wrapper=AsyncMock(return_value=('现在音量是多少',None))
    conn.asr, conn.voiceprint_provider = asr, None
    def reset():
        conn.asr_utterance_generation += 1
        conn.asr_audio.clear()
        conn.client_voice_stop=conn.client_have_voice=False
    conn.reset_audio_states=reset
    with patch('core.utils.fast_stop.handleAbortMessage',new_callable=AsyncMock):
        probe_short_stop(conn,False)
        await finish(conn)
    if continued:
        probe_short_stop(conn,True)
    conn.client_voice_stop=True
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report'):
        await asr.receive_audio(conn,b'\0'*1920,False)
    assert asr.speech_to_text_wrapper.await_count == 1
    assert '现在音量是多少' in chat.call_args.args[1]
    assert confirmed_stop_result(conn) is None
