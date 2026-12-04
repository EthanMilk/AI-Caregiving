from types import SimpleNamespace
import pytest
from core.utils.learning_command_review import review_scope, confirmed_review, explicit_lookup_target, uncertain_pinyin_request
from core.utils.speech_input import capture_playback
from core.providers.asr.fun_local import ASRProvider


@pytest.mark.parametrize('text', ['查汉字，今天的“今”。', '查汉字“今天的今”。',
    '查汉字今天的「今」', '查汉字今天的『今』', '查汉字今天的\"今\"'])
def test_decoder_quotes_inside_an_explicit_lookup_do_not_create_a_word_disagreement(text):
    assert explicit_lookup_target(text)==explicit_lookup_target('查汉字今天的今')=='今天的今'


@pytest.mark.parametrize('text', ['“查汉字今天的今”', '不要查汉字今天的“今”',
    '查汉字今天的“今', '查汉字今天的“今」', '他说“查汉字今天的今”',
    '查汉字“今天的“今””'])
def test_quotes_cannot_remove_a_negation_or_promote_a_quoted_command(text):
    assert explicit_lookup_target(text) is None


@pytest.mark.asyncio
async def test_same_lookup_with_decoder_added_quotes_keeps_the_original_microphone_transcript():
    provider=object.__new__(ASRProvider)
    pcm=b'\x01\x00'*16000
    def read(audio):
        assert audio is pcm
        return {'status':'SPEECH','text':'查汉字，今天的“今”。'}
    async def decode(fn,*args,**kwargs):return fn(*args)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=read))
    provider._optional_native=decode
    original={'content':'查汉字今天的今。','language':'zh','event':'Speech'}
    result=await provider._review_lookup_target(pcm,original)
    assert result['content']==original['content']
    assert not result.get('_lookupTargetUnclear')
    assert result['_learningAcousticDiagnostic']['status']=='AGREED'


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,secondary,third,confirmed', [
    ('查询明天','查询明片','查询明天',True),
    ('查汉字今天的今','查汉字“今天的金”','查汉字今天的“今”',True),
    ('查汉字明','查汉字名','查汉字明',False),
    ('查询明天','不要查询明天','查询明天',False),
    ('查询明天','查询明片','“查询明天”',False),
    ('查询明天','查询明片','不要查询明天',False),
    ('查询明天','查询不明天','查询明天',False),
])
async def test_two_complete_reads_can_support_primary_without_erasing_boundaries(primary,secondary,third,confirmed):
    provider=object.__new__(ASRProvider);pcm=b'\x01\x00'*32000;calls=[]
    def second(audio):
        assert audio is pcm;calls.append('second');return {'status':'SPEECH','text':secondary}
    def last(audio):
        assert audio is pcm;calls.append('third');return {'status':'SPEECH','text':third}
    async def decode(fn,*args,**kwargs):return fn(*args)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=second))
    provider._chinese_learning=SimpleNamespace(read_speech=last);provider._optional_native=decode
    original={'content':primary,'language':'zh','event':'Speech'}
    result=await provider._review_lookup_target(pcm,original)
    assert calls==['second','third'] and result['content']==primary
    assert bool(result.get('_lookupTargetUnclear')) is not confirmed
    if confirmed:assert result['_learningAcousticDiagnostic']['status']=='PRIMARY_CONFIRMED'


def snapshot(query='cat', speaking=False):
    return SimpleNamespace(dictionary_query=query, client_is_speaking=speaking)


@pytest.mark.asyncio
@pytest.mark.parametrize('review', [
    {'status': 'SPEECH', 'text': '听偏写。'}, {'status': 'BUSY'},
    {'status': 'UNAVAILABLE'}, {'status': 'SPEECH', 'text': ''},
])
async def test_unresolved_english_listen_request_keeps_word_and_never_escapes_to_chat(review):
    from core.utils.speech_decision import decide_input
    provider = object.__new__(ASRProvider)
    provider._english_lookup = SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _: None))
    async def read(*args, **kwargs): return review
    async def unexpected(*args, **kwargs): pytest.fail('Unclear control escaped to lookup or chat')
    provider._optional_native = read
    provider.enrich_lookup = unexpected
    original = {'content': '听偏写。', 'language': 'zh', 'event': 'Speech'}
    result = await provider._finalize_listening(bytes(32000), original, snapshot('apple'))
    assert result['content'] == original['content']
    assert '_learningControlUnclear' not in original
    assert decide_input(result, snapshot('apple')).reason == 'LEARNING_CONTROL_UNCLEAR'


@pytest.mark.asyncio
@pytest.mark.parametrize('secondary', ['这个单词怎么拼写？', '这个三词怎么拼写？', ''])
async def test_unclear_demo_reference_uses_complete_audio_or_retains_current_word(secondary):
    from core.utils.speech_decision import decide_input
    provider = object.__new__(ASRProvider)
    pcm = bytes(64000)
    provider._english_lookup = SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _: None))
    async def read(operation, audio, timeout):
        assert audio is pcm
        return {'status': 'SPEECH', 'text': secondary}
    async def unexpected(*args, **kwargs): pytest.fail('Unclear reference escaped to a new lookup')
    provider._optional_native = read
    provider.enrich_lookup = unexpected
    original = {'content': '这个三词怎么拼写？', 'event': 'Speech'}
    result = await provider._review_learning_control(pcm, original, snapshot('evidence'))
    if secondary == '这个单词怎么拼写？':
        assert result['content'] == secondary and not result.get('_learningControlUnclear')
    else:
        assert result['content'] == original['content']
        assert decide_input(result, snapshot('evidence')).reason == 'LEARNING_CONTROL_UNCLEAR'


@pytest.mark.parametrize('text', [
    '听拼读', '听拼写', '不要听拼写', '听拼写是什么意思', '他说听拼读',
    '听音乐', '听录音', '听听写不是我的意思', '我今天想写作',
])
def test_english_clarification_preserves_clear_requests_and_semantic_boundaries(text):
    from core.utils.learning_command_review import uncertain_english_pronunciation
    assert not uncertain_english_pronunciation(text, 'english')


@pytest.mark.parametrize('text', ['听听音。', '听评音', '请帮我听听音'])
def test_unclear_pronunciation_is_only_a_repeat_candidate_in_a_chinese_dictionary(text):
    assert uncertain_pinyin_request(text, 'chinese')
    assert not uncertain_pinyin_request(text, 'english')
    assert not uncertain_pinyin_request(text, None)


@pytest.mark.parametrize('text', ['听拼音', '读拼音', '请听拼音', '听录音', '听音乐',
    '听声音', '听回音', '请帮我听录音', '不要听拼音', '我不想听拼音',
    '听拼音是什么意思', '我听拼音学习', '听听音不是我的意思'])
def test_repeat_candidate_does_not_claim_clear_controls_negations_or_other_audio_requests(text):
    assert not uncertain_pinyin_request(text, 'chinese')


@pytest.mark.asyncio
@pytest.mark.parametrize('review', [{'status':'SPEECH','text':'听听音。'}, {'status':'BUSY'},
    {'status':'UNAVAILABLE'}, {'status':'SPEECH','text':''}])
async def test_unresolved_pronunciation_keeps_original_and_stops_before_chat_or_english_lookup(review):
    from core.utils.speech_decision import decide_input
    provider=object.__new__(ASRProvider)
    pcm=b'\x10\x01'*16000
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None))
    async def decode(function,value,timeout):
        assert value is pcm and timeout==2.5
        return review
    async def unexpected(*args,**kwargs):pytest.fail('Unresolved pronunciation escaped to English lookup')
    provider._optional_native=decode;provider.enrich_lookup=unexpected
    original={'content':'听听音。','language':'zh'}
    result=await provider._finalize_listening(pcm,original,snapshot('明天'))
    assert result['content']==original['content'] and '_learningControlUnclear' not in original
    decision=decide_input(result,snapshot('明天'))
    assert (decision.action,decision.reason)==('REPEAT','LEARNING_CONTROL_UNCLEAR')


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['missing','timeout','busy','unavailable'])
async def test_pronunciation_review_failures_request_repeat_without_changing_words(failure):
    from core.utils.recognition_budget import RecognitionBusy
    from core.utils.speech_decision import decide_input
    provider=object.__new__(ASRProvider)
    provider._english_lookup=(SimpleNamespace() if failure=='missing' else
        SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None)))
    async def fail(*args,**kwargs):
        if failure=='timeout':raise TimeoutError()
        if failure=='busy':raise RecognitionBusy()
        raise RuntimeError('offline')
    provider._optional_native=fail
    original={'content':'听听音。','language':'zh'}
    result=await provider._review_learning_control(bytes(32000),original,snapshot('明天'))
    assert result['content']==original['content']
    assert decide_input(result,snapshot('明天')).reason=='LEARNING_CONTROL_UNCLEAR'


@pytest.mark.asyncio
async def test_exact_independent_pronunciation_read_still_confirms_without_a_text_alias():
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None))
    async def decode(*args,**kwargs):return {'status':'SPEECH','text':'听拼音。'}
    provider._optional_native=decode
    original={'content':'听听音。','language':'zh'}
    result=await provider._review_learning_control(bytes(32000),original,snapshot('明天'))
    assert result['content']=='听拼音。' and not result.get('_learningControlUnclear')
    assert result['_learningAcousticDiagnostic']['status']=='CONFIRMED'
    assert original['content']=='听听音。'


@pytest.mark.asyncio
@pytest.mark.parametrize('event',['BGM','Noise','Music'])
async def test_same_unclear_background_event_is_not_promoted_to_a_learning_repeat(event):
    from core.utils.speech_decision import decide_input
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None))
    async def decode(*args,**kwargs):return {'status':'SPEECH','text':'听听音。'}
    provider._optional_native=decode
    original={'content':'听听音。','language':'zh','event':event}
    result=await provider._review_learning_control(bytes(32000),original,snapshot('明天'))
    assert result['event']==event and not result.get('_learningControlUnclear')
    assert decide_input(result,snapshot('明天')).action=='IGNORE'


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['听拼音。','读拼音。','下个字。','下一段。','下一题。','请重播拼音。'])
async def test_correct_short_learning_controls_never_become_english_candidates(text):
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(analyze=lambda *args:None)
    async def unexpected(*args,**kwargs):
        pytest.fail('Exact learning command was sent to the English candidate decoder')
    provider._optional_native=unexpected
    original={'content':text,'language':'zh'}
    assert await provider.enrich_lookup(bytes(32000),original) is original


@pytest.mark.asyncio
@pytest.mark.parametrize('kind,hint,speaking,probe,expected',[
    ('lesson','zh',False,False,'4分之1。'),
    ('lesson','auto',False,False,'Good Jamie.'),
    ('dictionary','zh',False,False,'Good Jamie.'),
    ('lesson','zh',True,False,'Good Jamie.'),
    ('lesson','zh',False,True,'Good Jamie.'),
])
async def test_only_captured_chinese_math_context_uses_configured_primary_language(kind,hint,speaking,probe,expected):
    provider=object.__new__(ASRProvider)
    provider.fast_stop=False;provider.language='zh'
    provider._english_lookup=SimpleNamespace()
    pcm=b'\x20\x01'*24000
    async def recognize(value, speculative, multilingual):
        assert value is pcm
        return [{'text':'<|en|><|NEUTRAL|><|Speech|><|withitn|>Good Jamie.' if multilingual
                       else '<|zh|><|NEUTRAL|><|Speech|><|withitn|>4分之1。'}]
    provider._bounded_generate=recognize
    conn=SimpleNamespace(client_is_speaking=speaking,education_mode={'kind':kind,'asrLanguage':hint})
    captured=capture_playback(conn)
    conn.education_mode={'kind':'lesson','asrLanguage':'auto'}
    result=await provider._recognize_complete(pcm,probe=probe,playback=captured)
    assert result['content']==expected


def test_scoped_unrecognized_control_requires_independent_exact_acoustic_command():
    assert review_scope('这个单词怎么批读？', snapshot()) == 'english'
    assert confirmed_review('这个单词怎么批读？', '这个单词怎么拼读？', 'english')
    assert review_scope('听这个字的原音。', snapshot('明')) == 'chinese'
    assert confirmed_review('听这个字的原音。', '听这个字的读音。', 'chinese')
    assert not confirmed_review('这个单词怎么批读？', '这个单词怎么批读？', 'english')
    assert not confirmed_review('填写', '听拼写', 'english')
    assert not confirmed_review('请再拼别一遍', '请再批别一遍', 'english')


def test_stroke_review_requires_dictionary_context_and_one_acoustically_confirmed_character():
    assert review_scope('看这个字的利顺。', snapshot('明天')) == 'chinese'
    assert confirmed_review('看这个字的利顺。', '看这个字的笔顺。', 'chinese')
    assert not confirmed_review('看这个字的利顺。', '听这个字的读音。', 'chinese')
    assert not confirmed_review('看这个字的利顺。', '看这个字的利顺。', 'chinese')
    assert review_scope('看这个字的利顺。', snapshot('')) is None
    assert review_scope('看这个字的利顺。', snapshot('cat')) is None
    assert review_scope('看这个字的利顺。', snapshot('明', speaking=True)) is None
    for text in ['看这个字的笔顺', '看一下笔顺', '不要看笔顺', '不看笔顺', '我喜欢这个字']:
        assert review_scope(text, snapshot('明')) is None


@pytest.mark.asyncio
async def test_stroke_review_uses_whole_pcm_without_supplying_expected_words():
    provider=object.__new__(ASRProvider)
    pcm=b'\x10\x01'*32000
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None))
    async def decode(function,value,timeout):
        assert value is pcm and timeout==2.5
        return {'status':'SPEECH','text':'看这个字的笔顺。'}
    provider._optional_native=decode
    original={'content':'看这个字的利顺。','language':'zh'}
    result=await provider._review_learning_control(pcm,original,snapshot('明天'))
    assert result['content']=='看这个字的笔顺。'
    assert result['_learningAcousticDiagnostic']['status']=='CONFIRMED'
    assert original['content']=='看这个字的利顺。'


@pytest.mark.parametrize('text', ['听拼写', '听拼读', '不要拼读', '这个单词不是批读',
    '好的英语怎么拼读', '猫的英语怎么拼读', '我想聊天', 'The.', '填写', '音量调到六十'])
def test_clear_requests_negations_word_meanings_and_chat_are_never_rewritten(text):
    assert review_scope(text, snapshot()) is None


def test_context_is_frozen_and_cannot_escape_dictionary_or_playback_boundaries():
    conn=SimpleNamespace(education_mode={'kind':'dictionary','query':'cat'})
    first=capture_playback(conn)
    conn.education_mode={'kind':'story','query':'cat'}
    second=capture_playback(conn)
    assert first.dictionary_query=='cat' and second.dictionary_query==''
    assert review_scope('这个单词怎么批读', first)=='english'
    assert review_scope('这个单词怎么批读', second) is None
    assert review_scope('这个单词怎么批读', snapshot(speaking=True)) is None


@pytest.mark.parametrize('query,utterance,scope,language', [
    ('明天', '看这个字的利顺。', 'chinese', 'zh'),
    ('apple', '这个单词怎么批读？', 'english', ''),
])
def test_dictionary_inside_a_lesson_retains_review_context_without_losing_course(query,utterance,scope,language):
    mode={'kind':'lesson','runId':'run','stepIndex':1,'asrLanguage':'zh','query':query}
    conn=SimpleNamespace(education_mode=mode)
    captured=capture_playback(conn)
    assert captured.dictionary_query==query
    assert captured.lesson_language==language
    assert review_scope(utterance,captured)==scope
    assert conn.education_mode is mode and mode['stepIndex']==1
    # Returning to the lesson must neither retain a stale lookup nor alter
    # audio which was already captured on the dictionary page.
    conn.education_mode={'kind':'lesson','asrLanguage':'zh'}
    resumed=capture_playback(conn)
    assert resumed.dictionary_query=='' and resumed.lesson_language=='zh'
    assert captured.dictionary_query==query and review_scope(utterance,captured)==scope


@pytest.mark.asyncio
async def test_english_lookup_inside_math_does_not_force_primary_decoder_to_chinese():
    provider=object.__new__(ASRProvider)
    provider.fast_stop=False;provider.language='zh'
    provider._english_lookup=SimpleNamespace()
    pcm=b'\x20\x01'*24000
    async def recognize(value, speculative, multilingual):
        assert value is pcm and multilingual and not speculative
        return [{'text':'<|en|><|NEUTRAL|><|Speech|><|withitn|>Apple.'}]
    provider._bounded_generate=recognize
    captured=capture_playback(SimpleNamespace(education_mode={
        'kind':'lesson','runId':'run','asrLanguage':'zh','query':'apple'}))
    result=await provider._recognize_complete(pcm,playback=captured)
    assert result['content']=='Apple.'


def test_lookup_onset_review_never_changes_the_query_or_strips_a_negation():
    assert review_scope('具查询明天。', snapshot('')) == 'lookup'
    assert confirmed_review('具查询明天。', '查询明天。', 'lookup')
    assert not confirmed_review('具查询明天。', '查询昨天。', 'lookup')
    assert not confirmed_review('具查询明天。', '阅读明天。', 'lookup')
    for text in ['查询明天', '不查询明天', '别查询明天', '不要查询明天', '没查一下明天',
                 '不想查询明天', '我想和你聊天', '想想查询明天']:
        assert review_scope(text, snapshot('')) is None
    assert review_scope('具查询明天', snapshot('', speaking=True)) is None
    assert not confirmed_review('不查询明天', '查询明天', 'lookup')


@pytest.mark.asyncio
async def test_provider_calls_real_audio_review_and_preserves_original_on_busy_or_disagreement():
    provider=object.__new__(ASRProvider)
    pcm=bytes(32000);seen=[]
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value: None))
    async def decode(function, value, timeout):
        assert value is pcm and timeout<=2.5
        seen.append(value)
        return {'status':'SPEECH','text':'这个单词怎么拼读？'}
    provider._optional_native=decode
    original={'content':'这个单词怎么批读？','language':'zh'}
    result=await provider._review_learning_control(pcm,original,snapshot())
    assert result['content']=='这个单词怎么拼读？' and original['content']=='这个单词怎么批读？'
    assert result['_learningAcousticDiagnostic']['primary']==original['content']
    assert len(seen)==1
    async def busy(*args,**kwargs):raise TimeoutError()
    provider._optional_native=busy
    assert await provider._review_learning_control(pcm,original,snapshot()) is original


@pytest.mark.asyncio
async def test_room_noise_needs_two_empty_decoders_not_just_an_uncertain_english_word():
    from core.utils.speech_decision import decide_input
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(analyze=lambda *args:None)
    async def both_empty(*args,**kwargs):
        return None, {'scope':'short','status':'NO_WORDS','bilingualStatus':'NO_TRANSCRIPT'}
    provider._optional_native=both_empty
    result=await provider.enrich_lookup(bytes(32000),{'content':'The.','language':'en'})
    assert result['_acousticNoWords']
    assert decide_input(result,snapshot()).action=='IGNORE'
    async def uncertain(*args,**kwargs):
        return None, {'scope':'short','status':'NO_WORDS','bilingualStatus':'UNRESOLVED'}
    provider._optional_native=uncertain
    result=await provider.enrich_lookup(bytes(32000),{'content':'The.','language':'en'})
    assert not result.get('_acousticNoWords') and result.get('englishUncertain')


@pytest.mark.asyncio
async def test_conflicting_dictionary_control_keeps_original_and_requests_clarification():
    from core.utils.speech_decision import decide_input
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value: None))
    async def conflicting(*args,**kwargs):return {'status':'SPEECH','text':'听音乐。'}
    provider._optional_native=conflicting
    original={'content':'听清了。','language':'zh'}
    result=await provider._review_learning_control(bytes(32000),original,snapshot('明天'))
    assert result['content']==original['content']
    assert decide_input(result,snapshot('明天')).reason=='LEARNING_CONTROL_UNCLEAR'
    async def agrees(*args,**kwargs):return {'status':'SPEECH','text':'听清了。'}
    provider._optional_native=agrees
    result=await provider._review_learning_control(bytes(32000),original,snapshot('明天'))
    assert not result.get('_learningControlUnclear')


@pytest.mark.parametrize('text', ['不要查询明天', '别查汉字明', '我不想查词',
    '明天会更好', '听拼音', '查询apple', '查询', '查询'+'明'*17])
def test_lookup_target_review_excludes_negations_non_requests_and_unbounded_targets(text):
    assert explicit_lookup_target(text) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('secondary,unclear', [
    ('查询明天。', True), ('查词明片。', False), ('不要查询明片。', True),
    ('听音乐。', True),
])
async def test_new_lookup_compares_complete_pcm_without_replacing_a_valid_but_wrong_word(secondary, unclear):
    from core.utils.speech_decision import decide_input
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value: None))
    pcm=b'\x10\x01'*32000
    async def decode(function,value,timeout):
        assert value is pcm and timeout==2.5
        return {'status':'SPEECH','text':secondary}
    provider._optional_native=decode
    original={'content':'查询明片。','language':'zh'}
    result=await provider._review_lookup_target(pcm,original)
    assert result['content']==original['content']
    assert bool(result.get('_lookupTargetUnclear')) is unclear
    assert decide_input(result,snapshot('')).action==('REPEAT' if unclear else 'ACCEPT')
    assert '_lookupTargetUnclear' not in original


@pytest.mark.asyncio
@pytest.mark.parametrize('size',[160002,229120,480000])
async def test_short_lookup_with_leading_room_speech_still_compares_the_whole_endpoint(size):
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None))
    pcm=bytes(size)
    async def decode(function,value,timeout):
        assert value is pcm and timeout==2.5
        return {'status':'SPEECH','text':'查询明天。'}
    provider._optional_native=decode
    original={'content':'查询第天。','language':'zh'}
    result=await provider._review_lookup_target(pcm,original)
    assert result['_lookupTargetUnclear'] and result['content']==original['content']
    assert result['_learningAcousticDiagnostic']['status']=='UNRESOLVED'


@pytest.mark.asyncio
async def test_all_optional_command_reviews_keep_the_shared_upper_audio_limit():
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None))
    async def unexpected(*args,**kwargs):pytest.fail('Oversized recording entered optional decoding')
    provider._optional_native=unexpected
    pcm=bytes(480002)
    first={'content':'查询第天。','language':'zh'}
    assert await provider._review_lookup_target(pcm,first) is first
    second={'content':'看这个字的利顺。','language':'zh'}
    assert await provider._review_learning_control(pcm,second,snapshot('明')) is second
    third={'content':'打开松下。','language':'zh'}
    assert await provider._review_reading_command(pcm,third,snapshot()) is third


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['dictionary','reading'])
async def test_known_control_review_uses_the_same_complete_endpoint_limit(kind):
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value:None))
    pcm=bytes(229120)
    corrected='看这个字的笔顺。' if kind=='dictionary' else '打开书架。'
    async def decode(function,value,**kwargs):
        assert value is pcm and kwargs.get('timeout',2.5)==2.5
        return {'status':'SPEECH','text':corrected}
    provider._optional_native=decode
    original={'content':'看这个字的利顺。' if kind=='dictionary' else '打开松下。','language':'zh'}
    result=(await provider._review_learning_control(pcm,original,snapshot('明')) if kind=='dictionary'
            else await provider._review_reading_command(pcm,original,snapshot()))
    assert result['content'].rstrip('。')==corrected.rstrip('。') and original['content']!=corrected


@pytest.mark.asyncio
async def test_lookup_target_review_preserves_availability_and_does_not_promote_bgm():
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value: None))
    original={'content':'查询明天。','event':'BGM','language':'zh'}
    async def decode(*args,**kwargs):return {'status':'SPEECH','text':'查询明天。'}
    provider._optional_native=decode
    result=await provider._review_lookup_target(bytes(32000),original)
    assert result['event']=='BGM' and not result.get('_lookupTargetUnclear')
    for review in [{'status':'SPEECH','text':''},{'status':'BUSY'},{'status':'UNAVAILABLE'}]:
        async def unavailable(*args,**kwargs):return review
        provider._optional_native=unavailable
        assert await provider._review_lookup_target(bytes(32000),original) is original
    async def timeout(*args,**kwargs):raise TimeoutError()
    provider._optional_native=timeout
    assert await provider._review_lookup_target(bytes(32000),original) is original


@pytest.mark.asyncio
async def test_only_final_listening_recognition_reviews_a_new_lookup_target():
    provider=object.__new__(ASRProvider)
    provider.fast_stop=False;provider.language='auto'
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda value: None))
    pcm=bytes(32000);calls=[]
    async def primary(*args,**kwargs):return [{'text':'<|zh|><|NEUTRAL|><|Speech|><|withitn|>查询明片。'}]
    async def secondary(function,value,timeout):
        calls.append(value);return {'status':'SPEECH','text':'查询明天。'}
    provider._bounded_generate=primary;provider._optional_native=secondary
    playback=capture_playback(SimpleNamespace(client_is_speaking=False))
    preview=await provider._recognize_complete(pcm,probe=True,playback=playback)
    assert not calls and not preview.get('_lookupTargetUnclear')
    final=await provider._recognize_complete(pcm,playback=playback)
    assert calls==[pcm] and final['_lookupTargetUnclear']
    reused=await provider.finalize_preview(pcm,preview,playback)
    assert calls==[pcm,pcm] and reused['_lookupTargetUnclear']
