from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.learning_command_review import review_scope,confirmed_review,bookshelf_review_candidate
from core.utils.speech_input import capture_playback,recognition_issue


def listening(**kwargs):
    return SimpleNamespace(client_is_speaking=False,dictionary_query='',**kwargs)


@pytest.mark.parametrize('text',['讲课互动故事','给我讲课互动故事吧'])
def test_malformed_story_request_can_request_an_acoustic_read_without_dictionary_context(text):
    assert review_scope(text,listening())=='story'
    assert review_scope(text,SimpleNamespace(client_is_speaking=True)) is None


@pytest.mark.parametrize('text',[
    '讲个互动故事','讲一个互动故事','不要讲课互动故事','别讲课互动故事',
    '不是讲课互动故事','讲课互动故事是什么意思','“讲课互动故事”',
    '他在讲课互动故事','我喜欢讲课互动故事','取消讲课互动故事',
    '讲不互动故事','讲无互动故事','请讲不互动故事',
])
def test_correct_requests_negations_quotes_and_statements_do_not_enter_story_repair(text):
    assert review_scope(text,listening()) is None


def test_story_repair_requires_one_character_and_a_supported_full_secondary_request():
    assert confirmed_review('讲课互动故事。','讲个互动故事。','story')
    assert not confirmed_review('讲课互动故事','讲课互动故事','story')
    assert not confirmed_review('讲课互动故事','讲个睡前故事','story')
    assert not confirmed_review('讲课互动故事','不要讲个互动故事','story')
    assert not confirmed_review('讲课互动故事','讲个互动故事的意思','story')
    assert not confirmed_review('讲课互动故事','打开书架','story')
    assert not confirmed_review('讲不互动故事','讲个互动故事','story')


@pytest.mark.asyncio
async def test_story_review_decodes_whole_pcm_without_prompting_or_changing_the_original():
    provider=object.__new__(ASRProvider)
    read=lambda pcm:None
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=read))
    pcm=b'\x11\x00'*72000
    async def decode(operation,value,timeout):
        assert operation is read and value is pcm and timeout==2.5
        return {'status':'SPEECH','text':'讲个互动故事。'}
    provider._optional_native=decode
    original={'content':'讲课互动故事。','language':'zh'}
    result=await provider._review_learning_control(pcm,original,listening())
    assert result['content']=='讲个互动故事。'
    assert original['content']=='讲课互动故事。'
    assert result['_learningAcousticDiagnostic']['scope']=='story'
    assert result['_learningAcousticDiagnostic']['status']=='CONFIRMED'
    assert not result.get('_learningControlUnclear')


@pytest.mark.asyncio
async def test_disagreeing_story_review_requests_clarification_instead_of_starting_a_different_story():
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda pcm:None))
    async def decode(*args,**kwargs):return {'status':'SPEECH','text':'我在讲课。'}
    provider._optional_native=decode
    result=await provider._review_learning_control(bytes(32000),{'content':'讲课互动故事。'},listening())
    assert result['content']=='讲课互动故事。' and result['_learningControlUnclear']


@pytest.mark.asyncio
async def test_story_review_cannot_promote_music_or_non_speech_to_a_command():
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda pcm:None))
    async def decode(*args,**kwargs):return {'status':'SPEECH','text':'讲个互动故事。'}
    provider._optional_native=decode
    result=await provider._review_learning_control(bytes(32000),
        {'content':'讲课互动故事。','event':'BGM','language':'zh'},listening())
    assert result['event']=='BGM' and recognition_issue(result,'zh')=='NON_SPEECH'


@pytest.mark.parametrize('text',['打开胸架','打开书下','请打开数架','打开书包'])
def test_near_shelf_request_is_only_a_candidate_for_independent_decoding(text):
    assert bookshelf_review_candidate(text)


@pytest.mark.parametrize('text',[
    '打开书架','打开相机','打开摄像头','不要打开书下','别打开胸架',
    '“打开胸架”','有人说打开胸架','打开胸架是什么意思','打开衣柜','打开书不',
])
def test_shelf_candidate_never_consumes_correct_other_commands_negations_or_quotes(text):
    assert not bookshelf_review_candidate(text)


@pytest.mark.asyncio
@pytest.mark.parametrize('secondary,expected',[
    ('打开书架。','打开书架'),('请打开书架。','请打开书架'),
    ('打开书包。','打开胸架。'),('打开胸架。','打开胸架。'),
])
async def test_shelf_repair_accepts_only_exact_independently_recognized_request(secondary,expected):
    provider=object.__new__(ASRProvider)
    read=lambda pcm:None
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=read))
    pcm=b'\x21\x00'*64000
    async def decode(operation,value,**kwargs):
        assert operation is read and value is pcm
        return {'status':'SPEECH','text':secondary}
    provider._optional_native=decode
    original={'content':'打开胸架。','language':'zh'}
    assert (await provider._review_reading_command(pcm,original,listening()))['content']==expected
    assert original['content']=='打开胸架。'


@pytest.mark.asyncio
async def test_shelf_and_story_review_remain_final_only_during_listening():
    provider=object.__new__(ASRProvider)
    provider._english_lookup=SimpleNamespace()
    async def unexpected(*args,**kwargs):pytest.fail('Playback entered listening-only review')
    provider._review_reading_command=unexpected
    provider._review_learning_control=unexpected
    original={'content':'打开胸架。'}
    assert await provider._finalize_listening(bytes(32000),original,
        capture_playback(SimpleNamespace(client_is_speaking=True))) is original
