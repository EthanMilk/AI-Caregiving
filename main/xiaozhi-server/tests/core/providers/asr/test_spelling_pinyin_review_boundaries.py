"""No device/audio playback: complete-input agreement and conflict routing."""
from types import SimpleNamespace

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.speech_decision import decide_input
from core.utils.speech_input import capture_playback


def page(query='apple', speaking=False):
    return capture_playback(SimpleNamespace(sentence_id='reply', interruption_mode='asr',
        client_is_speaking=speaking, education_mode={'kind': 'dictionary', 'query': query}))


def provider():
    p = object.__new__(ASRProvider)
    p.language = 'zh'
    p.fast_stop = False
    p._english_learning = SimpleNamespace(read_speech=lambda _: None)
    p._english_lookup = SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _: None))
    p._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    return p


@pytest.mark.asyncio
@pytest.mark.parametrize('size', [64000, 250240])
@pytest.mark.parametrize('counter', ['不要听拼音', '别听拼音', '听拼音是什么意思',
    '他说“听拼音”', '听音乐', '听录音', '听听写', '听拼写', '看这个字的笔顺', '下个字'])
async def test_valid_looking_pinyin_primary_does_not_override_explicit_competing_read(size, counter):
    p = provider(); pcm = bytes(size); original = {'content': '听拼音。', 'event': 'Speech'}
    async def read(operation, audio, timeout):
        assert operation == p._chinese_learning.read_speech and audio is pcm
        return {'status': 'SPEECH', 'text': counter}
    p._optional_native = read
    async def unexpected(*args, **kwargs):
        pytest.fail('Unresolved pinyin conflict escaped to further correction or lookup')
    p._review_reading_command = p.enrich_lookup = unexpected
    result = await p._finalize_listening(pcm, original, page('明天'))
    assert result['content'] == original['content'] and result['_learningControlUnclear']
    assert result['_learningAcousticDiagnostic']['status'] == 'CONFLICT'
    assert decide_input(result, page('明天')).action == 'REPEAT'
    assert original == {'content': '听拼音。', 'event': 'Speech'}


@pytest.mark.asyncio
@pytest.mark.parametrize('readback', ['听拼音', '请听拼音', '听偏音', '天平面'])
async def test_same_pinyin_action_and_unclassified_readback_preserve_valid_primary(readback):
    p = provider(); original = {'content': '听拼音。', 'event': 'Speech'}
    async def read(*args, **kwargs):
        return {'status': 'SPEECH', 'text': readback}
    p._optional_native = read
    result = await p._recognize_chinese_learning(bytes(64000), original, page('明天'))
    from core.utils.learning_command_review import compact
    assert compact(result['content']) == compact(original['content']) and not result.get('_learningControlUnclear')


@pytest.mark.asyncio
@pytest.mark.parametrize('size', [64000, 250240, 480000])
@pytest.mark.parametrize('primary', ['听偏写', '偏翩写', '天天写', '今天写'])
@pytest.mark.parametrize('evidence', ['agreement', 'missing', 'busy', 'timeout', 'negation', 'dictation', 'shortened'])
async def test_spelling_context_correction_requires_two_complete_unprompted_reads(size, primary, evidence):
    p = provider(); pcm = b'\x10\x01' * (size // 2); seen = []
    if evidence == 'missing':
        p._chinese_learning = None
    async def read(operation, audio, timeout):
        assert audio is pcm
        seen.append(operation)
        if operation == p._english_learning.read_speech:
            return {'status': 'SPEECH', 'text': '听拼写。'}
        assert timeout == 2.5
        if operation == p._english_lookup.verifier.read_speech:
            return {'status': 'SPEECH', 'text': '听拼写。'}
        if evidence == 'busy':
            return {'status': 'BUSY'}
        if evidence == 'timeout':
            raise TimeoutError()
        text = {'negation': '不要听拼写', 'dictation': '听听写', 'shortened': '拼写'}.get(evidence, '听拼写。')
        return {'status': 'SPEECH', 'text': text}
    p._optional_native = read
    original = {'content': primary, 'event': 'Speech'}
    result = await p._recognize_english_learning(pcm, original, page())
    if evidence == 'agreement':
        assert result['content'] == '听拼写。'
        assert result['source'] == 'UNPROMPTED_SPELLING_CONTROL_REVIEW'
        assert not result.get('_learningControlUnclear') and len(seen) == 3
    else:
        assert result['content'] == primary and result['_learningControlUnclear']
        assert decide_input(result, page()).action == 'REPEAT'
    assert original == {'content': primary, 'event': 'Speech'}


@pytest.mark.asyncio
async def test_confirmed_spelling_is_terminal_and_does_not_enter_further_lookup_correction():
    p = provider(); pcm = bytes(64000)
    async def read(operation, audio, timeout):
        assert audio is pcm
        return {'status': 'SPEECH', 'text': '听拼写'}
    async def unexpected(*args, **kwargs):
        pytest.fail('Resolved spelling entered later correction/lookup')
    p._optional_native = read
    p._review_reading_command = p.enrich_lookup = unexpected
    result = await p._finalize_listening(pcm, {'content': '听偏写', 'event': 'Speech'}, page())
    assert result['content'] == '听拼写' and result['source'] == 'UNPROMPTED_SPELLING_CONTROL_REVIEW'


@pytest.mark.asyncio
@pytest.mark.parametrize('counter', ['听拼写。', '听听写', '不要听拼写', '拼写', None])
async def test_spelling_during_playback_needs_unprompted_agreement_before_interrupting(monkeypatch, counter):
    from core.providers.asr import fun_local
    p = provider(); pcm = bytes(250240); seen = []
    async def generate(audio, probe, multilingual):
        assert audio is pcm
        return [{'text': '听偏写。'}]
    p._bounded_generate = generate
    monkeypatch.setattr(fun_local, 'lang_tag_filter', lambda text: {'content': text, 'event': 'Speech'})
    if counter is None:
        p._chinese_learning = None
    async def read(operation, audio, timeout=2.5):
        assert audio is pcm
        seen.append(operation)
        if operation == p._english_learning.read_speech or operation == p._english_lookup.verifier.read_speech:
            return {'status': 'SPEECH', 'text': '听拼写。'}
        return {'status': 'SPEECH', 'text': counter}
    p._optional_native = read
    result = await p._recognize_complete(pcm, playback=page(speaking=True))
    if counter == '听拼写。':
        assert result['content'] == '听拼写。' and len(seen) == 3
        assert decide_input(result, page(speaking=True)).action == 'ACCEPT'
    else:
        assert result['content'] == '听偏写。' and result['_playbackUncertain']
        assert decide_input(result, page(speaking=True)).action == 'IGNORE'
