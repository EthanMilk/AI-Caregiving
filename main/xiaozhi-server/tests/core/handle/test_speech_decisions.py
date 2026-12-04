import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
import threading
from unittest.mock import AsyncMock, MagicMock, patch

from core.handle.deviceVoiceHandle import local_stop
from core.providers.asr.base import ASRProviderBase
from core.providers.asr.dto.dto import InterfaceType
from core.utils.audio_input import AudioInputUtterance
from core.handle import receiveAudioHandle as receive
from core.utils.device_control_context import remember_setting, current_setting_context, take_setting_context, matches_setting_capture
from core.utils.fast_stop import explicit_stop
from core.utils.playback_recognition import reviewable_playback, reviewed_playback
from core.utils.speech_decision import decide_input
from core.utils.speech_input import capture_playback, remember_playback, playback_echo
from core.utils.speech_intents import definitions, pause_command, standby_command, absolute_setting, number_value
from core.utils.speech_semantics import equivalent_speech


def speech(text):
    return {'content': text, 'language': 'zh', 'event': 'Speech'}


@pytest.mark.parametrize('text', ['.', '。', '…', '！？', '  , . ', ''])
def test_punctuation_only_asr_never_starts_chat_or_changes_a_learning_card(text):
    playback = capture_playback(SimpleNamespace(education_mode={'kind': 'dictionary', 'query': '明天'}))
    decision = decide_input(speech(text), playback)
    assert (decision.action, decision.reason) == ('IGNORE', 'NON_SPEECH')


@pytest.mark.parametrize('text', ['Okaying.', 'Fug.', 'Tingping.', 'bogusword'])
def test_unverified_bare_english_fragment_asks_again_in_frozen_chinese_learning(text):
    original = {**speech(text), 'language': 'en', 'englishUncertain': True}
    snapshot = capture_playback(SimpleNamespace(education_mode={'kind': 'dictionary', 'query': '今天'}))
    decision = decide_input(original, snapshot)
    assert (decision.action, decision.reason) == ('REPEAT', 'LEARNING_LANGUAGE_UNCLEAR')
    assert original['content'] == text and original['englishUncertain'] is True


@pytest.mark.parametrize('mode', [{'kind':'dictionary','query':'今天'},
                                  {'kind':'lesson','asrLanguage':'zh'}])
@pytest.mark.parametrize('text', ['The', 'Okaying.', 'Fug.'])
def test_unverified_fragment_during_chinese_playback_is_ignored_without_losing_context(mode,text):
    conn=connection('今天，说话时所在的这一天。',speaking=True)
    conn.education_mode=mode
    snapshot=capture_playback(conn)
    decision=decide_input({**speech(text),'language':'en','englishUncertain':True},snapshot)
    assert (decision.action,decision.reason)==('IGNORE','LEARNING_LANGUAGE_UNCLEAR')
    assert conn.education_mode is mode


@pytest.mark.asyncio
async def test_fragment_during_dictionary_explanation_cannot_pause_or_start_an_english_lookup():
    class Decoder(ASRProviderBase):
        interface_type=InterfaceType.LOCAL
        language='auto'
        async def speech_to_text(self,*args,**kwargs):return '',None
    decoder=Decoder()
    decoder.speech_to_text_wrapper=AsyncMock(return_value=({**speech('The'),
        'language':'en','englishUncertain':True},None))
    conn=connection('今天，说话时所在的这一天。',speaking=True)
    mode={'kind':'dictionary','query':'今天','characterIndex':0}
    conn.education_mode=mode;conn.audio_input_generation=1;conn.voiceprint_provider=None
    conn.stop_event=threading.Event();conn.logger=MagicMock()
    utterance=AudioInputUtterance([b'\0'*32000],generation=1,playback=capture_playback(conn))
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.utils.playback_recognition.pause_captured_playback',new_callable=AsyncMock) as pause, \
         patch('core.providers.asr.base.learning_trace.record',new_callable=AsyncMock):
        await decoder.handle_voice_stop(conn,utterance)
    chat.assert_not_awaited();pause.assert_not_awaited();report.assert_not_called()
    assert conn.education_mode is mode and conn.client_is_speaking


@pytest.mark.parametrize('mode,text,extra', [
    ({}, 'Fug.', {'englishUncertain': True}),
    ({'kind': 'dictionary', 'query': 'cat'}, 'Fug.', {'englishUncertain': True}),
    ({'kind': 'dictionary', 'query': '今天'}, '请帮我查英文单词Fug', {'englishUncertain': True}),
    ({'kind': 'dictionary', 'query': '今天'}, 'C A T', {'englishUncertain': True}),
    ({'kind': 'dictionary', 'query': '今天'}, 'cat', {}),
    ({'kind': 'dictionary', 'query': '今天'}, 'Fug.', {'englishUncertain': True,
        'englishCandidate': {'word': 'cat', 'confidence': .93}}),
    ({'kind': 'dictionary', 'query': '今天'}, 'Fug.', {'englishUncertain': True,
        'englishCandidate': {'word': 'astronomy', 'provenance': 'BILINGUAL_OPEN',
            'requiresConfirmation': True, 'verification': {'engine': 'qwen3_asr', 'word': 'astronomy'}}}),
])
def test_language_guard_preserves_explicit_and_confirmed_english_routes(mode, text, extra):
    snapshot = capture_playback(SimpleNamespace(education_mode=mode))
    result = {**speech(text), **extra}
    assert decide_input(result, snapshot).reason != 'LEARNING_LANGUAGE_UNCLEAR'


@pytest.mark.parametrize('candidate', [{'word': 'cat', 'confidence': .1}, {'word': 'cat'},
    {'word': 'astronomy', 'provenance': 'BILINGUAL_OPEN', 'requiresConfirmation': True}])
def test_invalid_candidate_cannot_clear_the_current_chinese_context(candidate):
    snapshot = capture_playback(SimpleNamespace(education_mode={'kind': 'dictionary', 'query': '今天'}))
    result = {**speech('Okaying.'), 'englishUncertain': True, 'englishCandidate': candidate}
    assert decide_input(result, snapshot).reason == 'LEARNING_LANGUAGE_UNCLEAR'


def connection(spoken='当前屏幕亮度调到百分之六十。', speaking=True):
    conn = SimpleNamespace(session_id='session', interruption_mode='asr', sentence_id='reply',
                           client_is_speaking=speaking, playback_stopped_at=100)
    remember_playback(conn, spoken, at=100)
    return conn


def test_java_packaged_resource_is_byte_identical_to_the_canonical_manifest():
    root = Path(__file__).resolve().parents[5]
    assert (root / 'main/xiaozhi-server/core/resources/speech_intents_v1.json').read_bytes() == (
        root / 'main/manager-api/src/main/resources/speech/intents-v1.json').read_bytes()


@pytest.mark.parametrize('case', definitions()['cases'])
def test_shared_intent_contract(case):
    text = case['text']
    if 'pause' in case:
        assert pause_command(text) == case['pause']
        assert explicit_stop(text) == case['earlyPause']
        assert standby_command(text) == local_stop(text) == case['standby']
    if 'kind' in case:
        assert absolute_setting(text) == (case['kind'], case['value'])


@pytest.mark.parametrize('text,value', [('0',0), ('零',0), ('百',100), ('一百',100), ('六十',60),
    ('六零',60), ('二十五',25), ('十',10), ('十五',15), ('两',2), ('〇',0)])
def test_numeric_forms(text,value):
    assert number_value(text) == value


@pytest.mark.parametrize('text', ['三十三十','一百零一','101','6060','-1','60.5','1e2','一百一',''])
def test_malformed_numeric_forms_are_never_interpreted_as_device_values(text):
    assert number_value(text) is None


@pytest.mark.parametrize('utterance', ['屏幕亮度调到百分之百', '把音量调到百分之六十',
    '不要把屏幕亮度调到百分之六十'])
def test_new_value_target_or_negation_is_not_deleted_by_fuzzy_echo(utterance):
    snapshot = capture_playback(connection(), at=100.2)
    assert not playback_echo(snapshot, speech(utterance))
    assert playback_echo(snapshot, speech('屏幕亮度调到百分之六十'))


def test_an_explicit_command_uses_acoustic_review_even_if_the_story_mentions_both_values():
    conn = connection('当前屏幕亮度调到百分之六十，百分之百会更亮。')
    snapshot = capture_playback(conn, at=100.2)
    primary = speech('屏幕亮度调到百分之百')
    assert not playback_echo(snapshot, primary)
    assert reviewable_playback(b'\0' * 96000, primary, snapshot)
    result = reviewed_playback(primary, {'status':'BUSY'}, snapshot)
    assert decide_input(result, snapshot).action == 'REPEAT'
    assert result['content'] == primary['content']


@pytest.mark.parametrize('text', ['停一下量是8%', '等等音量是百分之', '别念了，音量是百分之百%'])
def test_agreement_on_a_mixed_pause_and_our_numeric_reference_is_still_not_a_child_statement(text):
    reference = capture_playback(connection('当前音量是百分之八十，你想调到多少？'),at=100.2)
    primary = speech(text)
    assert reviewable_playback(b'\0'*96000,primary,reference)
    result = reviewed_playback(primary,{'status':'SPEECH','text':text},reference)
    assert result['_playbackAcousticDiagnostic']['status']=='MIXED_PAUSE_REFERENCE'
    assert decide_input(result,reference).action=='REPEAT'
    assert result['content']==text


def test_a_complete_new_query_after_stop_does_not_match_a_small_shared_volume_phrase():
    reference = capture_playback(connection('当前音量是百分之八十，你想调到多少？'),at=100.2)
    primary = speech('停一下，现在的音量是多少？')
    assert reviewable_playback(b'\0'*96000,primary,reference)
    result = reviewed_playback(primary,{'status':'SPEECH','text':'停一下现在的音量是多少'},reference)
    assert decide_input(result,reference).action=='ACCEPT'


@pytest.mark.parametrize('ack', [False,True])
def test_numeric_answer_identical_to_the_prompt_requires_actual_device_listening_ack(ack):
    conn = connection('当前音量80，你想调到多少？', speaking=False)
    remember_setting(conn, 'VOLUME', at=100, value_requested=True)
    if ack:
        conn.device_listening_after_sentence = 'reply'
    snapshot = capture_playback(conn, at=100.2)
    # Changing state after capture cannot retroactively release recorded echo.
    conn.device_listening_after_sentence = 'reply'
    assert playback_echo(snapshot, speech('80')) is not ack


@pytest.mark.parametrize('first,second,context,agrees', [
    ('六十','60','',True), ('百分之六十','60%','',True), ('60','60%','',False),
    ('60','百分之六十','VOLUME',True), ('60','70','VOLUME',False),
    ('把音量调到百分之六十','调到60%音量','',True),
    ('音量调到60%。','音量調到百分之六十。','',True),
    ('音量调到60%。','音量調到百分之八十。','',False),
    ('不要调整音量','不要調整音量','',True),
    ('不要调整音量','調整音量','',False),
    ('现在的音量是多少','現在的音量是多少','',True),
    ('把音量調高一點','把音量调高一点','',True),
    ('不要關機','关机','',False),
    ('他说“別說了”','别说了','',False),
    ('不要待机','待机','',False), ('他说“停一下”','停一下','',False)])
def test_semantic_comparison_preserves_value_unit_quotes_and_negation(first,second,context,agrees):
    reference = replace(capture_playback(connection('小狐狸正在海边散步。'), at=100.2), setting_kind=context)
    assert equivalent_speech(first,second,reference) is agrees
    result = reviewed_playback(speech(first), {'status':'SPEECH','text':second}, reference)
    assert bool(result.get('_playbackUncertain')) is not agrees
    assert result['content'] == first
    if agrees:
        assert result['_playbackAcousticDiagnostic']['status'] == 'SEMANTIC_AGREEMENT'


@pytest.mark.parametrize('text,action', [('嗯','IGNORE'), ('好的','IGNORE'), ('样一样','REPEAT'),
    ('什么','REPEAT'), ('六十','ACCEPT'), ('今天好累','ACCEPT'), ('取消调整','ACCEPT')])
def test_value_question_survives_unusable_short_input_but_never_owns_a_new_topic(text,action):
    conn = connection('请说一个目标音量', speaking=False)
    conn.device_listening_after_sentence = 'reply'
    remember_setting(conn, 'VOLUME', at=100, value_requested=True)
    original = conn.voice_setting_context
    snapshot = capture_playback(conn, at=101)
    assert decide_input(speech(text), snapshot).action == action
    take_setting_context(conn,text,at=101)
    assert (conn.voice_setting_context is original) == (action != 'ACCEPT')


def test_noise_never_extends_context_lifetime_or_crosses_sessions():
    conn = connection(speaking=False)
    remember_setting(conn,'VOLUME',at=100,value_requested=True)
    assert take_setting_context(conn,'嗯',at=129) is None
    assert current_setting_context(conn,at=131) is None
    assert take_setting_context(conn,'六十',at=131) is None
    remember_setting(conn,'BRIGHTNESS',at=140,value_requested=True)
    conn.session_id = 'different'
    assert take_setting_context(conn,'六十',at=141) is None


def test_pause_is_not_mistaken_for_an_unclear_value_and_keeps_the_original_prompt():
    conn = connection(speaking=False)
    remember_setting(conn,'VOLUME',at=100,value_requested=True)
    original = conn.voice_setting_context
    snapshot = capture_playback(conn,at=101)
    assert decide_input(speech('停一下'),snapshot).action=='ACCEPT'
    assert take_setting_context(conn,'停一下',at=101) is None
    assert conn.voice_setting_context is original
    assert take_setting_context(conn,'六十',at=102)=={'kind':'VOLUME','valueRequested':True}


@pytest.mark.parametrize('text,asked,expected', [('停一下调到60%',False,'VOLUME'),
    ('等等，六十',True,{'kind':'VOLUME','valueRequested':True}), ('暂停一下，六十',False,None),
    ('請調整到百分之六十',False,'VOLUME')])
def test_pause_and_followup_keeps_typed_context_without_granting_unprompted_numeric_control(text,asked,expected):
    conn = connection(speaking=False)
    remember_setting(conn,'VOLUME',at=100,value_requested=asked)
    assert take_setting_context(conn,text,at=101)==expected


@pytest.mark.parametrize('previous', [False,True])
def test_audio_cannot_inherit_a_different_hardware_question_created_during_inference(previous):
    conn = connection(speaking=False)
    if previous:
        remember_setting(conn,'VOLUME',at=100,value_requested=True)
    capture = capture_playback(conn,at=101)
    remember_setting(conn,'BRIGHTNESS',at=102,value_requested=True)
    pending = conn.voice_setting_context
    assert not matches_setting_capture(conn,capture,at=103)
    assert take_setting_context(conn,'六十',at=103,capture=capture) is None
    assert conn.voice_setting_context is pending


@pytest.mark.asyncio
async def test_a_queued_numeric_answer_never_routes_into_a_new_target_or_lesson():
    from core.handle import receiveAudioHandle as receive
    conn = connection(speaking=False)
    conn.need_bind = False
    conn.logger = MagicMock()
    remember_setting(conn,'VOLUME',value_requested=True)
    snapshot = capture_playback(conn)
    remember_setting(conn,'BRIGHTNESS',value_requested=True)
    pending = conn.voice_setting_context
    with patch('core.handle.sendAudioHandle.send_display_message',new_callable=AsyncMock) as display, \
         patch.object(receive,'prepare_monitor_turn',new_callable=AsyncMock) as control, \
         patch.object(receive,'prepare_education_turn',new_callable=AsyncMock) as grade:
        await receive.startToChat(conn,'六十',capture=snapshot)
    display.assert_awaited_once()
    control.assert_not_awaited()
    grade.assert_not_awaited()
    assert conn.voice_setting_context is pending


@pytest.mark.parametrize('status', ['BUSY','UNAVAILABLE','TIMEOUT','INVALID_AUDIO'])
def test_unverified_playback_never_promotes_a_hardware_value(status):
    snapshot = capture_playback(connection(),at=100.2)
    primary = speech('把音量调到百分之八十')
    result = reviewed_playback(primary,{'status':status,'text':'把音量调到零'},snapshot)
    assert decide_input(result,snapshot).action == 'REPEAT'
    assert result['content'] == primary['content']


@pytest.mark.asyncio
@pytest.mark.parametrize('text,action', [('嗯','IGNORE'),('样一样','REPEAT')])
async def test_unusable_value_responses_cannot_enter_chat_history_grading_or_observations(text,action):
    from core.providers.asr.base import ASRProviderBase
    from core.providers.asr.dto.dto import InterfaceType
    from core.utils.audio_input import AudioInputUtterance
    class Decoder(ASRProviderBase):
        interface_type = InterfaceType.LOCAL
        language = 'zh'
        async def speech_to_text(self,*args,**kwargs):
            return '',None
    decoder = Decoder()
    decoder.speech_to_text_wrapper = AsyncMock(return_value=(speech(text),None))
    conn = connection('当前音量80，你想调到多少？',speaking=False)
    conn.audio_input_generation = 1
    conn.voiceprint_provider = None
    conn.stop_event = threading.Event()
    conn.logger = MagicMock()
    remember_setting(conn,'VOLUME',value_requested=True)
    pending = conn.voice_setting_context
    utterance = AudioInputUtterance([b'\0'*32000],generation=1,playback=capture_playback(conn))
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.handle.sendAudioHandle.send_display_message',new_callable=AsyncMock) as display, \
         patch('core.providers.asr.base.learning_trace.record',new_callable=AsyncMock) as trace:
        await decoder.handle_voice_stop(conn,utterance)
    chat.assert_not_awaited()
    report.assert_not_called()
    assert conn.voice_setting_context is pending
    assert display.await_count == (1 if action=='REPEAT' else 0)
    assert trace.call_args.args[5]['asrDecision']['action']==action


@pytest.mark.asyncio
@pytest.mark.parametrize('query,hint,flag', [('明天','听这个字的读音','_learningControlUnclear'),
    ('apple','听拼读','_learningControlUnclear'),
    ('明天','没听清要查的字词','_lookupTargetUnclear'),
    ('今天','刚才没听清','englishUncertain'),
    ('今天','刚才没听清','languageMismatch')])
async def test_uncertain_learning_control_preserves_dictionary_and_does_not_enter_chat(query,hint,flag):
    class Decoder(ASRProviderBase):
        interface_type = InterfaceType.LOCAL
        language = 'zh'
        async def speech_to_text(self,*args,**kwargs):return '',None
    decoder=Decoder()
    text = '查询明片' if flag=='_lookupTargetUnclear' else ('Okaying.' if flag=='englishUncertain' else '听清了')
    recognized = ({**speech('こんにちは'), 'language': 'ja'} if flag == 'languageMismatch'
                  else {**speech(text), flag: True})
    decoder.speech_to_text_wrapper=AsyncMock(return_value=(recognized,None))
    conn=connection('',speaking=False)
    conn.audio_input_generation=1
    conn.voiceprint_provider=None
    conn.stop_event=threading.Event()
    conn.logger=MagicMock()
    mode={'kind':'dictionary','query':query,'characterIndex':1}
    conn.education_mode=mode
    utterance=AudioInputUtterance([b'\0'*32000],generation=1,playback=capture_playback(conn))
    from core.handle.recognitionHint import show_learning_hint
    with patch('core.providers.asr.base.startToChat',new_callable=AsyncMock) as chat, \
         patch('core.providers.asr.base.enqueue_asr_report') as report, \
         patch('core.handle.sendAudioHandle.send_display_message',new_callable=AsyncMock) as display, \
         patch('core.handle.recognitionHint.show_learning_hint',new_callable=AsyncMock,side_effect=show_learning_hint) as visible_hint, \
         patch('core.providers.asr.base.learning_trace.record',new_callable=AsyncMock):
        await decoder.handle_voice_stop(conn,utterance)
    chat.assert_not_awaited()
    report.assert_not_called()
    visible_hint.assert_awaited_once()
    assert conn.education_mode is mode and mode['characterIndex']==1
    assert hint in display.call_args.args[1]
