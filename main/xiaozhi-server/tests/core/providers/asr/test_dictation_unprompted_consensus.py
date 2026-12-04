"""A biased spelling read must not rewrite the correctly heard dictation request."""
import asyncio
from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.speech_decision import decide_input


@pytest.mark.asyncio
@pytest.mark.parametrize('qwen,chinese,accepted', [
    ('听拼写。', '听拼写', True), ('听，拼写。', '听拼写', True),
    ('听，听写。', '听听写', False),
    ('听听写', '听拼写', False), ('听拼写', '听听写', False),
    ('不要听拼写', '听拼写', False), ('听拼写', '不要听拼写', False),
    ('听拼写是什么意思', '听拼写', False), ('听拼写', '听拼写是什么意思', False),
    ('拼写', '听拼写', False), ('听拼写', '拼写', False),
    ('天天写', '天天写', False), ('听拼读', '听拼读', False),
    ('', '听拼写', False), ('听拼写', '', False),
    ('BUSY', '听拼写', False), ('听拼写', 'BUSY', False),
    ('TIMEOUT', '听拼写', False), ('听拼写', 'TIMEOUT', False),
    ('UNAVAILABLE', '听拼写', False), ('听拼写', 'UNAVAILABLE', False),
])
async def test_context_and_ctc_cannot_outvote_two_complete_unprompted_readers(qwen, chinese, accepted):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    local = SimpleNamespace(read_dictionary_control=lambda _: None)
    context = SimpleNamespace(read_speech=lambda _: None)
    ctc = SimpleNamespace(read_speech=lambda _: None)
    free = SimpleNamespace(read_speech=lambda _: None)
    independent = SimpleNamespace(read_speech=lambda _: None)
    provider._stop_recognizer = local
    provider._english_learning = context
    provider._dictionary_ctc_reader = ctc
    provider._english_lookup = SimpleNamespace(verifier=free)
    provider._chinese_learning = independent
    pcm = b'\x10\x01' * 48000
    calls = []
    async def read(operation, audio, timeout):
        assert audio is pcm
        calls.append(operation)
        if operation == local.read_dictionary_control:
            assert timeout == 1.5
            return {'status': 'NO_TRANSCRIPT'}
        if operation == context.read_speech:
            assert timeout == 3.5
            return {'status': 'SPEECH', 'text': '听拼写。'}
        if operation == ctc.read_speech:
            assert timeout == 1.5
            # The observed false positive passed the old CTC threshold even
            # though a dictation competitor scored better than spelling.
            return {'status': 'SPEECH', 'text': '听拼写', 'competitorLogDeficit': 1.210911473357246,
                    'scope': 'COMPLETE_UNCHANGED_PCM', 'sharedPrimaryAcousticModel': True}
        assert timeout == 2.5 and operation in (free.read_speech, independent.read_speech)
        text = qwen if operation == free.read_speech else chinese
        if text == 'TIMEOUT':
            raise asyncio.TimeoutError()
        if text in ('BUSY', 'UNAVAILABLE'):
            return {'status': text}
        return {'status': 'SPEECH', 'text': text}
    provider._optional_native = read
    snapshot = SimpleNamespace(dictionary_query='apple', client_is_speaking=False)
    original = {'content': '听听写。', 'event': 'Speech', 'language': 'zh'}
    result = await provider._review_dictation_ambiguity(pcm, original, snapshot)
    assert len(calls) == 5
    assert original == {'content': '听听写。', 'event': 'Speech', 'language': 'zh'}
    assert result['content'] == ('听拼写。' if accepted else original['content'])
    assert bool(result.get('_learningControlUnclear')) is not accepted
    assert result['_learningAcousticDiagnostic']['contextReadback'] == '听拼写。'
    assert result['_learningAcousticDiagnostic']['contextAndUnpromptedQwenShareWeights']
    if not accepted:
        assert decide_input(result, snapshot).reason == 'LEARNING_CONTROL_UNCLEAR'


@pytest.mark.asyncio
@pytest.mark.parametrize('missing', ['qwen', 'chinese', 'both'])
async def test_missing_independent_readers_cannot_authorize_spelling(missing):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    provider._stop_recognizer = SimpleNamespace(read_dictionary_control=lambda _: None)
    provider._english_learning = SimpleNamespace(read_speech=lambda _: None)
    provider._dictionary_ctc_reader = SimpleNamespace(read_speech=lambda _: None)
    if missing == 'qwen':
        provider._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    if missing == 'chinese':
        provider._english_lookup = SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _: None))
    async def read(*args, **kwargs):
        return {'status': 'SPEECH', 'text': '听拼写'}
    provider._optional_native = read
    original = {'content': '听听写', 'event': 'Speech'}
    result = await provider._review_dictation_ambiguity(bytes(64000), original,
                    SimpleNamespace(dictionary_query='apple', client_is_speaking=False))
    assert result['content'] == original['content'] and result['_learningControlUnclear']
