import asyncio
import json
import threading
from types import SimpleNamespace
from types import MethodType
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.handle.textHandler.listenMessageHandler import ListenTextMessageHandler
from core.utils.speech_input import remember_playback
from core.utils.audio_input import AudioInputUtterance, detach_utterance


class PendingASR(ASRProviderBase):
    interface_type = InterfaceType.LOCAL

    def __init__(self):
        self.calls = []
        self.entered, self.release = asyncio.Event(), asyncio.Event()

    async def speech_to_text(self, *args, **kwargs):
        return '', None

    async def handle_voice_stop(self, conn, audio):
        self.calls.append(b''.join(audio))
        if len(self.calls) == 1:
            self.entered.set()
            await self.release.wait()


@pytest.mark.asyncio
@pytest.mark.parametrize('early_stop', [False, True])
async def test_weak_correction_after_preview_is_decoded_from_final_full_audio(early_stop):
    asr = PendingASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=({'content': '别打开摄像头', 'language': 'zh'}, None))
    asr.enrich_lookup = AsyncMock()
    conn = SimpleNamespace(audio_input_generation=4, voiceprint_provider=None, session_id='test',
        sentence_id='current', client_is_speaking=False, interruption_mode='asr', logger=MagicMock())
    utterance = AudioInputUtterance([b'\1\0' * 6400], preview={'content': '打开摄像头'},
        preview_bytes=6400, generation=4)
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report'):
        await ASRProviderBase.handle_voice_stop(asr, conn, utterance,
            confirmed_stop={'content': '停一下'} if early_stop else None)
    asr.speech_to_text_wrapper.assert_awaited_once()
    asr.enrich_lookup.assert_not_awaited()
    assert json.loads(chat.call_args.args[1])['content'] == '别打开摄像头'


@pytest.mark.asyncio
@pytest.mark.parametrize('superseded', [False, True])
async def test_english_diagnostics_stay_local_and_cannot_revive_an_old_capture(superseded):
    asr=PendingASR()
    transcript={'content':'看。','language':'zh','englishCandidate':{'word':'cat','confidence':.9},
        '_englishLookupDiagnostic':{'scope':'short','status':'CANDIDATE','word':'cat','confidence':.9}}
    asr.speech_to_text_wrapper=AsyncMock(return_value=(transcript,None))
    conn=SimpleNamespace(audio_input_generation=4,voiceprint_provider=None,session_id='test',
        sentence_id='current',client_is_speaking=False,interruption_mode='asr',logger=MagicMock())
    async def trace(*args):
        if superseded:conn.audio_input_generation+=1
    with patch('core.providers.asr.base.learning_trace.record',new=AsyncMock(side_effect=trace)) as record, \
         patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await ASRProviderBase.handle_voice_stop(asr,conn,detach_utterance(conn,[b'\0'*32000]))
    assert record.await_args_list[0].args[4]=='ENGLISH_ACOUSTIC'
    assert record.await_count == (1 if superseded else 2)
    if not superseded:
        assert record.await_args_list[1].args[4]=='ASR_DECISION'
        assert record.await_args_list[1].args[5]['asrDecision']['action']=='ACCEPT'
    if superseded:
        chat.assert_not_awaited();report.assert_not_called()
    else:
        actual=json.loads(chat.call_args.args[1])
        assert actual['content']=='看。' and actual['englishCandidate']['word']=='cat'
        assert '_englishLookupDiagnostic' not in actual
        assert '_englishLookupDiagnostic' not in report.call_args.args[1]
    assert '_englishLookupDiagnostic' in transcript  # no mutation of a shared preview


@pytest.mark.asyncio
@pytest.mark.parametrize('protected, speaker_fails', [(False, False), (False, True), (True, False)])
async def test_stable_preview_is_reused_without_duplicate_asr_when_voiceprint_is_enabled(protected, speaker_fails):
    asr = PendingASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=('多余的重新识别', None))
    asr.enrich_lookup = AsyncMock(side_effect=lambda pcm,transcript:transcript)
    speaker = SimpleNamespace(identify_speaker=AsyncMock(return_value='测试说话人'))
    if speaker_fails:
        speaker.identify_speaker.side_effect = RuntimeError('voiceprint unavailable')
    conn = SimpleNamespace(audio_input_generation=4, voiceprint_provider=speaker,
        monitor_protected=protected, session_id='test', sentence_id='current',
        client_is_speaking=False, interruption_mode='asr', logger=MagicMock())
    utterance = AudioInputUtterance([b'\0' * 6400],
        preview={'content': '现在的音量是多少', 'language': 'zh'}, generation=4, preview_bytes=6400)
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await ASRProviderBase.handle_voice_stop(asr, conn, utterance)
    asr.speech_to_text_wrapper.assert_not_awaited()
    asr.enrich_lookup.assert_awaited_once_with(b'\0'*6400,utterance.preview)
    assert speaker.identify_speaker.await_count == (0 if protected else 1)
    assert chat.await_count == 1 and report.call_count == 1
    actual = json.loads(chat.await_args.args[1])
    assert actual['content'] == '现在的音量是多少'
    assert actual.get('speaker') == (None if protected or speaker_fails else '测试说话人')


@pytest.mark.asyncio
async def test_detached_old_utterance_is_rejected_even_if_asr_starts_after_new_capture():
    asr=PendingASR()
    asr.speech_to_text_wrapper=AsyncMock(return_value=('旧录音',None))
    conn=SimpleNamespace(audio_input_generation=4,voiceprint_provider=None,session_id='test',
        sentence_id='old',client_is_speaking=False,interruption_mode='asr',logger=MagicMock())
    utterance=detach_utterance(conn,[b'\0'*6400])
    conn.audio_input_generation+=1
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await ASRProviderBase.handle_voice_stop(asr,conn,utterance)
    asr.speech_to_text_wrapper.assert_not_awaited();chat.assert_not_awaited();report.assert_not_called()


@pytest.mark.asyncio
async def test_vad_and_listen_stop_cannot_submit_the_same_buffer_twice():
    asr = PendingASR()
    conn = SimpleNamespace(asr=asr, asr_audio=[b'\x01\x00' * 3200],
        client_listen_mode='realtime', client_have_voice=True, client_voice_stop=True,
        logger=MagicMock())
    def reset():
        conn.asr_audio.clear()
        conn.client_have_voice = conn.client_voice_stop = False
    conn.reset_audio_states = reset
    task = asyncio.create_task(asr.receive_audio(conn, b'\0' * 1920, False))
    try:
        await asyncio.wait_for(asr.entered.wait(), 1)
        await ListenTextMessageHandler().handle(conn, {'state':'stop'})
        assert len(asr.calls) == 1
        conn.asr_audio.append(b'new-command-prefix')
    finally:
        asr.release.set()
        await task
    assert conn.asr_audio == [b'new-command-prefix']


@pytest.mark.asyncio
@pytest.mark.parametrize('new_capture, closed', [(False,False),(True,False),(False,True)])
async def test_completed_recognition_cannot_cross_a_new_capture_boundary(new_capture, closed):
    asr = PendingASR()
    entered, release = asyncio.Event(), asyncio.Event()
    async def recognize(*args):
        entered.set()
        await release.wait()
        return '一加一等于几？', None
    asr.speech_to_text_wrapper = recognize
    conn = SimpleNamespace(audio_input_generation=4, voiceprint_provider=None,
        session_id='test', client_is_speaking=False, interruption_mode='asr',
        logger=MagicMock(),stop_event=threading.Event())
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report'):
        task = asyncio.create_task(ASRProviderBase.handle_voice_stop(asr, conn, [b'\0' * 6400]))
        await asyncio.wait_for(entered.wait(), 1)
        if new_capture:
            conn.audio_input_generation += 1
        if closed:
            conn.stop_event.set()
        release.set()
        await task
    assert chat.await_count == (0 if new_capture or closed else 1)


@pytest.mark.asyncio
async def test_story_finishing_during_recognition_cannot_leak_echo_into_user_history():
    asr=PendingASR()
    story='小兔子沿着森林里的小路慢慢往家走。'
    conn=SimpleNamespace(audio_input_generation=4,voiceprint_provider=None,
        session_id='test',sentence_id='story',client_is_speaking=True,
        interruption_mode='asr',logger=MagicMock())
    remember_playback(conn,story)
    async def recognize(*args):
        # The TTS sender finishes while the local recognizer is working.
        conn.client_is_speaking=False
        conn.sentence_id='next'
        return {'content':story,'language':'zh'},None
    asr.speech_to_text_wrapper=recognize
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await ASRProviderBase.handle_voice_stop(asr,conn,[b'\0'*6400])
    chat.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.asyncio
async def test_story_reference_is_taken_at_first_voice_not_after_endpoint_silence():
    asr=PendingASR()
    asr.handle_voice_stop=MethodType(ASRProviderBase.handle_voice_stop,asr)
    story='小兔子沿着森林里的小路慢慢往家走。'
    asr.speech_to_text_wrapper=AsyncMock(return_value=({'content':story,'language':'zh'},None))
    conn=SimpleNamespace(asr=asr,asr_audio=[],audio_input_generation=4,
        voiceprint_provider=None,session_id='test',sentence_id='story',client_is_speaking=True,
        client_listen_mode='realtime',client_voice_stop=False,client_have_voice=True,
        interruption_mode='asr',logger=MagicMock())
    remember_playback(conn,story)
    def reset():
        conn.asr_audio.clear()
        conn.asr_playback_snapshot=None
        conn.client_have_voice=conn.client_voice_stop=False
    conn.reset_audio_states=reset
    await asr.receive_audio(conn,b'\0'*6400,True)
    conn.client_is_speaking=False
    conn.playback_stopped_at=0  # endpoint occurs well after the audible tail
    conn.client_voice_stop=True
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.receive_audio(conn,b'\0'*1920,False)
    chat.assert_not_awaited()
    report.assert_not_called()
