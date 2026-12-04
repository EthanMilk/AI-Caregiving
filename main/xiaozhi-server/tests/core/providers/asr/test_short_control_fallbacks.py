from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.chinese_learning_asr import pinyin_fallback_candidate, confirmed_learning_control


def context(query='apple', speaking=False):
    return SimpleNamespace(dictionary_query=query, client_is_speaking=speaking)


@pytest.mark.asyncio
@pytest.mark.parametrize('source',['CTC_UNPROMPTED_ENGLISH_CONTROL_REVIEW',
    'CTC_COMPACT_ENGLISH_CONTROL_REVIEW','UNPROMPTED_ENGLISH_CONTROL_CONSENSUS'])
async def test_confirmed_complete_audio_control_cannot_be_vetoed_by_a_later_context_decoder(source):
    provider=object.__new__(ASRProvider);original={'content':'听偏写','event':'Speech'}
    recovered={'content':'听拼写','event':'Speech','source':source}
    for name in ('_review_mistagged_learning_control','_review_foreign_learning_script',
                 '_review_negative_english_control','_review_dictation_ambiguity','_review_unrelated_dictionary_control'):
        setattr(provider,name,AsyncMock(return_value=original))
    provider._recognize_english_learning=AsyncMock(return_value=recovered)
    for name in ('_recognize_chinese_learning','_review_reading_command','_review_lookup_target',
                 '_review_learning_control','enrich_lookup'):
        setattr(provider,name,AsyncMock(side_effect=AssertionError('Confirmed whole-audio evidence was re-reviewed')))
    assert await provider._finalize_listening(bytes(64000),original,context()) is recovered


@pytest.mark.parametrize('text',['没拼音','无拼音','未拼音','非拼音'])
def test_chinese_control_review_preserves_short_negative_statements(text):
    assert not confirmed_learning_control(text,'听拼音')


@pytest.mark.asyncio
@pytest.mark.parametrize('evidence,readback,accepted', [
    ({'status':'SPEECH','text':'听拼写'}, '听拼写。', True),
    ({'status':'SPEECH','text':'听拼读'}, '听拼读。', True),
    ({'status':'UNRESOLVED'}, '听拼写。', False),
    ({'status':'BUSY'}, '听拼写。', False),
    ({'status':'SPEECH','text':'听拼写'}, '听听写。', False),
    ({'status':'SPEECH','text':'听拼写'}, '不要听拼写。', False),
    ({'status':'SPEECH','text':'听拼写'}, '拼读、拼写、拼音', False),
])
async def test_compact_context_needs_the_same_full_control_and_primary_acoustic_evidence(evidence,readback,accepted):
    provider=object.__new__(ASRProvider);pcm=bytes(64000)
    provider._dictionary_ctc_reader=SimpleNamespace(read_speech=lambda _:None)
    provider._english_compact_control=SimpleNamespace(read_speech=lambda _:None)
    async def read(operation,audio,timeout):
        assert audio is pcm
        if operation==provider._dictionary_ctc_reader.read_speech:
            assert timeout==1.5;return evidence
        assert operation==provider._english_compact_control.read_speech and timeout==2.5
        return {'status':'SPEECH','text':readback}
    provider._optional_native=read
    original={'content':'听偏写。','event':'Speech'}
    result=await provider._review_compact_english_control(pcm,original,context(),'拼拼写。')
    assert bool(result) is accepted
    if accepted:
        assert result['content']==evidence['text']
        assert result['source']=='CTC_COMPACT_ENGLISH_CONTROL_REVIEW'
    assert original=={'content':'听偏写。','event':'Speech'}


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,secondary,query,speaking', [
    ('天天写','听拼写','apple',False), ('今天写','听拼写','apple',False),
    ('不要听拼写','听拼写','apple',False), ('听偏写','不要听拼写','apple',False),
    ('听听写','听拼写','apple',False), ('听偏写','听拼写是什么意思','apple',False),
    ('听偏写','拼拼写','今',False), ('听偏写','拼拼写','',False),
    ('听偏写','拼拼写','apple',True),
])
async def test_compact_fallback_cannot_erase_explicit_meaning_or_leave_its_page(primary,secondary,query,speaking):
    provider=object.__new__(ASRProvider)
    provider._dictionary_ctc_reader=SimpleNamespace(read_speech=lambda _:None)
    provider._english_compact_control=SimpleNamespace(read_speech=lambda _:None)
    provider._optional_native=AsyncMock(side_effect=AssertionError('out-of-scope audio'))
    assert await provider._review_compact_english_control(bytes(64000),{'content':primary},context(query,speaking),secondary) is None
    provider._optional_native.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('reads,accepted', [
    (['听拼写。','听拼写'],True), (['听听写','听拼写'],False),
    (['听拼写','听听写'],False), (['听听写','听听写'],False),
    (['不要听拼写','听拼写'],False),
])
async def test_dictation_shaped_context_read_requests_two_independent_complete_reads(reads,accepted):
    provider=object.__new__(ASRProvider);provider.language='zh';pcm=bytes(64000)
    provider._english_learning=SimpleNamespace(read_speech=lambda _:None)
    provider._optional_native=AsyncMock(return_value={'status':'SPEECH','text':'听、听写。'})
    provider._unprompted_learning_reads=AsyncMock(return_value=[{'status':'SPEECH','text':text} for text in reads])
    original={'content':'听偏写。','event':'Speech'}
    result=await provider._recognize_english_learning(pcm,original,context())
    provider._unprompted_learning_reads.assert_awaited_once_with(pcm)
    assert (result.get('source')=='UNPROMPTED_ENGLISH_CONTROL_CONSENSUS') is accepted
    assert result['content']==('听拼写' if accepted else original['content'])
    assert original=={'content':'听偏写。','event':'Speech'}


@pytest.mark.asyncio
@pytest.mark.parametrize('whole_read,accepted',[
    ('听拼写。',True),('听听写',False),('天听写',False),('不要听拼写',False),
    ('听拼写是什么意思',False),('听拼读',False),('拼写',False),
])
async def test_unresolved_ctc_review_candidate_requires_an_exact_unprompted_whole_read(whole_read,accepted):
    provider=object.__new__(ASRProvider);pcm=bytes(64000)
    provider._dictionary_ctc_reader=SimpleNamespace(read_speech=lambda _:None)
    provider._english_compact_control=SimpleNamespace(read_speech=lambda _:None)
    provider._chinese_learning=SimpleNamespace(read_speech=lambda _:None)
    async def read(operation,audio,timeout):
        assert audio is pcm
        if operation==provider._dictionary_ctc_reader.read_speech:
            assert timeout==1.5
            return {'status':'UNRESOLVED','reviewCandidate':'听拼写','unpromptedAgreementRequired':True}
        assert operation==provider._chinese_learning.read_speech and timeout==2.5
        return {'status':'SPEECH','text':whole_read}
    provider._optional_native=read
    original={'content':'听偏写。','event':'Speech'}
    result=await provider._review_compact_english_control(pcm,original,context(),'听、听写。')
    assert bool(result) is accepted
    if accepted:
        assert result['content']=='听拼写' and result['source']=='CTC_UNPROMPTED_ENGLISH_CONTROL_REVIEW'
    assert original=={'content':'听偏写。','event':'Speech'}


@pytest.mark.parametrize('primary,secondary,query,speaking,expected', [
    ('是签字','拼拼音','今',False,True), ('没拼音','拼拼音','今',False,False),
    ('不要听','拼拼音','今',False,False), ('我想学','拼拼音','今',False,False),
    ('听音乐','拼拼音','今',False,False), ('听声音','拼拼音','今',False,False),
    ('天天写','拼拼音','今',False,False), ('是签字','无拼音','今',False,False),
    ('是签字','听声音','今',False,False), ('听拼音','拼拼音','今',False,False),
    ('是签字','听拼音','今',False,False), ('是签字','拼拼音','apple',False,False),
    ('是签字','拼拼音','',False,False), ('是签字','拼拼音','今',True,False),
])
def test_pinyin_fallback_keeps_full_prefixes_and_semantic_boundaries(primary,secondary,query,speaking,expected):
    assert pinyin_fallback_candidate(primary,secondary,context(query,speaking)) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize('whole_read,accepted', [('听拼音。',True),('听声音。',False),('不要听拼音。',False),('拼音',False)])
async def test_pinyin_recovery_requires_a_complete_unprompted_read(whole_read,accepted):
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._chinese_learning=SimpleNamespace(read_speech=lambda _:None)
    verifier=SimpleNamespace(read_speech=lambda _:None);provider._english_lookup=SimpleNamespace(verifier=verifier)
    pcm=bytes(64000);seen=[]
    async def read(operation,audio,timeout):
        assert audio is pcm and timeout==2.5;seen.append(operation)
        return {'status':'SPEECH','text':'拼拼音' if operation==provider._chinese_learning.read_speech else whole_read}
    provider._optional_native=read
    original={'content':'是签字。','event':'Speech'}
    result=await provider._recognize_chinese_learning(pcm,original,context('今'))
    assert len(seen)==2
    if accepted:
        assert result['content']==whole_read and result['source']=='UNPROMPTED_PINYIN_CONTROL_REVIEW'
    else:
        assert result is original
