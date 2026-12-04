import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils.audio_input import AudioInputUtterance
from core.utils.playback_recognition import reviewable_playback, reviewed_playback
from core.utils.speech_input import capture_playback, remember_playback


def playback(text='小明坐在公园的长椅上，手里拿着一本故事书。'):
    conn = SimpleNamespace(interruption_mode='asr', client_is_speaking=True, sentence_id='story')
    remember_playback(conn, text)
    return capture_playback(conn)


def speech(text):
    return {'content': text, 'event': 'Speech', 'language': 'zh'}


def test_same_audio_unconstrained_stop_readback_can_repair_an_unrelated_short_transcript():
    primary = speech('你个去。')
    assert reviewable_playback(b'\0' * 96000, primary, playback())
    result = reviewed_playback(primary, {'status': 'SPEECH', 'text': '停一下。'}, playback())
    assert result['content'] == '停一下。' and result['source'] == 'QWEN_PLAYBACK_STOP'
    assert result['_playbackAcousticDiagnostic']['primaryText'] == '你个去。'
    assert primary['content'] == '你个去。'


def test_hesitations_around_a_whole_stop_keep_the_same_pause_intent_without_changing_raw_words():
    from core.utils.speech_decision import decide_input
    primary=speech('呃，停止播放。')
    result=reviewed_playback(primary,{'status':'SPEECH','text':'哎，停止播报。哎。'},playback())
    assert result['_playbackAcousticDiagnostic']['status']=='SEMANTIC_AGREEMENT'
    assert result['content']=='呃，停止播放。'
    assert decide_input(result,playback(),'zh').action=='ACCEPT'


@pytest.mark.parametrize('text',['哎，不要停止播报。哎。','呃，继续播报。','嗯，不要停下来。'])
def test_hesitations_cannot_turn_a_keep_playing_request_into_an_interruption(text):
    from core.utils.speech_decision import decide_input
    result=decide_input(speech(text),playback(),'zh')
    assert result.action=='IGNORE'


def test_complete_native_mixture_over_six_seconds_is_reviewed_without_trimming_or_promoting_a_negation():
    from dataclasses import replace
    from core.utils.speech_decision import decide_input
    reference=replace(playback('apple'),english_demo_word='apple')
    primary=speech('哎，不要听直播嘛。哎。')
    pcm=b'\0'*271360  # The observed 8.48-second whole recording.
    assert reviewable_playback(pcm,primary,reference)
    result=reviewed_playback(primary,{'status':'SPEECH','text':'哎，不要停止播报。哎。'},reference)
    assert result['content']==primary['content']
    assert decide_input(result,reference,'zh').action=='IGNORE'


def test_extended_native_review_budget_does_not_expand_story_or_unbounded_audio_review():
    from dataclasses import replace
    primary=speech('哎，不要听直播嘛。哎。')
    assert not reviewable_playback(b'\0'*271360,primary,playback())
    assert not reviewable_playback(b'\0'*320002,primary,replace(playback('apple'),english_demo_word='apple'))


def test_dictionary_context_reviews_a_mixed_complete_sentence_before_native_metadata_arrives():
    from dataclasses import replace
    from core.utils.speech_decision import decide_input
    reference=replace(playback('apple'),dictionary_query='apple',english_demo_word='')
    primary=speech('I不要停止播放。哎。')
    assert reviewable_playback(b'\0'*271360,primary,reference)
    result=reviewed_playback(primary,{'status':'SPEECH','text':'不要停止播放。'},reference)
    assert result['content']==primary['content']
    assert decide_input(result,reference,'zh').action=='IGNORE'


@pytest.mark.parametrize('fragment', ['A你。', 'E好', '你A', 'apple你'])
def test_mixed_native_audio_fragment_requires_review_before_it_can_interrupt(fragment):
    reference = playback('apple')
    assert reviewable_playback(b'\0' * 96000, speech(fragment), reference)
    result = reviewed_playback(speech(fragment), {'status': 'SPEECH', 'text': 'apple'}, reference)
    assert result['_playbackEchoConfirmed']
    assert result['content'] == fragment


def test_dictionary_review_can_confirm_spelling_with_two_complete_unprompted_readbacks():
    from dataclasses import replace
    reference = replace(playback(), dictionary_query='apple')
    primary = speech('听偏写。')
    result = reviewed_playback(primary, {'status': 'SPEECH', 'text': '听拼写。'}, reference,
                              english_control_review=True,
                              spelling_readbacks=[{'status':'SPEECH','text':'听拼写。'},
                                                  {'status':'SPEECH','text':'听拼写。'}])
    assert result['content'] == '听拼写。' and result['source'] == 'QWEN3_ENGLISH_PLAYBACK_CONTROL'
    assert result['_playbackAcousticDiagnostic']['primaryText'] == '听偏写。'
    assert primary['content'] == '听偏写。'
    assert reviewed_playback(primary, {'status':'SPEECH','text':'听拼写。'}, reference,
                             english_control_review=True)['_playbackUncertain']
    assert reviewed_playback(primary, {'status': 'SPEECH', 'text': '听拼写。'}, reference)['_playbackUncertain']


@pytest.mark.parametrize('primary', ['不要听拼写', '听拼写是什么意思', '听听写', '听音乐', '我想读'])
def test_dictionary_playback_context_never_shortens_other_requests_to_a_control(primary):
    from dataclasses import replace
    reference = replace(playback(), dictionary_query='apple')
    result = reviewed_playback(speech(primary), {'status': 'SPEECH', 'text': '听拼写'}, reference,
                              english_control_review=True)
    assert result['content'] == primary and result['_playbackUncertain']


def test_a_dictionary_control_spoken_by_the_device_cannot_interrupt_its_own_reply():
    from dataclasses import replace
    reference = replace(playback('可说听拼写或听拼读。'), dictionary_query='apple')
    result = reviewed_playback(speech('听偏写'), {'status': 'SPEECH', 'text': '听拼写'}, reference,
                              english_control_review=True)
    assert result['_playbackEchoConfirmed']


@pytest.mark.parametrize('text', ['打开摄像头', '待机', '关机', '把音量调到零', '我今天有点生气'])
def test_second_decoder_disagreement_cannot_create_hardware_actions_or_child_observations(text):
    result = reviewed_playback(speech('你个去。'), {'status': 'SPEECH', 'text': text}, playback())
    assert result['content'] == '你个去。' and result['_playbackUncertain']
    assert result.get('source') != 'QWEN_PLAYBACK_STOP'


@pytest.mark.parametrize('text', ['不要停一下', '他说“停一下”', '停一下是什么意思'])
def test_a_stop_readback_never_overrides_negation_or_quoted_speech(text):
    result = reviewed_playback(speech(text), {'status': 'SPEECH', 'text': '停一下'}, playback())
    assert result['content'] == text and result['_playbackUncertain']


def test_story_that_says_stop_cannot_stop_itself_after_a_noisy_primary_decode():
    result = reviewed_playback(speech('你个去。'), {'status': 'SPEECH', 'text': '停一下。'}, playback('小明说：“停一下。”'))
    assert result['_playbackEchoConfirmed'] and 'source' not in result


@pytest.mark.parametrize('text', ['cat', '查单词cat', '好的', '谢谢你', '嗯', '停一下。'])
def test_english_learning_acknowledgements_and_already_clear_stops_do_not_add_a_decoder(text):
    assert not reviewable_playback(b'\0' * 96000, speech(text), playback())


def test_silent_listening_and_oversized_recordings_preserve_the_normal_recognizer():
    reference = playback()
    from dataclasses import replace
    assert not reviewable_playback(b'\0' * 96000, speech('我有点累'), replace(reference, client_is_speaking=False))
    assert not reviewable_playback(b'\0' * 192002, speech('我有点累'), reference)
    assert not reviewable_playback(b'\0' * 96000, {**speech('我有点累'), 'event': 'Noise'}, reference)


@pytest.mark.parametrize('text',['不要停止播报','不要停止播放','请继续讲故事','别停下来','继续播报吧'])
@pytest.mark.asyncio
async def test_keep_playing_is_a_noop_and_never_restarts_the_story(text):
    asr = StubASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=(speech(text),None))
    conn = SimpleNamespace(audio_input_generation=1,voiceprint_provider=None,session_id='test',
        client_is_speaking=True,sentence_id='story',interruption_mode='asr',logger=MagicMock(),stop_event=threading.Event())
    utterance = AudioInputUtterance([b'\0'*32000],playback=playback(),generation=1)
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.providers.asr.base.learning_trace.record',new_callable=AsyncMock), \
         patch('core.handle.abortHandle.handleAbortMessage',new_callable=AsyncMock) as abort:
        await asr.handle_voice_stop(conn,utterance)
    abort.assert_not_awaited()
    chat.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.parametrize('text',['不要停止播报是什么意思','不要停止播报，把音量调到六十','停止播报'])
def test_question_followup_control_and_actual_stop_are_not_keep_playing(text):
    from core.utils.speech_input import playback_backchannel
    assert not playback_backchannel(playback(),speech(text))


def test_continue_after_finished_playback_is_still_a_new_request():
    from dataclasses import replace
    from core.utils.speech_input import playback_backchannel
    assert not playback_backchannel(replace(playback(),client_is_speaking=False),speech('继续播报'))


class StubASR(ASRProviderBase):
    interface_type = InterfaceType.LOCAL
    language = 'zh'
    async def speech_to_text(self, *args, **kwargs):
        return '', None


@pytest.mark.asyncio
@pytest.mark.parametrize('flag', ['_playbackUncertain', '_playbackEchoConfirmed'])
async def test_unverified_short_input_never_reaches_model_history_or_reports(flag):
    asr = StubASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=({**speech('你个去。'), flag: True,
        '_playbackAcousticDiagnostic': {'status': 'DISAGREEMENT', 'primaryText': '你个去。', 'reviewText': '别的内容'}}, None))
    conn = SimpleNamespace(audio_input_generation=1, voiceprint_provider=None, session_id='test',
        client_is_speaking=True, sentence_id='story', interruption_mode='asr', logger=MagicMock(),
        stop_event=threading.Event())
    utterance = AudioInputUtterance([b'\0' * 32000], playback=playback(), generation=1)
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.providers.asr.base.learning_trace.record', new_callable=AsyncMock), \
         patch('core.handle.abortHandle.handleAbortMessage', new_callable=AsyncMock) as abort, \
         patch('core.handle.sendAudioHandle.send_display_message', new_callable=AsyncMock) as display:
        await asr.handle_voice_stop(conn, utterance)
    chat.assert_not_awaited()
    report.assert_not_called()
    abort.assert_not_awaited()
    display.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('new_reply', [False, True])
async def test_verified_stop_updates_screen_without_model_roundtrip_and_cannot_cancel_a_new_reply(new_reply):
    asr = StubASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=({**speech('停一下。'), 'source': 'QWEN_PLAYBACK_STOP'}, None))
    conn = SimpleNamespace(audio_input_generation=1, voiceprint_provider=None, session_id='test',
        client_is_speaking=True, sentence_id='new' if new_reply else 'story',
        interruption_mode='asr', logger=MagicMock(), stop_event=threading.Event())
    utterance = AudioInputUtterance([b'\0' * 32000], playback=playback(), generation=1)
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.handle.abortHandle.handleAbortMessage', new_callable=AsyncMock) as abort, \
         patch('core.handle.sendAudioHandle.send_display_message', new_callable=AsyncMock) as display:
        await asr.handle_voice_stop(conn, utterance)
    chat.assert_not_awaited()
    report.assert_not_called()
    assert abort.await_count == display.await_count == (0 if new_reply else 1)
    if not new_reply:
        assert display.call_args.args[1] == '停一下。'


@pytest.mark.asyncio
async def test_actual_stop_sends_display_and_stop_without_starting_a_new_tts_or_leaving_speaking_state():
    asr = StubASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=(speech('停一下。'), None))
    conn = SimpleNamespace(audio_input_generation=1, voiceprint_provider=None, session_id='test',
        client_is_speaking=True, sentence_id='story', interruption_mode='asr', logger=MagicMock(),
        stop_event=threading.Event(), websocket=SimpleNamespace(send=AsyncMock()), clear_queues=MagicMock())
    conn.clearSpeakStatus = lambda: setattr(conn, 'client_is_speaking', False)
    utterance = AudioInputUtterance([b'\0' * 32000], playback=playback(), generation=1)
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(conn, utterance)
    messages = [json.loads(call.args[0]) for call in conn.websocket.send.await_args_list]
    assert [(message['type'], message.get('state')) for message in messages] == [('tts', 'stop'), ('stt', None)]
    assert messages[1]['text'] == '停一下。'
    assert not conn.client_is_speaking and conn.client_abort
    assert conn.playback_abort_boundary == ('story', conn.sentence_id)
    chat.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.asyncio
async def test_new_reply_started_during_stop_socket_write_does_not_get_a_late_old_transcript():
    asr = StubASR()
    asr.speech_to_text_wrapper = AsyncMock(return_value=(speech('停一下。'), None))
    conn = SimpleNamespace(audio_input_generation=1, voiceprint_provider=None, session_id='test',
        client_is_speaking=True, sentence_id='story', interruption_mode='asr', logger=MagicMock(),
        stop_event=threading.Event(), clear_queues=MagicMock())
    async def sending(_):
        conn.sentence_id, conn.client_is_speaking, conn.client_abort = 'new-reply', True, False
    conn.websocket = SimpleNamespace(send=AsyncMock(side_effect=sending))
    conn.clearSpeakStatus = lambda: setattr(conn, 'client_is_speaking', False)
    utterance = AudioInputUtterance([b'\0' * 32000], playback=playback(), generation=1)
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(conn, utterance)
    assert conn.websocket.send.await_count == 1
    assert conn.client_is_speaking and conn.sentence_id == 'new-reply' and not conn.client_abort
    chat.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('same_abort', [False, True])
@pytest.mark.parametrize('uncertain', [False, True])
async def test_late_final_readback_belongs_only_to_its_exact_earlier_stop(same_abort, uncertain):
    asr = StubASR()
    result = {**speech('你个去。'), '_playbackUncertain': True} if uncertain else speech('停一下。')
    asr.speech_to_text_wrapper = AsyncMock(return_value=(result, None))
    conn = SimpleNamespace(audio_input_generation=1, voiceprint_provider=None, session_id='test',
        client_is_speaking=False, client_abort=True, sentence_id='after-abort', interruption_mode='asr',
        playback_abort_boundary=('story' if same_abort else 'new-reply', 'after-abort'),
        logger=MagicMock(), stop_event=threading.Event(), websocket=SimpleNamespace(send=AsyncMock()))
    utterance = AudioInputUtterance([b'\0' * 32000], playback=playback(), generation=1)
    with patch('core.providers.asr.base.startToChat', new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report:
        await asr.handle_voice_stop(conn, utterance)
    assert conn.websocket.send.await_count == int(same_abort and not uncertain)
    chat.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.parametrize('status,text', [('SPEECH','别的声音'),('BUSY',''),('SPEECH','不要停一下')])
def test_uncertain_background_or_negation_has_no_permission_to_pause(status,text):
    reference = playback()
    result = reviewed_playback(speech('很好廊风啊'),{'status':status,'text':text},reference)
    from core.utils.speech_decision import decide_input
    assert result['_playbackUncertain'] and not result['_playbackPauseRequested']
    assert decide_input(result,reference).action == 'IGNORE'


@pytest.mark.parametrize('primary,secondary',[('停要停止播报','你要停止播报'),
    ('停一下现在说什么','我想继续听'),('停一下量是8%','量是百分之八十')])
def test_an_uncertain_prefix_requires_independent_pause_agreement(primary,secondary):
    reference=playback()
    result=reviewed_playback(speech(primary),{'status':'SPEECH','text':secondary},reference)
    from core.utils.speech_decision import decide_input
    assert not result['_playbackPauseRequested']
    assert decide_input(result,reference).action=='IGNORE'


@pytest.mark.asyncio
async def test_recognizable_pause_with_unclear_suffix_still_pauses_without_recording_it():
    asr = StubASR()
    reference = playback('当前音量是百分之八十')
    result = reviewed_playback(speech('停一下量是8%'),
        {'status':'SPEECH','text':'停一下量是8%'},reference)
    assert result['_playbackPauseRequested']
    asr.speech_to_text_wrapper = AsyncMock(return_value=(result,None))
    conn = SimpleNamespace(audio_input_generation=1,voiceprint_provider=None,session_id='test',
        client_is_speaking=True,sentence_id='story',interruption_mode='asr',
        logger=MagicMock(),stop_event=threading.Event())
    utterance = AudioInputUtterance([b'\0'*32000],playback=reference,generation=1)
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.providers.asr.base.learning_trace.record',new_callable=AsyncMock), \
         patch('core.handle.abortHandle.handleAbortMessage',new_callable=AsyncMock) as abort, \
         patch('core.handle.sendAudioHandle.send_display_message',new_callable=AsyncMock) as display:
        await asr.handle_voice_stop(conn,utterance)
    abort.assert_awaited_once()
    display.assert_awaited_once()
    chat.assert_not_awaited()
    report.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('invalidated', [False, True])
async def test_private_readback_diagnostics_do_not_leak_and_invalidation_during_trace_cannot_act(invalidated):
    asr = StubASR()
    result = {**speech('我想聊聊今天的事'), '_playbackAcousticDiagnostic': {
        'status': 'AGREEMENT', 'primaryText': 'private primary', 'reviewText': 'private secondary'}}
    asr.speech_to_text_wrapper = AsyncMock(return_value=(result, None))
    conn = SimpleNamespace(audio_input_generation=1, voiceprint_provider=None, session_id='test',
        client_is_speaking=True, sentence_id='story', interruption_mode='asr', logger=MagicMock(),
        stop_event=threading.Event(), clear_queues=MagicMock(),
        websocket=SimpleNamespace(send=AsyncMock()))
    conn.clearSpeakStatus = lambda: setattr(conn, 'client_is_speaking', False)
    utterance = AudioInputUtterance([b'\0' * 32000], playback=playback(), generation=1)
    async def trace(*args, **kwargs):
        if invalidated:
            conn.audio_input_generation += 1
    with patch('core.providers.asr.base.submit_recognized_turn', new_callable=AsyncMock, return_value=True) as submit, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.providers.asr.base.learning_trace.record', side_effect=trace):
        await asr.handle_voice_stop(conn, utterance)
    assert submit.await_count == report.call_count == int(not invalidated)
    if not invalidated:
        routed = submit.call_args.args[1]
        assert json.loads(routed)['content'] == result['content']
        assert 'private' not in routed and '_playback' not in routed
