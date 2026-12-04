import asyncio
import threading
from types import SimpleNamespace

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.chinese_learning_asr import ChineseLearningRecognizer, chinese_learning_context, confirmed_learning_control
from core.utils.recognition_budget import RecognitionBusy
from core.utils.speech_input import capture_playback


@pytest.mark.parametrize('primary,secondary', [('同喂苹果','投喂苹果'),('同味苹果。','投喂苹果。'),
    ('头味香蕉','投喂香蕉')])
def test_food_utterance_can_use_independent_complete_decode_with_same_food(primary,secondary):
    assert confirmed_learning_control(primary,secondary)


@pytest.mark.parametrize('primary,secondary', [('不要同味苹果','投喂苹果'),('从未苹果','投喂苹果'),
    ('我吃苹果','投喂苹果'),('买个苹果','投喂苹果'),('这个苹果','投喂苹果'),
    ('同味苹果','投喂香蕉'),('投喂苹果','投喂香蕉'),('同味苹果','不要投喂苹果'),
    ('同味苹果','同味苹果'),('只有投喂苹果','投喂苹果'),('投喂苹果是什么','投喂苹果')])
def test_food_review_preserves_negation_narrative_other_requests_and_food_identity(primary,secondary):
    assert not confirmed_learning_control(primary,secondary)


@pytest.mark.parametrize('primary',['现在投喂苹果','只有投喂苹果','请投喂苹果','不要投喂苹果'])
def test_food_review_never_drops_words_or_blocks_original_longer_request(primary):
    from core.utils.chinese_learning_asr import unclear_control_boundary
    assert not confirmed_learning_control(primary,'投喂苹果')
    assert not unclear_control_boundary(primary,'投喂苹果')


@pytest.mark.asyncio
async def test_food_review_uses_existing_unprompted_whole_audio_in_plain_chat():
    provider=object.__new__(ASRProvider);provider.language='zh'
    provider._chinese_learning=SimpleNamespace(read_speech=lambda _:None)
    pcm=b'\x10\x01'*32000
    async def read(operation,value,timeout):
        assert operation==provider._chinese_learning.read_speech and value is pcm and timeout==2.5
        return {'status':'SPEECH','text':'投喂苹果'}
    provider._optional_native=read
    original={'content':'同喂苹果','event':'Speech'}
    playback=SimpleNamespace(dictionary_query='',client_is_speaking=False)
    result=await provider._recognize_chinese_learning(pcm,original,playback)
    assert result['content']=='投喂苹果' and original['content']=='同喂苹果'
    playback.client_is_speaking=True
    assert await provider._recognize_chinese_learning(pcm,original,playback) is original


@pytest.mark.parametrize('mode,speaking,expected', [
    ({'kind': 'dictionary', 'query': '明天'}, False, True),
    ({'kind': 'lesson', 'query': '明天', 'asrLanguage': 'auto'}, False, True),
    ({'kind': 'lesson', 'asrLanguage': 'zh'}, False, True),
    ({'kind': 'dictionary', 'query': 'cat'}, False, False),
    ({'kind': 'lesson', 'query': 'cat', 'asrLanguage': 'zh'}, False, False),
    ({'kind': 'story', 'query': '明天'}, False, False),
    ({'kind': 'library'}, False, False),
    ({'kind': 'dictionary', 'query': '明天'}, True, False),
])
def test_model_selection_uses_frozen_learning_context(mode, speaking, expected):
    conn = SimpleNamespace(education_mode=mode, client_is_speaking=speaking)
    playback = capture_playback(conn)
    conn.education_mode = {}; conn.client_is_speaking = not speaking
    assert chinese_learning_context(playback) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,text', [('天平面','听拼音'), ('下各字','下个字'),
    ('上各字','上个字'), ('看这个字的利顺','看这个字的笔顺'), ('拼印图','拼音图')])
async def test_unprompted_decoder_returns_its_whole_supported_control_without_aliases(primary,text):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    decoder = SimpleNamespace(read_speech=lambda _: None)
    provider._chinese_learning = decoder
    pcm = b'\x10\x01' * 32000
    async def read(operation, value, timeout):
        assert operation == decoder.read_speech and value is pcm and timeout == 2.5
        return {'status': 'SPEECH', 'text': text}
    provider._optional_native = read
    original = {'content': primary, 'language': 'en', 'event': 'Speech'}
    result = await provider._recognize_chinese_learning(pcm, original,
        capture_playback(SimpleNamespace(education_mode={'kind': 'dictionary', 'query': '明天'})))
    assert result['content'] == text
    assert result['source'] == 'PARAFORMER_LEARNING_CONTROL_REVIEW'
    assert original['content'] == primary


@pytest.mark.parametrize('primary,secondary', [
    ('不要听拼音', '听拼音'), ('我不想听拼音', '听拼音'),
    ('听拼音是什么意思', '听拼音'), ('他说“听拼音”', '听拼音'),
    ('听录音', '听拼音'), ('听声音', '听拼音'), ('听音乐', '听拼音'),
    ('请帮我听录音', '听拼音'), ('我想听音乐', '听拼音'),
    ('只有听拼音', '听拼音'), ('我说听拼音', '听拼音'), ('听拼音是什么意思', '听拼音'),
    ('请听拼音', '听拼音'), ('只有下个字', '下个字'),
    ('听拼音', '看这个字的笔顺'), ('听听音', '听声音'),
    ('.', '没有没有没有没有没有没有证据'), ('天平面', '我今天很难过'),
])
def test_review_cannot_change_negation_questions_other_requests_or_child_narratives(primary, secondary):
    assert not confirmed_learning_control(primary, secondary)


@pytest.mark.asyncio
@pytest.mark.parametrize('primary', ['只有听拼音。', '我说听拼音', '听拼音才可以'])
async def test_unexplained_words_require_repeat_and_never_reach_chat_or_execute_a_shorter_control(primary):
    from core.utils.speech_decision import decide_input
    provider = object.__new__(ASRProvider); provider.language = 'zh'
    provider._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    async def read(*args, **kwargs): return {'status': 'SPEECH', 'text': '听拼音'}
    async def unexpected(*args, **kwargs): pytest.fail('Unclear source escaped to other recognizers or chat')
    provider._optional_native = read
    provider._review_reading_command = unexpected; provider.enrich_lookup = unexpected
    original = {'content': primary, 'event': 'Speech'}
    playback = SimpleNamespace(dictionary_query='明天', client_is_speaking=False)
    result = await provider._finalize_listening(bytes(32000), original, playback)
    assert result['content'] == primary and result['_learningControlUnclear']
    assert decide_input(result, playback).action == 'REPEAT'
    assert '_learningControlUnclear' not in original


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['不要听拼音', '我不想听拼音', '听音乐', '听录音',
                                '听拼音是什么意思', '换个故事', 'cat', '没有没有没有没有没有没有证据'])
async def test_secondary_non_control_never_replaces_the_original_transcript(text):
    provider = object.__new__(ASRProvider); provider.language = 'zh'
    provider._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    async def read(*args, **kwargs): return {'status': 'SPEECH', 'text': text}
    provider._optional_native = read
    original = {'content': '原来的一句话', 'event': 'Speech'}
    playback = SimpleNamespace(dictionary_query='明天', client_is_speaking=False)
    assert await provider._recognize_chinese_learning(bytes(32000), original, playback) is original


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['empty', 'busy', 'timeout', 'unavailable', 'blank'])
async def test_optional_decoder_failure_preserves_original_path(failure):
    provider = object.__new__(ASRProvider); provider.language = 'zh'
    provider._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    async def read(*args, **kwargs):
        if failure == 'timeout': raise asyncio.TimeoutError()
        if failure == 'busy': raise RecognitionBusy()
        return {'status': 'SPEECH' if failure == 'blank' else failure.upper(), 'text': ' '}
    provider._optional_native = read
    original = {'content': '听听音。'}
    playback = SimpleNamespace(dictionary_query='明天', client_is_speaking=False)
    assert await provider._recognize_chinese_learning(bytes(32000), original, playback) is original


@pytest.mark.asyncio
async def test_missing_optional_config_has_no_effect():
    provider = object.__new__(ASRProvider)
    original = {'content': '听听音。'}
    playback = SimpleNamespace(dictionary_query='明天', client_is_speaking=False)
    assert await provider._recognize_chinese_learning(bytes(32000), original, playback) is original


@pytest.mark.asyncio
@pytest.mark.parametrize('event', ['BGM', 'Noise', 'Music'])
async def test_non_speech_event_is_not_promoted_to_a_learning_action(event):
    provider = object.__new__(ASRProvider); provider.language = 'zh'
    provider._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    async def unexpected(*args, **kwargs): pytest.fail('Known non-speech reached the alternate decoder')
    provider._optional_native = unexpected
    original = {'content': '听听音。', 'event': event}
    playback = SimpleNamespace(dictionary_query='明天', client_is_speaking=False)
    assert await provider._recognize_chinese_learning(bytes(32000), original, playback) is original


@pytest.mark.parametrize('pcm', [None, bytearray(32000), b'\0', bytes(5758), bytes(480002)],
                         ids=['none', 'mutable', 'odd-length', 'too-short', 'too-long'])
def test_invalid_audio_is_rejected_before_native_decoder(pcm):
    decoder = object.__new__(ChineseLearningRecognizer)
    assert decoder.read_speech(pcm)['status'] == 'INVALID_AUDIO'


def test_decoder_busy_does_not_wait_or_release_another_owner_lock():
    decoder = object.__new__(ChineseLearningRecognizer)
    decoder.lock = threading.Lock(); decoder.lock.acquire()
    try:
        assert decoder.read_speech(bytes(32000))['status'] == 'BUSY'
        assert decoder.lock.locked()
    finally:
        decoder.lock.release()


def test_short_recording_gets_fixed_silent_context_without_losing_any_microphone_samples():
    import numpy as np
    received = []
    stream = SimpleNamespace(result=SimpleNamespace(text='听拼音'))
    stream.accept_waveform = lambda rate, samples: received.append((rate, samples.copy()))
    decoder = object.__new__(ChineseLearningRecognizer)
    decoder.lock = threading.Lock()
    decoder.model = SimpleNamespace(create_stream=lambda: stream, decode_stream=lambda value: None)
    pcm = (np.arange(16000, dtype=np.int16) - 8000).astype('<i2').tobytes()
    assert decoder.read_speech(pcm) == {'status': 'SPEECH', 'text': '听拼音'}
    rate, samples = received[0]
    assert rate == 16000 and len(samples) == 25600
    assert not samples[:4800].any() and not samples[-4800:].any()
    assert np.array_equal(samples[4800:-4800], np.frombuffer(pcm, '<i2').astype(np.float32) / 32768)
    assert not decoder.lock.locked()
