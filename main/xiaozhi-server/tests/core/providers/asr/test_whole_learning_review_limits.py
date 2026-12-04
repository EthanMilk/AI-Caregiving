"""Whole recordings must keep the same corroboration across the old 5s boundary."""
import asyncio
import threading
from types import SimpleNamespace
import numpy as np
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.phonics_form_asr import PhonicsFormRecognizer
from core.utils.speech_decision import decide_input


def page():
    return SimpleNamespace(client_is_speaking=False, dictionary_query='apple')


def provider():
    p=object.__new__(ASRProvider)
    p.language='zh'
    p._phonics_form_reader=SimpleNamespace(read_speech=lambda _:None)
    p._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _:None))
    p._english_learning=SimpleNamespace(read_speech=lambda _:None)
    return p


@pytest.mark.asyncio
@pytest.mark.parametrize('size',[160000,160002,163840,250240,480000])
async def test_whole_long_phonics_request_cannot_silently_skip_independent_review(size):
    p=provider();pcm=b'\x10\x01'*(size//2);calls=[]
    async def read(operation,audio,timeout):
        assert audio is pcm
        calls.append(operation)
        assert timeout==(2.5 if operation==p._english_lookup.verifier.read_speech else 3.0)
        return {'status':'SPEECH','text':'听拼读。'}
    p._optional_native=read
    result=await p._review_phonics_form(pcm,{'content':'听偏读。','event':'Speech'},page(),'听拼读。')
    assert len(calls)==2 and result['content']=='听拼读。'
    assert result['source']=='INDEPENDENT_PHONICS_FORM_REVIEW'


@pytest.mark.asyncio
@pytest.mark.parametrize('size',[160002,163840,250240,480000])
async def test_long_unrelated_primary_and_phonics_shaped_primary_keep_the_complete_audio(size):
    p=provider();pcm=bytes(size);calls=[]
    async def read(operation,audio,timeout):
        assert audio is pcm;calls.append(operation)
        return {'status':'SPEECH','text':'听拼读'}
    p._optional_native=read
    result=await p._review_short_phonics_control(pcm,{'content':'天偏读嗯','event':'Speech'},page())
    assert len(calls)==2 and result['content']=='听拼读'
    p._chinese_learning=SimpleNamespace(read_speech=lambda _:None)
    calls.clear()
    result=await p._review_unrelated_dictionary_control(pcm,{'content':'擎天柱','event':'Speech'},page())
    assert len(calls)==2 and result['content']=='听拼读'


@pytest.mark.asyncio
@pytest.mark.parametrize('size',[160002,163840,250240,480000])
@pytest.mark.parametrize('failure',['BUSY','UNAVAILABLE','NO_TRANSCRIPT','TIMEOUT','MISSING'])
async def test_context_only_phonics_does_not_pass_when_the_independent_reader_fails(size,failure):
    p=provider();pcm=bytes(size)
    if failure=='MISSING':p._phonics_form_reader=None
    async def read(operation,audio,timeout):
        assert audio is pcm
        if operation==p._english_learning.read_speech:return {'status':'SPEECH','text':'听拼读'}
        if operation==p._english_lookup.verifier.read_speech:return {'status':'SPEECH','text':'听拼读'}
        if failure=='TIMEOUT':raise asyncio.TimeoutError()
        return {'status':failure}
    p._optional_native=read
    original={'content':'听偏读','event':'Speech'}
    result=await p._recognize_english_learning(pcm,original,page())
    assert result['content']=='听偏读' and result['_learningControlUnclear']
    assert original=={'content':'听偏读','event':'Speech'}
    assert decide_input(result,page()).reason=='LEARNING_CONTROL_UNCLEAR'


@pytest.mark.asyncio
@pytest.mark.parametrize('counter',['不要听拼读','听拼读是什么意思','听听写','听音乐','天天读'])
async def test_long_review_retains_full_negations_dictation_and_other_requests(counter):
    p=provider();pcm=bytes(163840)
    async def read(operation,audio,**kwargs):
        assert audio is pcm
        return {'status':'SPEECH','text':counter if operation==p._phonics_form_reader.read_speech else '听拼读'}
    p._optional_native=read
    original={'content':'听偏读','event':'Speech'}
    result=await p._review_phonics_form(pcm,original,page(),'听拼读')
    assert result['content']==original['content'] and result['_learningControlUnclear']


@pytest.mark.asyncio
async def test_an_already_valid_primary_keeps_its_words_when_the_form_expert_is_unavailable():
    p=provider();p._phonics_form_reader=None
    result=await p._review_phonics_form(bytes(163840),{'content':'听听读','event':'Speech'},page(),'听拼读')
    assert result['content']=='听听读' and not result.get('_learningControlUnclear')
    assert result['source']=='ORIGINAL_PHONICS_CONTROL_RETAINED'


@pytest.mark.asyncio
@pytest.mark.parametrize('counter',['不要听拼读','听听写','听拼写','听音乐','听拼读是什么意思','天天读'])
async def test_one_reader_failure_cannot_hide_the_other_readers_explicit_counterevidence(counter):
    p=provider()
    async def read(operation,audio,**kwargs):
        if operation==p._phonics_form_reader.read_speech:return {'status':'BUSY'}
        return {'status':'SPEECH','text':counter}
    p._optional_native=read
    result=await p._review_phonics_form(bytes(163840),{'content':'听拼读','event':'Speech'},page(),'听听读')
    assert result['content']=='听拼读' and result['_learningControlUnclear']


@pytest.mark.asyncio
@pytest.mark.parametrize('size',[480001,480002])
async def test_review_still_rejects_oversized_or_unaligned_pcm_without_decoding(size):
    p=provider()
    async def unexpected(*args,**kwargs):pytest.fail('Invalid audio reached a native reader')
    p._optional_native=unexpected
    original={'content':'听偏读','event':'Speech'}
    assert await p._review_phonics_form(bytes(size),original,page(),'听拼读') is None
    assert await p._review_short_phonics_control(bytes(size),original,page()) is original


@pytest.mark.parametrize('size',[160002,163840,250240,480000])
def test_expert_stream_gets_every_original_sample_through_the_shared_15_second_limit(size):
    p=object.__new__(PhonicsFormRecognizer);p.lock=threading.Lock();seen=[]
    samples=(np.arange(size//2,dtype=np.int64)%400-200).astype('<i2');pcm=samples.tobytes()
    class Stream:
        result=SimpleNamespace(text='听拼读')
        def accept_waveform(self,rate,audio):seen.append((rate,audio.copy()))
    p.model=SimpleNamespace(create_stream=lambda:Stream(),decode_stream=lambda _:None)
    assert p.read_speech(pcm)=={'status':'SPEECH','text':'听拼读'}
    assert len(seen)==1 and seen[0][0]==16000
    assert np.array_equal(seen[0][1],samples.astype(np.float32)/32768)
    assert pcm==samples.tobytes() and not p.lock.locked()
