from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import json

import pytest

from core.providers.asr.base import ASRProviderBase
from core.utils.speech_input import playback_pause_candidate, remember_playback
from core.utils.stop_recognizer import pause_candidate, confirmed_stop


def connection():
    return SimpleNamespace(interruption_mode='asr', client_is_speaking=True,
        sentence_id='story', session_id='test', audio_input_generation=1,
        voiceprint_provider=None, websocket=SimpleNamespace(send=AsyncMock()), logger=MagicMock())


@pytest.mark.parametrize('text', ['顶一下', '提一下', '听一下', '请先听一下吧', '暂停', '停止'])
def test_pause_alias_is_reversible_playback_only(text):
    conn = connection()
    assert playback_pause_candidate(conn, text)
    conn.client_is_speaking = False
    assert not playback_pause_candidate(conn, text)
    conn.client_is_speaking = True
    conn.interruption_mode = 'vad'
    assert not playback_pause_candidate(conn, text)


@pytest.mark.parametrize('text', ['不要听一下', '他说顶一下', '“顶一下”', '提一下音量',
    '顶一下，现在音量是多少', '关机', '打开摄像头', {'content':'顶一下', 'event':'Music'}])
def test_pause_does_not_rewrite_narratives_negations_quotes_or_hardware_commands(text):
    assert not playback_pause_candidate(connection(), text)


def test_ai_playing_the_same_phrase_cannot_pause_itself():
    conn = connection()
    remember_playback(conn, '小猫说，我们先听一下海浪的声音。')
    assert not playback_pause_candidate(conn, '听一下')


@pytest.mark.parametrize('new_reply', [False, True])
@pytest.mark.asyncio
async def test_ambiguous_pause_never_reaches_model_hardware_or_child_history(new_reply):
    conn = connection()
    result = {'content':'顶一下', 'event':'Speech', 'language':'zh'}
    provider = SimpleNamespace()
    async def recognize(*args):
        if new_reply:
            conn.sentence_id = 'new-reply'
        return result, None
    provider.speech_to_text_wrapper = recognize
    with patch('core.handle.abortHandle.handleAbortMessage', new_callable=AsyncMock) as abort, \
         patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as record:
        await ASRProviderBase.handle_voice_stop(provider, conn, [b'\0' * 6400])
        assert abort.await_count == (0 if new_reply else 1)
        chat.assert_not_awaited(); record.assert_not_called()
    assert result['content'] == '顶一下'
    if not new_reply:
        message = json.loads(conn.websocket.send.call_args.args[0])
        assert message['text'] == '暂停播报，正在聆听'


def test_cpu_candidate_is_not_a_confirmed_stop_or_a_fabricated_transcript():
    words = {'text':'顶 一下', 'result':[{'word':'顶','conf':.95}, {'word':'一下','conf':.95}]}
    assert confirmed_stop(words) is None
    result = pause_candidate(words)
    assert result['content'] == '顶一下' and result['source'] == 'LOCAL_PAUSE_CANDIDATE'
    words['result'][0]['conf'] = .79
    assert pause_candidate(words) is None
