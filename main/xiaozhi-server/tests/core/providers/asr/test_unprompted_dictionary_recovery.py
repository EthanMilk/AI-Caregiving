from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.english_learning_asr import unprompted_dictionary_control_candidate, unprompted_dictionary_control_agreement

def context(query='apple',speaking=False):return SimpleNamespace(dictionary_query=query,client_is_speaking=speaking)

@pytest.mark.parametrize('text,query,speaking,expected',[
    ('擎天柱','apple',False,True),('晴天柱','apple',False,True),
    ('我伤心','apple',False,False),('不要读','apple',False,False),
    ('天天写','apple',False,False),('听听写','apple',False,False),
    ('听音乐','apple',False,False),('听拼读','apple',False,False),
    ('听偏读','apple',False,False),('擎天柱','今',False,False),
    ('擎天柱','',False,False),('擎天柱','apple',True,False),
])
def test_only_an_unclear_three_character_turn_on_the_english_page_is_reviewed(text,query,speaking,expected):
    assert unprompted_dictionary_control_candidate(text,context(query,speaking)) is expected

@pytest.mark.parametrize('primary,second,third,expected',[
    ('擎天柱','听听读','听天读','听拼读'),('听偏读','听片读','听拼读','听拼读'),
    ('擎天柱','听拼读','听拼读','听拼读'),('精品血','听拼写','听拼写','听拼写'),
    ('擎天柱','晴天柱','擎天柱',None),('擎天柱','听偏读','听天读',None),
    ('擎天柱','听我读','听拼读',None),('擎天柱','听慢读','听拼读',None),
    ('擎天柱','听快读','听拼读',None),('擎天柱','听拼读是什么意思','听拼读',None),
    ('擎天柱','别拼读','听拼读',None),('不要读','听拼读','听拼读',None),
    ('听听写','听拼写','听拼写',None),('天天写','听拼写','听拼写',None),
    ('擎天柱','听听写','听拼写',None),('擎天柱','听拼读','听拼写',None),
])
def test_two_full_reads_preserve_real_names_modifiers_negation_and_dictation(primary,second,third,expected):
    assert unprompted_dictionary_control_agreement(primary,second,third)==expected

@pytest.mark.asyncio
@pytest.mark.parametrize('second,third,expected',[
    ('听听读','听天读','听拼读'),('晴天柱','擎天柱','擎天柱。'),('听拼读','听拼写','擎天柱。'),
])
async def test_full_pcm_and_both_unprompted_readings_remain_in_the_recovery_trace(second,third,expected):
    provider=object.__new__(ASRProvider);pcm=bytes(64000)
    async def reads(audio):
        assert audio is pcm
        return [{'status':'SPEECH','text':second},{'status':'SPEECH','text':third}]
    provider._unprompted_learning_reads=reads
    original={'content':'擎天柱。','event':'Speech'}
    result=await provider._review_unrelated_dictionary_control(pcm,original,context())
    assert result['content']==expected and original=={'content':'擎天柱。','event':'Speech'}
    if expected=='听拼读':
        assert result['_learningAcousticDiagnostic']['secondary']==second
        assert result['_learningAcousticDiagnostic']['third']==third
