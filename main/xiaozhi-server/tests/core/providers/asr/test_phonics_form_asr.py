import asyncio
import threading
from types import SimpleNamespace
import numpy as np
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.phonics_form_asr import PhonicsFormRecognizer
from core.utils.speech_decision import decide_input


def page(query='apple',speaking=False):
    return SimpleNamespace(dictionary_query=query,client_is_speaking=speaking)


def provider():
    item=object.__new__(ASRProvider);item.language='zh'
    item._phonics_form_reader=SimpleNamespace(read_speech=lambda _:None)
    item._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _:None))
    item._english_learning=SimpleNamespace(read_speech=lambda _:None)
    return item


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,context,other',[
    ('听偏读。','听听读。','听听读。'),('听天读。','听听读。','听拼读。'),
])
async def test_complete_unprompted_phonics_read_supplies_only_a_form_actually_decoded(primary,context,other):
    item=provider();pcm=b'\x10\x01'*32000;calls=[]
    async def read(operation,audio,timeout):
        assert audio is pcm;calls.append(operation)
        if operation is item._english_lookup.verifier.read_speech:
            assert timeout==2.5;return {'status':'SPEECH','text':other}
        assert operation is item._phonics_form_reader.read_speech and timeout==3.
        return {'status':'SPEECH','text':'听拼读。'}
    item._optional_native=read;original={'content':primary,'event':'Speech'}
    result=await item._review_phonics_form(pcm,original,page(),context)
    assert result['content']=='听拼读。' and result['source']=='INDEPENDENT_PHONICS_FORM_REVIEW'
    assert result['_learningAcousticDiagnostic']['primary']==primary
    assert result['_learningAcousticDiagnostic']['secondary']==other
    assert result['_learningAcousticDiagnostic']['third']=='听拼读。'
    assert original=={'content':primary,'event':'Speech'} and len(calls)==2


@pytest.mark.asyncio
@pytest.mark.parametrize('form',['听篇读。','听偏读。','擎天柱。','每一个单词。'])
async def test_an_alias_fragment_or_other_decoded_word_is_not_rewritten_to_the_target(form):
    item=provider()
    async def read(operation,*args,**kwargs):
        return {'status':'SPEECH','text':form if operation is item._phonics_form_reader.read_speech else '听听读。'}
    item._optional_native=read
    result=await item._review_phonics_form(bytes(64000),{'content':'听偏读。','event':'Speech'},page(),'听听读。')
    assert result['content']=='听偏读。' and result['_learningControlUnclear']


@pytest.mark.asyncio
@pytest.mark.parametrize('context',['听听读。','听拼读。'])
async def test_an_independent_complete_canonical_form_is_not_replaced_with_the_original_alias(context):
    item=provider()
    async def read(operation,*args,**kwargs):
        return {'status':'SPEECH','text':'听拼读。' if operation is item._phonics_form_reader.read_speech else '听听读。'}
    item._optional_native=read
    result=await item._review_phonics_form(bytes(64000),{'content':'听听读。','event':'Speech'},page(),context)
    assert result['content']=='听拼读。' and result['source']=='INDEPENDENT_PHONICS_FORM_REVIEW'
    assert result['_learningAcousticDiagnostic']['status']=='FORM_VERIFIED'


@pytest.mark.asyncio
@pytest.mark.parametrize('other,expert,selected',[
    ('听，听读。','听读','听，听读。'),('听拼读。','拼读','听拼读。'),
    ('听听读。','听听读。','听听读。'),
])
async def test_a_context_near_word_can_preserve_a_complete_decoded_command_with_optional_listen_prefix(other,expert,selected):
    item=provider();audio=bytes(64000)
    async def read(operation,pcm,**kwargs):
        assert pcm is audio
        return {'status':'SPEECH','text':expert if operation is item._phonics_form_reader.read_speech else other}
    item._optional_native=read
    result=await item._review_phonics_form(audio,{'content':'亲止读。','event':'Speech'},page(),'听拼读。')
    assert result['content']==selected and result['source']=='INDEPENDENT_PHONICS_FORM_REVIEW'
    assert result['_learningAcousticDiagnostic']['third']==expert


@pytest.mark.asyncio
@pytest.mark.parametrize('other,expert',[('听听读。','拼读。'),('听拼读。','听读。'),('听偏读。','听读。'),
                                       ('听拼读。','听听读。'),('请听读。','听听读。')])
async def test_a_different_two_syllable_read_cannot_create_or_rewrite_the_complete_utterance(other,expert):
    item=provider()
    async def read(operation,*args,**kwargs):
        return {'status':'SPEECH','text':expert if operation is item._phonics_form_reader.read_speech else other}
    item._optional_native=read
    result=await item._review_phonics_form(bytes(64000),{'content':'亲止读。','event':'Speech'},page(),'听拼读。')
    assert result['content']=='亲止读。' and result['_learningControlUnclear']


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,other',[('听偏读。','听听读。'),('听天读。','听拼读。')])
async def test_optional_listen_prefix_must_be_heard_in_both_complete_three_syllable_reads(primary,other):
    item=provider()
    async def read(operation,*args,**kwargs):
        return {'status':'SPEECH','text':'拼读' if operation is item._phonics_form_reader.read_speech else other}
    item._optional_native=read
    result=await item._review_phonics_form(bytes(64000),{'content':primary,'event':'Speech'},page(),'听听读。')
    assert result['content']=='听拼读' and result['_learningAcousticDiagnostic']['status']=='COMPLEMENTARY_FORM_VERIFIED'


@pytest.mark.asyncio
@pytest.mark.parametrize('counter',['不要听拼读。','听拼读是什么意思？','听听写。','听音乐。','天天读。','听拼写。'])
@pytest.mark.parametrize('which',['unprompted','expert'])
async def test_either_complete_reader_can_preserve_a_clear_competing_request(counter,which):
    item=provider()
    async def read(operation,*args,**kwargs):
        expert=operation is item._phonics_form_reader.read_speech
        value=counter if expert==(which=='expert') else ('听拼读。' if expert else '听听读。')
        return {'status':'SPEECH','text':value}
    item._optional_native=read
    result=await item._review_phonics_form(bytes(64000),{'content':'听偏读。','event':'Speech'},page(),'听听读。')
    assert result['_learningControlUnclear'] and result['content']=='听偏读。'
    assert decide_input(result,page()).action=='REPEAT'


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,context,query,speaking,event',[
    ('听拼写','听听读','apple',False,'Speech'),('听拼音','听听读','今',False,'Speech'),
    ('听偏读','听听读','今',False,'Speech'),('听偏读','听听读','apple',True,'Speech'),
    ('听偏读','听听读','apple',False,'Music'),('擎天柱','听听读','apple',False,'Speech'),
    ('不要听读','听听读','apple',False,'Speech'),('听拼读是什么意思','听听读','apple',False,'Speech'),
    ('听拼读','听拼读','apple',False,'Speech'),('听偏读','听拼写','apple',False,'Speech'),
])
async def test_only_the_existing_ambiguous_phonics_turn_on_an_english_page_can_reach_the_expert(primary,context,query,speaking,event):
    item=provider()
    async def unexpected(*args,**kwargs):pytest.fail('Unrelated speech reached the phonics expert')
    item._optional_native=unexpected
    assert await item._review_phonics_form(bytes(64000),{'content':primary,'event':event},page(query,speaking),context) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('failure',['BUSY','UNAVAILABLE','NO_TRANSCRIPT','timeout'])
async def test_an_optional_expert_failure_cannot_authorize_a_context_only_correction(failure):
    item=provider()
    async def read(operation,*args,**kwargs):
        if operation is item._phonics_form_reader.read_speech:
            if failure=='timeout':raise asyncio.TimeoutError()
            return {'status':failure}
        return {'status':'SPEECH','text':'听听读。'}
    item._optional_native=read
    result=await item._review_phonics_form(bytes(64000),{'content':'听偏读。','event':'Speech'},page(),'听听读。')
    assert result['content']=='听偏读。' and result['_learningControlUnclear']


@pytest.mark.asyncio
async def test_verified_phonics_form_finishes_before_later_word_or_chinese_review():
    item=provider();pcm=bytes(64000)
    async def read(operation,*args,**kwargs):
        return {'status':'SPEECH','text':'听拼读。' if operation is item._phonics_form_reader.read_speech else '听听读。'}
    item._optional_native=read
    async def unexpected(*args,**kwargs):pytest.fail('A verified phonics form fell through to another route')
    item._recognize_chinese_learning=unexpected;item.enrich_lookup=unexpected
    result=await item._finalize_listening(pcm,{'content':'听偏读。','event':'Speech'},page())
    assert result['source']=='INDEPENDENT_PHONICS_FORM_REVIEW' and result['content']=='听拼读。'


def reader(text='听拼读',fail=False):
    item=object.__new__(PhonicsFormRecognizer);item.lock=threading.Lock();calls=[]
    class Stream:
        result=SimpleNamespace(text=text)
        def accept_waveform(self,rate,samples):calls.append((rate,samples.copy()))
    class Model:
        def create_stream(self):return Stream()
        def decode_stream(self,stream):
            if fail:raise RuntimeError('native failure')
    item.model=Model();return item,calls


def test_native_reader_preserves_every_sample_and_never_sets_a_prompt():
    item,calls=reader();samples=np.arange(-16000,16000,dtype='<i2');pcm=samples.tobytes()
    assert item.read_speech(pcm)=={'status':'SPEECH','text':'听拼读'}
    assert calls[0][0]==16000 and np.array_equal(calls[0][1],samples.astype(np.float32)/32768)
    assert pcm==samples.tobytes() and not item.lock.locked()
    item.lock.acquire();assert item.read_speech(pcm)['status']=='BUSY';item.lock.release()
    assert len(calls)==1


@pytest.mark.parametrize('pcm',[None,'text',b'\0'*5758,b'\0'*5761,b'\0'*480002],
                         ids=['missing','text','too-short','odd-length','oversized'])
def test_bad_or_excessive_audio_does_not_start_a_native_stream(pcm):
    item,calls=reader();assert item.read_speech(pcm)['status']=='INVALID_AUDIO';assert not calls


def test_exception_and_empty_result_release_the_native_reader():
    item,_=reader(fail=True);assert item.read_speech(bytes(64000))['status']=='UNAVAILABLE';assert not item.lock.locked()
    item,_=reader(text='');assert item.read_speech(bytes(64000))['status']=='NO_TRANSCRIPT';assert not item.lock.locked()
