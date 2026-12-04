from types import SimpleNamespace
import json
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from core.utils.speech_input import remember_playback, capture_playback, playback_backchannel, stale_native_listening_fragment
from core.utils.audio_input import AudioInputUtterance
from dataclasses import replace
from core.providers.asr.base import ASRProviderBase
from core.handle.receiveAudioHandle import startToChat
from core.handle import educationHandle as edu


def playing(**updates):
    values=dict(sentence_id='lookup',session_id='test',device_id='30:ed:a0:2b:76:d0',client_is_speaking=True,
                interruption_mode='asr',audio_input_generation=0,voiceprint_provider=None,
                logger=MagicMock(),need_bind=False,read_config_from_api=True,
                education_mode={'kind':'dictionary','query':'明'},executor=MagicMock())
    values.update(updates);conn=SimpleNamespace(**values)
    remember_playback(conn,'明读作míng，表示明亮、清楚。')
    return conn


@pytest.mark.parametrize('text',['嗯','嗯。','嗯嗯','呃。','哎。','诶','欸'])
def test_pure_hesitation_over_known_playback_is_not_a_new_request(text):
    conn=playing();assert playback_backchannel(capture_playback(conn),{'content':text})


@pytest.mark.parametrize('text',['二','是','不','好','明','星','停一下','关机','现在音量是多少','嗯，我有个问题','啊'])
def test_meaningful_short_answers_and_new_commands_are_preserved(text):
    assert not playback_backchannel(capture_playback(playing()),{'content':text})


def test_quiet_or_unreferenced_capture_cannot_be_reclassified_as_a_backchannel():
    conn=playing(client_is_speaking=False,playback_stopped_at=-100)
    quiet=capture_playback(conn);conn.client_is_speaking=True
    assert not playback_backchannel(quiet,'嗯')
    assert not playback_backchannel(SimpleNamespace(client_is_speaking=True,interruption_mode='asr'),'嗯')


@pytest.mark.parametrize('text',['Hey.','hi','Hello。','Okay.','OK','okay。'])
def test_a_native_letter_clip_cannot_turn_its_short_greeting_echo_into_a_new_request(text):
    native=playing(education_mode={'kind':'dictionary','query':'apple'},education_playback_word='apple',
        education_playback_sentence='lookup')
    reference=capture_playback(native)
    assert playback_backchannel(reference,{'content':text})
    # The same genuine greeting stays available in conversation and after
    # the device returns to listening; it is never rewritten into another word.
    assert not playback_backchannel(capture_playback(playing()),{'content':text})
    native.client_is_speaking=False;native.playback_stopped_at=-100
    native.device_listening_after_sentence='lookup'
    assert not playback_backchannel(capture_playback(native),{'content':text})


@pytest.mark.parametrize('text',['Hey，我有个问题','Okay，我有个问题','OK, stop playback','停止播报','不要停止播报','不','三'])
def test_native_demo_guard_preserves_commands_answers_and_complete_questions(text):
    native=playing(education_mode={'kind':'dictionary','query':'apple'},education_playback_word='apple',
        education_playback_sentence='lookup')
    if text=='不要停止播报':
        assert playback_backchannel(capture_playback(native),{'content':text})
    else:
        assert not playback_backchannel(capture_playback(native),{'content':text})


class Recognizer(ASRProviderBase):
    def __init__(self,text):
        self.speech_to_text_wrapper=AsyncMock(return_value=({'content':text,'language':'zh'},None))
        self.stop_ws_connection=MagicMock()
    async def speech_to_text(self,*args,**kwargs):return '',None


def native_handoff():
    conn=playing(client_is_speaking=False,sentence_id='previous',
        education_mode={'kind':'dictionary','query':'apple'})
    frozen=capture_playback(conn)
    conn.client_is_speaking=True;conn.sentence_id='new-demo'
    conn.education_playback_word='apple';conn.education_playback_sentence='new-demo'
    conn.education_playback_kind='spell'
    return conn,frozen


@pytest.mark.parametrize('text',['The world.','Good morning.','A sound.'])
def test_old_short_english_phrase_cannot_abort_a_later_dictionary_demo(text):
    conn,frozen=native_handoff()
    assert stale_native_listening_fragment(conn,{'content':text},frozen)
    assert not stale_native_listening_fragment(conn,{'content':text},capture_playback(conn))


@pytest.mark.parametrize('text',['world','I know','my answer','what now','the world?',
    'stop playback','please stop','listen again','do not stop','I have a question'])
def test_old_english_guard_keeps_commands_personal_speech_and_questions(text):
    conn,frozen=native_handoff()
    assert not stale_native_listening_fragment(conn,{'content':text},frozen)


def test_english_old_fragment_guard_preserves_verified_words_and_lesson_answers():
    conn,frozen=native_handoff()
    assert not stale_native_listening_fragment(conn,{'content':'hot dog','englishCandidate':{'word':'hot dog'}},frozen)
    conn.education_mode={'kind':'lesson','query':'apple'}
    assert not stale_native_listening_fragment(conn,{'content':'red apple'},frozen)


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['哎，同意。','The world.'])
async def test_delayed_preplay_fragment_cannot_abort_a_later_native_clip_or_enter_history(text):
    conn,frozen=native_handoff();asr=Recognizer(text)
    assert stale_native_listening_fragment(conn,{'content':text},frozen)
    utterance=AudioInputUtterance([b'\0'*6400],playback=frozen)
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.providers.asr.base.learning_trace.record',new_callable=AsyncMock) as trace:
        await asr.handle_voice_stop(conn,utterance)
    chat.assert_not_awaited();report.assert_not_called()
    assert any(call.args[4]=='IGNORED_PREVIOUS_LISTENING_FRAGMENT' for call in trace.await_args_list)
    assert conn.client_is_speaking and conn.sentence_id=='new-demo'
    assert frozen.client_is_speaking is False and frozen.sentence_id=='previous'


@pytest.mark.parametrize('text',['二','停一下','停止播报','不要停止播报','关机','待机','下一题',
    '听拼写','听拼读','我饿了','我生气','你是谁','为什么','同意','不同意','现在音量是多少',
    '我想听一个新的故事','apple'])
def test_native_handoff_guard_preserves_commands_answers_questions_and_meaningful_speech(text):
    conn,frozen=native_handoff()
    assert not stale_native_listening_fragment(conn,{'content':text},frozen)


@pytest.mark.parametrize('change',['same-reply','recorded-playing','no-current-playback','other-word','no-native','story'])
def test_handoff_guard_requires_frozen_older_listening_and_the_matching_new_native_demo(change):
    conn,frozen=native_handoff()
    if change=='same-reply':frozen=replace(frozen,sentence_id='new-demo')
    if change=='recorded-playing':frozen=replace(frozen,client_is_speaking=True)
    if change=='no-current-playback':conn.client_is_speaking=False
    if change=='other-word':conn.education_playback_word='book'
    if change=='no-native':conn.education_playback_sentence='previous'
    if change=='story':conn.education_playback_kind='story'
    assert not stale_native_listening_fragment(conn,{'content':'哎，同意。'},frozen)


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['嗯。','哎。','诶','欸'])
async def test_false_hesitation_does_not_abort_explanation_report_or_start_a_model_turn(text):
    conn=playing();asr=Recognizer(text)
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(conn,[b'\0'*6400])
    chat.assert_not_awaited();report.assert_not_called()
    assert conn.client_is_speaking and conn.sentence_id=='lookup'


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['二','停一下','关机','现在音量是多少'])
async def test_final_endpoint_still_routes_real_answers_and_commands(text):
    conn=playing();asr=Recognizer(text)
    conn.websocket=SimpleNamespace(send=AsyncMock())
    conn.clear_queues=MagicMock()
    conn.clearSpeakStatus=lambda:setattr(conn,'client_is_speaking',False)
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report'):
        await asr.handle_voice_stop(conn,[b'\0'*6400])
    if text=='停一下':
        # Reversible stops now complete locally, without an LLM/policy call
        # or a new TTS start. Other answers and hardware requests still route.
        chat.assert_not_awaited()
        messages=[json.loads(call.args[0]) for call in conn.websocket.send.await_args_list]
        assert [(m['type'],m.get('state')) for m in messages]==[('tts','stop'),('stt',None)]
        assert messages[-1]['text']=='停一下' and not conn.client_is_speaking
        assert conn.education_mode['query']=='明'
    else:
        chat.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['dictionary','read'])
async def test_learning_acknowledgement_keeps_the_current_audio_and_avoids_self_introduction(kind):
    conn=playing(education_mode={'kind':kind,'query':'明'})
    with patch('core.handle.receiveAudioHandle.handleAbortMessage',new_callable=AsyncMock) as abort, \
         patch('core.handle.receiveAudioHandle.prepare_monitor_turn',new_callable=AsyncMock) as monitor:
        await startToChat(conn,'好的。')
    abort.assert_not_awaited();monitor.assert_not_awaited();conn.executor.submit.assert_not_called()
    assert conn.client_is_speaking and conn.education_mode['kind']==kind


@pytest.mark.asyncio
@pytest.mark.parametrize('precomputed', [False, True])
async def test_superseded_learning_reply_never_aborts_or_replaces_current_playback(precomputed):
    conn = playing(education_mode={}, client_is_speaking=precomputed,
                   monitor_generation=12, client_abort=True)
    policy = edu._superseded()
    with patch('core.handle.receiveAudioHandle.handleAbortMessage', new_callable=AsyncMock) as abort, \
         patch('core.handle.receiveAudioHandle.prepare_education_turn', new_callable=AsyncMock, return_value=policy), \
         patch('core.handle.receiveAudioHandle.prepare_monitor_turn', new_callable=AsyncMock) as monitor:
        await startToChat(conn, '查一下明', policy if precomputed else None)
    abort.assert_not_awaited(); monitor.assert_not_awaited(); conn.executor.submit.assert_not_called()
    assert conn.monitor_generation == 12 and conn.client_abort
    assert conn.sentence_id == 'lookup'


@pytest.mark.asyncio
async def test_delayed_screen_transcript_send_cannot_restart_an_old_learning_reply():
    conn = playing(education_mode={}, client_is_speaking=False,
                   education_generation=5, monitor_generation=12, client_abort=True)
    policy = {'educationReply': True, 'record': False, 'forcedReply': '旧讲解'}
    async def sending(*args):
        # Another input arrives while the WebSocket write is yielding.
        conn.education_generation += 1
    with patch('core.handle.receiveAudioHandle.send_stt_message', new_callable=AsyncMock, side_effect=sending):
        await startToChat(conn, '查一下明', policy)
    conn.executor.submit.assert_not_called()
    assert conn.monitor_generation == 12 and conn.client_abort


@pytest.mark.asyncio
async def test_acknowledgements_are_not_discarded_as_answers_in_a_lesson(monkeypatch):
    request=AsyncMock(return_value={'handled':True,'reply':'回答已保存','mode':{'kind':'lesson'}})
    monkeypatch.setattr(edu,'_request',request)
    conn=playing(education_mode={'kind':'lesson','runId':'a'*32})
    policy=await edu.prepare_education_turn(conn,'好')
    request.assert_awaited_once();assert policy['forcedReply']=='回答已保存'
