import asyncio
from types import SimpleNamespace

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.english_learning_asr import foreign_script_control_candidate, confirmed_unprompted_control


def context(**updates):
    return SimpleNamespace(**{'client_is_speaking':False,'dictionary_query':'apple',**updates})


@pytest.mark.parametrize('text',['さ酸吃。','ティン拼写','듣拼写'])
def test_short_foreign_script_requires_review_in_an_english_dictionary(text):
    assert foreign_script_control_candidate(text,context())
    assert not foreign_script_control_candidate(text,context(client_is_speaking=True))
    assert not foreign_script_control_candidate(text,context(dictionary_query='今'))
    assert not foreign_script_control_candidate(text,None)


@pytest.mark.parametrize('text',['听拼写','apple','A','今天写','不要さ拼写','さ拼写是什么意思','“さ酸吃”','さ2拼写','さ拼写ABC','さ拼写拼写拼写'])
def test_real_words_boundaries_and_long_speech_do_not_enter_script_recovery(text):
    assert not foreign_script_control_candidate(text,context())


@pytest.mark.parametrize('second,third,accepted',[
    ('听拼写。','听拼写',True),('听拼读','听拼读。',True),
    ('听拼写','听拼读',False),('听拼写','听写',False),
    ('不要听拼写','不要听拼写',False),('听听写','听听写',False),
    ('听拼写是什么意思','听拼写是什么意思',False),('播放音乐','播放音乐',False)])
def test_consensus_preserves_length_and_requires_the_same_complete_supported_control(second,third,accepted):
    assert bool(confirmed_unprompted_control('さ酸吃。',second,third)) is accepted


@pytest.mark.asyncio
@pytest.mark.parametrize('second,third,status,accepted',[
    ('听拼写','听拼写','SPEECH',True),('听拼写','听拼读','SPEECH',False),
    ('听拼写','听拼写','BUSY',False),('不要听拼写','不要听拼写','SPEECH',False)])
async def test_whole_microphone_input_goes_to_both_unprompted_readers(second,third,status,accepted):
    provider=object.__new__(ASRProvider);provider.language='zh'
    one=lambda _:None;two=lambda _:None
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=one))
    provider._chinese_learning=SimpleNamespace(read_speech=two)
    provider._english_learning=SimpleNamespace(read_speech=lambda _:pytest.fail('No UI hotwords in script recovery'))
    pcm=bytes(127360);calls=[]
    async def read(operation,audio,timeout):
        assert audio is pcm and timeout==2.5
        calls.append(operation);await asyncio.sleep(0)
        return {'status':'SPEECH' if operation is one else status,'text':second if operation is one else third}
    provider._optional_native=read
    original={'content':'さ酸吃。','event':'Speech','language':'ja'}
    result=await provider._finalize_listening(pcm,original,context())
    assert calls==[one,two] and original['content']=='さ酸吃。'
    assert result['content']==(second if accepted else original['content'])
    assert bool(result.get('_learningControlUnclear')) is not accepted
    assert result['_learningAcousticDiagnostic']['unprompted'] is True


@pytest.mark.asyncio
async def test_missing_independent_reader_cannot_promote_a_control():
    provider=object.__new__(ASRProvider);provider.language='zh'
    result=await provider._review_foreign_learning_script(bytes(96000),{'content':'さ酸吃','event':'Speech'},context())
    assert result['content']=='さ酸吃' and result['_learningControlUnclear']


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,contextual,one,two,accepted,extra_reads',[
    ('听天读','一个','听拼读','听拼读',True,2),
    ('听偏写','','听拼写','听拼写',True,2),
    ('听天读','一个','听拼读','听写',False,2),
    ('听天读','不要听拼读','听拼读','听拼读',False,0),
    ('听天读','听听写','听拼读','听拼读',False,0),
    ('听天读','听拼读是什么意思','听拼读','听拼读',False,0),
    ('听拼读','听音乐','听拼读','听拼读',False,0),
    ('天天写','一个','听拼写','听拼写',False,0)])
async def test_unprompted_pair_can_recover_only_an_unclear_short_control(primary,contextual,one,two,accepted,extra_reads):
    provider=object.__new__(ASRProvider);provider.language='zh'
    ui=lambda _:None;generic=lambda _:None;chinese=lambda _:None
    provider._english_learning=SimpleNamespace(read_speech=ui)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=generic))
    provider._chinese_learning=SimpleNamespace(read_speech=chinese)
    pcm=bytes(125440);calls=[]
    async def read(operation,audio,timeout):
        assert audio is pcm
        calls.append(operation)
        return {'status':'SPEECH','text':contextual if operation is ui else one if operation is generic else two}
    provider._optional_native=read
    result=await provider._recognize_english_learning(pcm,{'content':primary,'event':'Speech'},context())
    assert calls==[ui]+([generic,chinese] if extra_reads else [])
    if accepted:
        assert result['content']==one and result['source']=='UNPROMPTED_ENGLISH_CONTROL_CONSENSUS'
        assert not result.get('_learningControlUnclear')
    else:
        assert result['content']==primary and result['_learningControlUnclear']
