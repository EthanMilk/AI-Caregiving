import asyncio
from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.speech_decision import decide_input


def page(query='apple', speaking=False):
    return SimpleNamespace(dictionary_query=query, client_is_speaking=speaking)


def provider():
    instance=object.__new__(ASRProvider);instance.language='zh'
    instance._english_learning=SimpleNamespace(read_speech=lambda _:None)
    instance._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _:None))
    return instance


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,context,unprompted',[
    ('听拼读。','听听读。','听拼读'),
    ('听拼读。','每一个单词。','听拼读。'),
    ('听拼写。','拼天写。','听拼写。'),
    ('听听读。','听拼读。','听听读。'),
])
async def test_two_matching_complete_reads_keep_original_words_despite_context_bias(primary,context,unprompted):
    instance=provider();pcm=b'\x01\x08'*32000;calls=[]
    async def read(operation,audio,timeout):
        assert audio is pcm
        calls.append(operation)
        if operation is instance._english_learning.read_speech:
            assert timeout==3.5
            return {'status':'SPEECH','text':context}
        assert operation is instance._english_lookup.verifier.read_speech and timeout==2.5
        return {'status':'SPEECH','text':unprompted}
    instance._optional_native=read
    async def unexpected(*args,**kwargs):pytest.fail('Complete two-model agreement escaped into later review')
    instance._recognize_chinese_learning=unexpected;instance.enrich_lookup=unexpected
    original={'content':primary,'event':'Speech'}
    result=await instance._finalize_listening(pcm,original,page())
    assert result['content']==primary and result['source']=='UNPROMPTED_PRIMARY_CONTROL_AGREEMENT'
    assert result['_learningAcousticDiagnostic']['contextReadback']==context
    assert result['_learningAcousticDiagnostic']['secondary']==unprompted
    assert result['_learningAcousticDiagnostic']['wholeOriginalTranscriptRetained']
    assert original=={'content':primary,'event':'Speech'} and len(calls)==2
    assert decide_input(result,page()).action=='ACCEPT'


@pytest.mark.asyncio
@pytest.mark.parametrize('context',[
    '不要听拼读。','听拼读是什么意思？','听听写。','听音乐。','听拼写。',
    '我想听故事。','他说“听拼读”。',
])
async def test_explicit_context_counterevidence_is_never_erased_by_another_vote(context):
    instance=provider()
    async def unexpected(*args,**kwargs):pytest.fail('Explicit competing context must keep existing conflict handling')
    instance._optional_native=unexpected
    result=await instance._review_original_english_control(bytes(64000),{'content':'听拼读','event':'Speech'},page(),context)
    assert result is None


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['不要听拼读。','听听写。','听音乐。','听拼写。','听拼读是什么意思？'])
async def test_complete_unprompted_counterevidence_blocks_action(text):
    instance=provider()
    async def read(*args,**kwargs):return {'status':'SPEECH','text':text}
    instance._optional_native=read
    original={'content':'听拼读。','event':'Speech'}
    result=await instance._review_original_english_control(bytes(64000),original,page(),'听听读。')
    assert result['content']==original['content'] and result['_learningControlUnclear']
    assert decide_input(result,page()).action=='REPEAT'


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['听偏读。','听拼写。啦','拼图','天天读'])
async def test_disagreement_is_not_normalized_or_shortened_into_a_new_transcript(text):
    instance=provider()
    async def read(*args,**kwargs):return {'status':'SPEECH','text':text}
    instance._optional_native=read
    original={'content':'听拼读。','event':'Speech'}
    result=await instance._review_original_english_control(bytes(64000),original,page(),'听听读。')
    if result is not None:
        assert result.get('_learningControlUnclear') and result['content']==original['content']
    assert original=={'content':'听拼读。','event':'Speech'}


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,query,speaking,event',[
    ('听偏读','apple',False,'Speech'),('擎天柱','apple',False,'Speech'),
    ('听听写','apple',False,'Speech'),('不要听拼读','apple',False,'Speech'),
    ('听拼读','今',False,'Speech'),('听拼读','apple',True,'Speech'),
    ('听拼读','apple',False,'Noise'),
])
async def test_new_agreement_never_repairs_unheard_words_or_borrows_another_page(primary,query,speaking,event):
    instance=provider()
    async def unexpected(*args,**kwargs):pytest.fail('Out-of-scope audio reached the unprompted verifier')
    instance._optional_native=unexpected
    assert await instance._review_original_english_control(bytes(64000),{'content':primary,'event':event},page(query,speaking),'听听读') is None


@pytest.mark.asyncio
@pytest.mark.parametrize('failure',['BUSY','UNAVAILABLE','NO_TRANSCRIPT','timeout'])
async def test_optional_failure_preserves_the_existing_review_path(failure):
    instance=provider()
    async def read(*args,**kwargs):
        if failure=='timeout':raise asyncio.TimeoutError()
        return {'status':failure}
    instance._optional_native=read
    original={'content':'听拼读。','event':'Speech'}
    assert await instance._review_original_english_control(bytes(64000),original,page(),'听听读。') is None
    assert original=={'content':'听拼读。','event':'Speech'}
