import queue
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.handle.helloHandle import handleHelloMessage
from core.handle.receiveAudioHandle import handleAudioMessage
from core.handle.textHandler.listenMessageHandler import ListenTextMessageHandler
from core.utils.audio_input import AudioInputFrame, enqueue_audio
from core.utils.speech_input import remember_playback


@pytest.mark.asyncio
@pytest.mark.parametrize('quiet_bytes,contains_playback',[(32000,True),(64000,False)])
async def test_delayed_vad_keeps_only_playback_actually_in_retained_pcm(quiet_bytes,contains_playback):
    from core.providers.asr.base import ASRProviderBase
    from core.providers.asr.dto.dto import InterfaceType
    from core.utils.audio_input import detach_utterance
    from core.utils.speech_input import capture_playback
    from core.utils.speech_decision import decide_input
    class BufferedASR(ASRProviderBase):
        interface_type=InterfaceType.LOCAL
        async def speech_to_text(self,*args,**kwargs):raise AssertionError('No endpoint in this capture')
    conn=SimpleNamespace(audio_input_generation=1,asr_audio=[],asr=BufferedASR(),client_aec=False,
        client_is_speaking=True,sentence_id='native',interruption_mode='asr',client_listen_mode='realtime',
        client_have_voice=False,client_voice_stop=False,last_is_voice=False,logger=MagicMock(),
        education_mode={'kind':'dictionary','query':'apple'},education_playback_word='apple',education_playback_sentence='native',
        vad=SimpleNamespace(is_vad=MagicMock(return_value=False)))
    played=b'\1\0'*8000;quiet=bytes(quiet_bytes);onset=b'\2\0'*1600
    remember_playback(conn,'apple')
    with patch('core.handle.receiveAudioHandle.no_voice_close_connect',new_callable=AsyncMock):
        await handleAudioMessage(conn,AudioInputFrame(played,1,capture_playback(conn)))
        conn.client_is_speaking=False
        await handleAudioMessage(conn,AudioInputFrame(quiet,1,capture_playback(conn)))
        conn.vad.is_vad.return_value=True
        await handleAudioMessage(conn,AudioInputFrame(onset,1,capture_playback(conn)))
    captured=detach_utterance(conn,list(conn.asr_audio))
    assert captured.playback.client_is_speaking is False
    assert bool(captured.playback.preroll_playback_reference) is contains_playback
    assert (played in b''.join(captured)) is contains_playback
    assert b''.join(captured).endswith(onset) and not conn.client_is_speaking
    echo={'content':'Ae.','event':'Speech','language':'en','englishUncertain':True}
    assert (decide_input(echo,captured.playback).action=='IGNORE') is contains_playback
    verified={'content':'apple','event':'Speech','language':'en','englishCandidate':{'word':'apple','verification':{'status':'MATCH'}}}
    assert decide_input(verified,captured.playback).action=='ACCEPT'


def test_short_endpoint_history_cannot_reintroduce_a_discarded_loudspeaker_frame():
    from core.utils.audio_input import preroll_playback_reference
    from core.utils.speech_input import capture_playback
    conn=SimpleNamespace(audio_input_generation=1,asr_audio=[],client_is_speaking=True)
    snapshot=capture_playback(conn)
    preroll_playback_reference(conn,AudioInputFrame(bytes(3200),1,snapshot))
    conn.client_is_speaking=False
    preroll_playback_reference(conn,AudioInputFrame(bytes(32000),1,capture_playback(conn)))
    conn.asr_endpoint_preroll=bytes(3200)
    assert preroll_playback_reference(conn,AudioInputFrame(bytes(16000),1,capture_playback(conn))) is None
    conn.audio_input_generation=2
    assert preroll_playback_reference(conn,AudioInputFrame(bytes(3200),2,capture_playback(conn))) is None
    assert conn.asr_preroll_playback is None


@pytest.mark.asyncio
@pytest.mark.parametrize('flags', [{'enable_greeting': False},
    {'enable_greeting': True, 'monitor_protected': True},
    {'enable_greeting': True, 'monitor_protected': False}, {}])
async def test_silent_wake_does_not_block_capture_ack_on_pet_or_monitor_policy(flags):
    conn = SimpleNamespace(config={**flags, 'wakeup_words': ['元仔在吗']},
        logger=MagicMock(), reset_audio_states=MagicMock(), websocket=SimpleNamespace(send=AsyncMock()))
    with patch('core.handle.petHandle.prepare_pet_turn', new_callable=AsyncMock) as pet, \
         patch('core.handle.textHandler.listenMessageHandler.prepare_monitor_turn', new_callable=AsyncMock) as monitor, \
         patch('core.handle.textHandler.listenMessageHandler.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.handle.textHandler.listenMessageHandler.learning_trace.record', new_callable=AsyncMock) as trace:
        await asyncio.wait_for(ListenTextMessageHandler().handle(conn,
            {'state': 'detect', 'mode': 'realtime', 'text': '元仔在吗'}), .1)
    assert conn.audio_capture_ready and conn.realtime_capture_started
    assert conn.monitor_assistant_name == '元仔'
    trace.assert_awaited_once()
    pet.assert_not_awaited(); monitor.assert_not_awaited(); chat.assert_not_awaited()


@pytest.mark.asyncio
async def test_silent_wake_setting_does_not_skip_policy_for_a_real_question():
    conn = SimpleNamespace(config={'enable_greeting': False, 'wakeup_words': ['元仔在吗']},
        logger=MagicMock(), reset_audio_states=MagicMock())
    with patch('core.handle.petHandle.prepare_pet_turn', new_callable=AsyncMock, return_value={'protected': True}) as pet, \
         patch('core.handle.textHandler.listenMessageHandler.startToChat', new_callable=AsyncMock) as chat:
        await ListenTextMessageHandler().handle(conn,
            {'state': 'detect', 'mode': 'realtime', 'text': '今天想学什么'})
    pet.assert_awaited_once_with(conn, '今天想学什么')
    chat.assert_awaited_once()


@pytest.mark.asyncio
async def test_silent_wake_starts_guardian_policy_in_background_without_tts_or_capture_block():
    release = asyncio.Event()
    async def waiting(*args, **kwargs):
        await release.wait()
        return {'protected': True, 'record': False, 'silent': True}
    conn = SimpleNamespace(read_config_from_api=True,
        config={'monitor_protected': True, 'wakeup_words': ['元仔在吗']},
        logger=MagicMock(), reset_audio_states=MagicMock())
    with patch('core.handle.textHandler.listenMessageHandler.prepare_monitor_turn',
               new_callable=AsyncMock, side_effect=waiting) as monitor, \
         patch('core.handle.textHandler.listenMessageHandler.startToChat',new_callable=AsyncMock) as chat:
        await asyncio.wait_for(ListenTextMessageHandler().handle(conn,
            {'state':'detect','mode':'realtime','text':'元仔在吗'}),.1)
        assert conn.audio_capture_ready and conn.realtime_capture_started
        await asyncio.sleep(0)
        monitor.assert_awaited_once_with(conn,'元仔在吗',source='WAKE')
        assert not conn.monitor_wake_task.done()
        chat.assert_not_awaited()
        release.set()
        await conn.monitor_wake_task


@pytest.mark.asyncio
async def test_asr_duplex_wake_cache_is_discarded_but_new_question_is_not():
    conn = SimpleNamespace(welcome_msg={}, logger=MagicMock(), websocket=SimpleNamespace(send=AsyncMock()),
        asr_audio_queue=queue.Queue(), audio_input_generation=0, asr_audio=[b'wake-prefix'],
        client_listen_mode='auto', config={'wakeup_words':['元仔在吗']})
    conn.reset_audio_states = MagicMock(side_effect=conn.asr_audio.clear)
    await handleHelloMessage(conn, {'features':{'voice_interrupt':'asr'}})
    enqueue_audio(conn, b'cached-wake-word')
    assert conn.asr_audio_queue.empty()
    with patch('core.handle.textHandler.listenMessageHandler.prepare_monitor_turn', new_callable=AsyncMock, return_value={'protected':True}), \
         patch('core.handle.textHandler.listenMessageHandler.startToChat', new_callable=AsyncMock):
        await ListenTextMessageHandler().handle(conn, {'state':'detect','mode':'realtime','text':'元仔在吗'})
    enqueue_audio(conn, b'first-syllable-of-question')
    current = conn.asr_audio_queue.get_nowait()
    assert current.pcm == b'first-syllable-of-question'
    conn.asr_audio.append(current.pcm)
    await ListenTextMessageHandler().handle(conn, {'state':'start','mode':'realtime'})
    assert conn.audio_input_generation == current.generation
    assert conn.first_wake_audio_epoch == (current.generation, 0)
    assert conn.asr_audio == [current.pcm]


@pytest.mark.asyncio
async def test_pulled_old_frame_is_ignored_after_boundary_and_current_frame_survives():
    conn = SimpleNamespace(audio_input_generation=2, client_aec=False, client_is_speaking=False,
        client_listen_mode='realtime', vad=SimpleNamespace(is_vad=MagicMock(return_value=False)),
        asr=SimpleNamespace(receive_audio=AsyncMock()))
    with patch('core.handle.receiveAudioHandle.no_voice_close_connect', new_callable=AsyncMock):
        await handleAudioMessage(conn, AudioInputFrame(b'old-wake-cache',1))
        conn.vad.is_vad.assert_not_called()
        await handleAudioMessage(conn, AudioInputFrame(b'new-command',2))
    conn.vad.is_vad.assert_called_once_with(conn,b'new-command')
    conn.asr.receive_audio.assert_awaited_once_with(conn,b'new-command',False)


@pytest.mark.asyncio
async def test_queued_recording_keeps_ingress_playback_reference_after_sender_changes():
    conn = SimpleNamespace(audio_input_generation=2, asr_audio_queue=queue.Queue(),
        client_aec=False, client_is_speaking=True, sentence_id='old-story', interruption_mode='asr',
        client_listen_mode='realtime', vad=SimpleNamespace(is_vad=MagicMock(return_value=True)),
        asr=SimpleNamespace(receive_audio=AsyncMock()))
    remember_playback(conn, '小兔子沿着森林小路回家。')
    enqueue_audio(conn, b'recorded-over-old-story')
    frame = conn.asr_audio_queue.get_nowait()
    conn.client_is_speaking=False;conn.sentence_id='new-reply'
    remember_playback(conn, '新的回复。')
    with patch('core.handle.receiveAudioHandle.no_voice_close_connect',new_callable=AsyncMock):
        await handleAudioMessage(conn, frame)
    snapshot = getattr(conn, 'asr_playback_snapshot', None)
    assert snapshot is not None and snapshot.sentence_id == 'old-story'
    assert snapshot.playback_echo_current_text == '小兔子沿着森林小路回家。'


@pytest.mark.asyncio
async def test_continuing_story_reference_grows_only_from_received_audio_frames():
    conn = SimpleNamespace(audio_input_generation=2,asr_audio_queue=queue.Queue(),
        client_aec=False,client_is_speaking=True,sentence_id='story',interruption_mode='asr',
        client_listen_mode='realtime',vad=SimpleNamespace(is_vad=MagicMock(return_value=True)),
        asr=SimpleNamespace(receive_audio=AsyncMock()))
    remember_playback(conn,'故事的开头。');enqueue_audio(conn,b'first')
    remember_playback(conn,'接下来小兔子来到了海边。');enqueue_audio(conn,b'second')
    remember_playback(conn,'这句在录音入队之后才发送，不能用于判断旧录音。')
    with patch('core.handle.receiveAudioHandle.no_voice_close_connect',new_callable=AsyncMock):
        await handleAudioMessage(conn,conn.asr_audio_queue.get_nowait())
        await handleAudioMessage(conn,conn.asr_audio_queue.get_nowait())
    assert conn.asr_playback_snapshot.playback_echo_current_text=='故事的开头。接下来小兔子来到了海边。'
