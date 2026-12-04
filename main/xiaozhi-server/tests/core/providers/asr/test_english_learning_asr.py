import asyncio
from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.english_learning_asr import english_control_candidate, confirmed_english_control
from core.utils.speech_decision import decide_input
from core.utils.speech_input import capture_playback


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,secondary', [('不要听偏读。','不要听拼读。'),('不要听偏写。','不要听拼写。'),('别听偏读','别听拼读')])
async def test_negative_control_review_is_unprompted_preserves_negation_and_cannot_start_audio(primary,secondary):
    from core.utils.english_lookup import english_audio_kind
    from core.utils.english_learning_asr import negative_english_control_candidate
    assert not negative_english_control_candidate(primary,snapshot(query='今'))
    assert not negative_english_control_candidate(primary,snapshot(speaking=True))
    provider=object.__new__(ASRProvider);provider.language='zh'
    verifier=SimpleNamespace(read_speech=lambda _:None)
    provider._english_lookup=SimpleNamespace(verifier=verifier)
    pcm=b'\x10\x01'*32000
    async def read(operation,audio,timeout):
        assert operation==verifier.read_speech and audio is pcm and timeout==2.5
        return {'status':'SPEECH','text':secondary}
    provider._optional_native=read
    result=await provider._review_negative_english_control(pcm,{'content':primary,'event':'Speech'},snapshot())
    assert result['content']==secondary and english_audio_kind(result['content']) is None
    assert result['_learningAcousticDiagnostic']['unprompted'] is True


@pytest.mark.asyncio
@pytest.mark.parametrize('secondary',['听拼写。','别听拼写。','不要听拼写是什么意思？','不要拼写。','不要听偏解。',''])
async def test_negative_review_cannot_drop_or_change_negation_words_or_supply_another_intent(secondary):
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _:None))
    async def read(*args,**kwargs):return {'status':'SPEECH','text':secondary}
    provider._optional_native=read
    original={'content':'不要听偏写。','event':'Speech'}
    result=await provider._review_negative_english_control(bytes(64000),original,snapshot())
    assert result['content']==original['content'] and result['_learningAcousticDiagnostic']['status']!='CONFIRMED'


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['不要听拼写','不要听拼读','不要听写','不要听听写','不要今天写','不要听老师读','不要听偏写是什么意思','他说不要听偏写','不要听偏写吗','听偏写'])
async def test_clear_negative_other_request_question_and_narrative_do_not_start_negative_review(text):
    from core.utils.english_learning_asr import negative_english_control_candidate
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _:None))
    async def unexpected(*args,**kwargs):pytest.fail('Unrelated speech reached negative review')
    provider._optional_native=unexpected
    original={'content':text,'event':'Speech'}
    assert not negative_english_control_candidate(text,snapshot())
    assert await provider._review_negative_english_control(bytes(64000),original,snapshot()) is original


def snapshot(query='apple', speaking=False):
    return SimpleNamespace(dictionary_query=query, client_is_speaking=speaking)


@pytest.mark.parametrize('primary,secondary', [
    ('天偏读。', '听拼读。'), ('偏翩写', '听拼写'), ('听偏写', '听拼写'),
    ('听听读', '听拼读'), ('听拼读', '听拼读'), ('天天写。', '听拼写。'), ('今天写。','听拼写。'),
])
@pytest.mark.asyncio
async def test_only_complete_independent_control_replaces_transcript(primary, secondary):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    decoder = SimpleNamespace(read_speech=lambda _: None)
    provider._english_learning = decoder
    pcm = b'\x10\x01' * 32000
    async def read(operation, audio, timeout):
        assert operation == decoder.read_speech and audio is pcm and timeout == 3.5
        return {'status': 'SPEECH', 'text': secondary}
    provider._optional_native = read
    original = {'content': primary, 'event': 'Speech', 'language': 'zh'}
    result = await provider._recognize_english_learning(pcm, original, snapshot())
    from core.utils.english_lookup import english_audio_kind
    from core.utils.learning_command_review import compact
    if english_audio_kind(secondary)=='spell' and english_audio_kind(primary) is None:
        # Context alone cannot turn an unsupported/daily-writing statement
        # into spelling while the independent complete readers are absent.
        assert result['content']==primary and result['_learningControlUnclear']
        assert result['_learningAcousticDiagnostic']['scope']=='english_spelling_control'
    elif english_audio_kind(secondary)=='phonics' and compact(primary)!=compact(secondary):
        # This fixture supplies only the contextual reader. It cannot change
        # a phonics form while the complete independent review is unavailable.
        assert result['content']==primary
        if english_audio_kind(primary)=='phonics':
            assert result['source']=='ORIGINAL_PHONICS_CONTROL_RETAINED'
            assert not result.get('_learningControlUnclear')
        else:
            assert result['_learningControlUnclear'] and 'source' not in result
    else:
        assert result['content'] == secondary
        assert result['source'] == 'QWEN3_ENGLISH_LEARNING_CONTEXT_REVIEW'
    assert original['content'] == primary and '_learningAcousticDiagnostic' not in original


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['天天写。','今天写。'])
async def test_real_daily_writing_statement_is_not_a_spelling_alias_or_repeat_request(text):
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._english_learning=SimpleNamespace(read_speech=lambda _:None)
    async def read(*args,**kwargs):return {'status':'SPEECH','text':text}
    provider._optional_native=read
    original={'content':text,'event':'Speech'}
    result=await provider._recognize_english_learning(bytes(32000),original,snapshot())
    assert result['content']==text and '_learningControlUnclear' not in result
    assert result['_learningAcousticDiagnostic']['status']!='CONFIRMED'
    assert not confirmed_english_control('天天写','听拼读')
    assert not confirmed_english_control('天天写','拼写')
    assert not confirmed_english_control('天天写','不要听拼写')
    assert not english_control_candidate('天天写',snapshot(query='明天'))
    assert not english_control_candidate('天天写',snapshot(speaking=True))
    assert not english_control_candidate(text,snapshot(speaking=True),allow_playback=True)


@pytest.mark.asyncio
async def test_conflicting_daily_writing_readback_asks_again_without_inventing_a_command():
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._english_learning=SimpleNamespace(read_speech=lambda _:None)
    async def read(*args,**kwargs):return {'status':'SPEECH','text':'请填写。'}
    provider._optional_native=read
    result=await provider._recognize_english_learning(bytes(64000),{'content':'今天写。','event':'Speech'},snapshot())
    assert result['content']=='今天写。' and decide_input(result,snapshot()).action=='REPEAT'


@pytest.mark.parametrize('text', [
    '不要听拼读', '不要听拼写', '我不想听拼写', '别听拼读', '停止拼读',
    '听听写', '听写', '听音乐', '听录音', '听拼图', '听声音', '听回音',
    '听拼音', '听拼读是什么意思', '他说“听拼读”', '“听拼写”', '只有听拼读',
    '我想读', '天天读', '今天读', '给我读', '我爱读', '我想写', 'cat',
])
@pytest.mark.asyncio
async def test_negations_other_audio_and_narratives_never_reach_context_model(text):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    provider._english_learning = SimpleNamespace(read_speech=lambda _: None)
    async def unexpected(*args, **kwargs): pytest.fail('Semantic boundary reached contextual decoder')
    provider._optional_native = unexpected
    original = {'content': text, 'event': 'Speech'}
    assert not english_control_candidate(text, snapshot())
    assert await provider._recognize_english_learning(bytes(32000), original, snapshot()) is original


@pytest.mark.parametrize('primary,secondary', [
    ('听拼读', '听拼写'), ('听拼写', '听拼读'), ('听偏写', '拼写'),
    ('只有听拼读', '听拼读'), ('听偏写', '不要听拼写'),
    ('听偏写', '我今天很难过'), ('听偏写', '英语词典：拼读、拼写、发音。'),
    ('听听写', '听拼写'), ('我想读', '听拼读'), ('听音乐', '听拼读'),
])
def test_review_cannot_drop_words_change_valid_action_or_supply_chat(primary, secondary):
    assert not confirmed_english_control(primary, secondary)


@pytest.mark.parametrize('failure', ['busy', 'timeout', 'unavailable', 'empty', 'echo-context'])
@pytest.mark.asyncio
async def test_uncertain_short_control_keeps_word_and_original_text_without_chat(failure):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    provider._english_learning = SimpleNamespace(read_speech=lambda _: None)
    async def read(*args, **kwargs):
        if failure == 'timeout': raise asyncio.TimeoutError()
        return {'status': failure.upper(), 'text': ''} if failure != 'echo-context' else {
            'status': 'SPEECH', 'text': '英语词典：拼读、拼写、发音。'}
    async def unexpected(*args, **kwargs): pytest.fail('Unclear control escaped into another route')
    provider._optional_native = read
    provider._recognize_chinese_learning = unexpected
    provider.enrich_lookup = unexpected
    original = {'content': '听偏写', 'event': 'Speech'}
    result = await provider._finalize_listening(bytes(32000), original, snapshot())
    assert result['content'] == original['content']
    assert decide_input(result, snapshot()).reason == 'LEARNING_CONTROL_UNCLEAR'


@pytest.mark.parametrize('mode,speaking', [
    ({'kind': 'dictionary', 'query': '明天'}, False),
    ({'kind': 'dictionary', 'query': 'apple'}, True),
    ({'kind': 'lesson', 'asrLanguage': 'zh'}, False),
    ({'kind': 'reading', 'title': 'apple'}, False),
])
def test_other_recording_contexts_cannot_borrow_english_dictionary_hint(mode, speaking):
    captured = capture_playback(SimpleNamespace(education_mode=mode, client_is_speaking=speaking))
    assert not english_control_candidate('听偏写', captured)


@pytest.mark.asyncio
async def test_playback_context_alone_cannot_create_spelling_without_independent_readers(monkeypatch):
    from core.providers.asr import fun_local
    from core.utils.speech_input import remember_playback
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'; provider.fast_stop = False
    generic = SimpleNamespace(read_speech=lambda _: None)
    contextual = SimpleNamespace(read_speech=lambda _: None)
    provider._english_lookup = SimpleNamespace(verifier=generic)
    provider._english_learning = contextual
    pcm = bytes(96000)
    async def generate(audio, probe, multilingual):
        assert audio is pcm
        return [{'text': '听偏写。'}]
    provider._bounded_generate = generate
    monkeypatch.setattr(fun_local, 'lang_tag_filter', lambda t: {'content': t, 'event': 'Speech'})
    calls = []
    async def read(operation, audio):
        calls.append(operation)
        assert audio is pcm and operation == contextual.read_speech
        return {'status': 'SPEECH', 'text': '听拼写。'}
    provider._optional_native = read
    conn = SimpleNamespace(interruption_mode='asr', client_is_speaking=True, sentence_id='old-reply',
        education_mode={'kind': 'dictionary', 'query': 'apple'})
    remember_playback(conn, '你今天想学什么？')
    result = await provider._recognize_complete(pcm, playback=capture_playback(conn))
    assert result['content'] == '听偏写。' and len(calls) == 1
    assert result['_playbackUncertain'] and decide_input(result,capture_playback(conn)).action=='IGNORE'


@pytest.mark.parametrize('status', ['NO_TRANSCRIPT', 'BUSY', 'UNAVAILABLE'])
@pytest.mark.asyncio
async def test_unverified_isolated_letter_keeps_original_words_and_cannot_start_chat(status):
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(analyze=lambda *args:None)
    async def analyze(*args,**kwargs):
        return None, {'status':'ISOLATED_LETTER_UNVERIFIED','bilingualStatus':status}
    provider._optional_native=analyze
    original={'content':'I.','event':'Speech','language':'en'}
    result=await provider.enrich_lookup(bytes(108800),original)
    assert result['content']=='I.' and original=={'content':'I.','event':'Speech','language':'en'}
    assert decide_input(result,snapshot()).action==('IGNORE' if status=='NO_TRANSCRIPT' else 'REPEAT')
    assert decide_input(result,snapshot(speaking=True)).action=='IGNORE'


@pytest.mark.asyncio
async def test_isolated_letter_is_not_promoted_when_optional_decoder_is_missing_or_throws():
    provider=object.__new__(ASRProvider);original={'content':'I.','event':'Speech'}
    assert (await provider.enrich_lookup(bytes(32000),original))['_isolatedLetterUnclear']
    provider._english_lookup=SimpleNamespace(analyze=lambda *args:None)
    async def fail(*args,**kwargs):raise RuntimeError('decoder unavailable')
    provider._optional_native=fail
    assert (await provider.enrich_lookup(bytes(32000),original))['_isolatedLetterUnclear']


@pytest.mark.parametrize('event', ['Noise', 'BGM', 'Music'])
@pytest.mark.asyncio
async def test_background_event_cannot_be_promoted_to_command(event):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    provider._english_learning = SimpleNamespace(read_speech=lambda _: None)
    async def unexpected(*args, **kwargs): pytest.fail('Non-speech reached contextual decoder')
    provider._optional_native = unexpected
    original = {'content': '听偏写', 'event': event}
    assert await provider._recognize_english_learning(bytes(32000), original, snapshot()) is original


@pytest.mark.parametrize('primary,secondary', [('听拼写','听听写'),('听拼写','天天写'),
    ('听拼写','不要听拼写'),('听拼读','听音乐'),('听拼写','听拼读'),('听拼读','听拼读是什么意思')])
@pytest.mark.asyncio
async def test_complete_competing_readback_prevents_a_false_positive_primary_control(primary,secondary):
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._english_learning=SimpleNamespace(read_speech=lambda _:None)
    async def read(*args,**kwargs):return {'status':'SPEECH','text':secondary}
    provider._optional_native=read
    original={'content':primary,'event':'Speech'}
    result=await provider._recognize_english_learning(bytes(64000),original,snapshot())
    assert result['content']==primary and original=={'content':primary,'event':'Speech'}
    decision=decide_input(result,snapshot())
    assert (decision.action,decision.reason)==('REPEAT','LEARNING_CONTROL_UNCLEAR')


@pytest.mark.parametrize('secondary', ['请听拼写。','拼写'])
@pytest.mark.asyncio
async def test_same_valid_action_with_a_polite_prefix_does_not_become_a_conflict(secondary):
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._english_learning=SimpleNamespace(read_speech=lambda _:None)
    async def read(*args,**kwargs):return {'status':'SPEECH','text':secondary}
    provider._optional_native=read
    result=await provider._recognize_english_learning(bytes(64000),{'content':'听拼写','event':'Speech'},snapshot())
    assert decide_input(result,snapshot()).action=='ACCEPT'
