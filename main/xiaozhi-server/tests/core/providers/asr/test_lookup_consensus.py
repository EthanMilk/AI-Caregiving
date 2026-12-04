from types import SimpleNamespace
import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.learning_command_review import confirmed_lookup_consensus, explicit_lookup_target
from core.utils.speech_decision import decide_input


@pytest.mark.parametrize('text,target', [('请帮我查询明片。','明片'), ('我想查一下西湖','西湖'),
    ('请不要查询明天',None), ('我不想查一下西湖',None), ('只有查询明天',None),
    ('请帮我查询apple',None), ('请查询'+'明'*17,None)])
def test_polite_lookup_frame_preserves_negation_and_target_bounds(text,target):
    assert explicit_lookup_target(text) == target


@pytest.mark.parametrize('primary,second,third,expected', [
    ('请帮我查询明片。','请帮我查询明天','请帮我查询明天。',True),
    ('查询西胡','查询西湖','查询西湖',True),
    ('查询名片','查询明天','查询明天',False),
    ('查询明片','查询明天','查询影片',False),
    ('请帮我查询明片','查询明天','查询明天',False),
    ('不要查询明片','查询明天','查询明天',False),
    ('只有查询明片','查询明天','查询明天',False),
    ('查询明片是什么意思','查询明天','查询明天',False),
    ('查询明','查询名','查询名',False),
    ('查询明片','查询明片','查询明片',False),
    ('查询明片','查询明天','',False),
])
def test_consensus_needs_two_complete_identical_reads_and_only_one_changed_character(primary,second,third,expected):
    assert confirmed_lookup_consensus(primary,second,third) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize('third,expected', [('请帮我查询明天。',True),('请帮我查询影片',False),
    ('查询明天',False),('不要查询明天',False),('',False),('TIMEOUT',False)])
async def test_whole_pcm_two_reader_consensus_or_explicit_repeat(third,expected):
    provider=object.__new__(ASRProvider)
    bilingual=SimpleNamespace(read_speech=lambda _:None)
    chinese=SimpleNamespace(read_speech=lambda _:None)
    provider._english_lookup=SimpleNamespace(verifier=bilingual)
    provider._chinese_learning=chinese
    pcm=b'\x10\x01'*32000;seen=[]
    async def decode(function,value,timeout):
        assert value is pcm and timeout==2.5
        seen.append(function)
        if function==bilingual.read_speech:return {'status':'SPEECH','text':'请帮我查询明天。'}
        assert function==chinese.read_speech
        if third=='TIMEOUT':raise TimeoutError()
        return {'status':'SPEECH','text':third}
    provider._optional_native=decode
    original={'content':'请帮我查询明片。','event':'Speech','language':'zh'}
    result=await provider._review_lookup_target(pcm,original)
    assert len(seen)==2
    assert original['content']=='请帮我查询明片。' and '_lookupTargetUnclear' not in original
    assert result['content']==('请帮我查询明天。' if expected else original['content'])
    assert decide_input(result,SimpleNamespace()).action==('ACCEPT' if expected else 'REPEAT')
    assert result['_learningAcousticDiagnostic']['status']==('CONSENSUS' if expected else 'UNRESOLVED')


@pytest.mark.asyncio
async def test_lookup_does_not_decode_chinese_twice_before_the_target_review():
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._chinese_learning=SimpleNamespace(read_speech=lambda _:None)
    async def unexpected(*args,**kwargs):pytest.fail('Lookup entered the short-control reader')
    provider._optional_native=unexpected
    original={'content':'请帮我查询明片。','event':'Speech'}
    assert await provider._recognize_chinese_learning(bytes(32000),original,
        SimpleNamespace(client_is_speaking=False,dictionary_query='明天')) is original


@pytest.mark.parametrize('primary,secondary,third,confirmed',[
    ('查汉字，今天的今今天的今怎么写？','查汉字：今天的“金”，今天的“金”怎么写？','查汉字今天的今今天的今怎么写',True),
    ('查汉字今天的今。','查汉字“金”的“金”。','查汉字今天的今',True),
    ('查询西湖','查询：“西胡”','查询西湖。',True),
    ('查询西湖','查询今天的金今天的金怎么写','查询西湖',False),
    ('查询今天的今。','查询今天的新闻。','查询今天的今',True),
    ('查询明天的明','查询明天的新闻','查询明天的明',True),
    ('查询今天的今','查询今天的今不要','查询今天的今',False),
    ('查询今天的今','不要查询今天的新闻','查询今天的今',False),
    ('查询今天的今','查询今天的新闻','查询今天的金',False),
    ('查询今天的金','查询今天的新闻','查询今天的金',False),
    ('查询今天的今','查询今天的新闻','TIMEOUT',False),
    ('查询西湖','查询：不要西湖','查询西湖',False),
    ('查询西湖','查询西胡','查询西湖不要',False),
    ('查询明','查询：“名”','查询明',False),
    ('查询西湖不要','查询西湖','查询西湖',False),
])
@pytest.mark.asyncio
async def test_two_complete_reads_keep_words_and_boundaries_when_comparing_formatted_text(primary,secondary,third,confirmed):
    provider=object.__new__(ASRProvider)
    bilingual=SimpleNamespace(read_speech=lambda _:None)
    chinese=SimpleNamespace(read_speech=lambda _:None)
    provider._english_lookup=SimpleNamespace(verifier=bilingual);provider._chinese_learning=chinese
    pcm=b'\x10\x01'*32000
    async def decode(function,value,timeout):
        assert value is pcm and timeout==2.5
        return {'status':'SPEECH','text':secondary if function==bilingual.read_speech else third}
    provider._optional_native=decode
    original={'content':primary,'event':'Speech','language':'zh'}
    result=await provider._review_lookup_target(pcm,original)
    assert result['content']==primary
    assert (result.get('_lookupTargetUnclear') is not True) is confirmed
    assert 'source' not in result
