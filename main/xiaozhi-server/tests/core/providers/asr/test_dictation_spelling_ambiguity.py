import asyncio
import json
import threading
from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.stop_recognizer import LocalStopRecognizer, confident_dictionary_spelling


def context(query='apple', speaking=False):
    return SimpleNamespace(dictionary_query=query, client_is_speaking=speaking)


def supply_independent_spelling_agreement(provider):
    async def reads(pcm):
        return [{'status': 'SPEECH', 'text': '听拼写。'}, {'status': 'SPEECH', 'text': '听拼写'}]
    provider._unprompted_learning_reads = reads


@pytest.mark.parametrize('text,confidence,expected', [
    ('听 拼写', .9, '听拼写'), ('听 拼写', 1, '听拼写'),
    ('听 拼写', .899999, None), ('听 拼写', float('nan'), None),
    ('听 拼写', float('inf'), None), ('拼写', 1, None),
    ('听 听写', 1, None), ('不要 听 拼写', 1, None),
    ('听 拼写 是 什么 意思', 1, None), ('天天 写', 1, None),
])
def test_complete_competing_acoustic_result_has_no_dropped_words(text, confidence, expected):
    result = {'text': text, 'result': [{'word': word, 'conf': confidence} for word in text.split()]}
    assert confident_dictionary_spelling(result) == expected
    result['result'] = []
    assert confident_dictionary_spelling(result) is None
    result['result'] = [{'word': '拼写', 'conf': 1}]
    assert confident_dictionary_spelling(result) is None


def test_dictionary_decoder_preserves_whole_pcm_and_releases_shared_model_lock():
    provider = object.__new__(LocalStopRecognizer)
    provider.model = object(); provider.lock = threading.Lock()
    pcm = b'\x10\x01' * 32000
    class Decoder:
        def __init__(self, model, rate, grammar):
            assert model is provider.model and rate == 16000
            vocabulary = json.loads(grammar)
            assert all(word in vocabulary for word in ('[unk]', '听 听写', '不要 听 拼写'))
        def SetWords(self, enabled): assert enabled is True
        def AcceptWaveform(self, audio): assert audio is pcm
        def FinalResult(self):
            return json.dumps({'text': '听 拼写', 'result': [
                {'word': '听', 'conf': .95}, {'word': '拼写', 'conf': 1}]})
    provider.decoder_type = Decoder
    assert provider.read_dictionary_control(pcm)['text'] == '听拼写'
    assert not provider.lock.locked()
    provider.lock.acquire()
    assert provider.read_dictionary_control(pcm)['status'] == 'BUSY'
    provider.lock.release()
    assert provider.read_dictionary_control(pcm + b'\0')['status'] == 'INVALID'
    assert provider.read_dictionary_control(pcm * 3)['status'] == 'INVALID'


@pytest.mark.asyncio
@pytest.mark.parametrize('secondary,third,status,accepted', [
    ('听拼写。', '听拼写', 'SPEECH', True),
    ('听听写。', '听拼写', 'SPEECH', False),
    ('不要听拼写。', '听拼写', 'SPEECH', False),
    ('听拼读。', '听拼写', 'SPEECH', False),
    ('听拼写。', '拼写', 'SPEECH', False),
    ('听拼写。', '听拼写', 'UNRESOLVED', False),
    ('听拼写。', '', 'BUSY', False),
    ('TIMEOUT', '听拼写', 'SPEECH', False),
])
async def test_recovery_needs_two_independent_whole_reads_and_preserves_original(secondary, third, status, accepted):
    provider = object.__new__(ASRProvider); provider.language = 'zh'
    supply_independent_spelling_agreement(provider)
    local = SimpleNamespace(read_dictionary_control=lambda _: None)
    contextual = SimpleNamespace(read_speech=lambda _: None)
    provider._stop_recognizer = local; provider._english_learning = contextual
    if accepted:
        provider._dictionary_ctc_reader=SimpleNamespace(read_speech=lambda _:None)
    pcm = b'\x10\x01' * 32000; seen = []
    async def decode(operation, audio, timeout):
        assert audio is pcm
        seen.append(operation)
        if operation == local.read_dictionary_control:
            assert timeout == 1.5
            return {'status': status, 'text': third}
        if accepted and operation==provider._dictionary_ctc_reader.read_speech:
            assert timeout==1.5
            return {'status':'SPEECH','text':'听拼写'}
        assert operation == contextual.read_speech and timeout == 3.5
        if secondary == 'TIMEOUT': raise asyncio.TimeoutError()
        return {'status': 'SPEECH', 'text': secondary}
    provider._optional_native = decode
    original = {'content': '听听写。', 'event': 'Speech', 'language': 'zh'}
    result = await provider._review_dictation_ambiguity(pcm, original, context())
    assert len(seen) == (3 if accepted else 2) and original == {'content': '听听写。', 'event': 'Speech', 'language': 'zh'}
    assert result['content'] == (secondary if accepted else original['content'])
    assert bool(result.get('_learningControlUnclear')) is not accepted
    assert result['_learningAcousticDiagnostic']['status'] == ('CONFIRMED' if accepted else 'UNRESOLVED')


@pytest.mark.asyncio
@pytest.mark.parametrize('text,query,speaking,event', [
    ('不要听听写', 'apple', False, 'Speech'), ('听听写吗', 'apple', False, 'Speech'),
    ('听听写是什么意思', 'apple', False, 'Speech'), ('我想听听写', 'apple', False, 'Speech'),
    ('听听写', '今', False, 'Speech'), ('听听写', '', False, 'Speech'),
    ('听听写', 'apple', True, 'Speech'), ('听听写', 'apple', False, 'Cough'),
    ('天天写', 'apple', False, 'Speech'), ('听音乐', 'apple', False, 'Speech'),
])
async def test_other_requests_negation_playback_and_unrelated_pages_never_enter_recovery(text, query, speaking, event):
    provider = object.__new__(ASRProvider); provider.language = 'zh'
    provider._stop_recognizer = SimpleNamespace(read_dictionary_control=lambda _: None)
    provider._english_learning = SimpleNamespace(read_speech=lambda _: None)
    async def unexpected(*args, **kwargs): pytest.fail('Unrelated request reached constrained decoding')
    provider._optional_native = unexpected
    original = {'content': text, 'event': event}
    assert await provider._review_dictation_ambiguity(bytes(64000), original, context(query, speaking)) is original


@pytest.mark.asyncio
@pytest.mark.parametrize('ui,ctc,accepted', [
    ('听拼写', {'status':'SPEECH','text':'听拼写'}, True),
    ('听听写', {'status':'SPEECH','text':'听拼写'}, False),
    ('不要听拼写', {'status':'SPEECH','text':'听拼写'}, False),
    ('听拼写', {'status':'UNRESOLVED'}, False),
    ('听拼写', {'status':'BUSY'}, False),
    ('听拼写', {'status':'SPEECH','text':'听拼读'}, False),
])
async def test_ctc_fallback_still_requires_independent_whole_audio_agreement(ui,ctc,accepted):
    provider=object.__new__(ASRProvider);provider.language='zh'
    supply_independent_spelling_agreement(provider)
    provider._stop_recognizer=SimpleNamespace(read_dictionary_control=lambda _:None)
    provider._english_learning=SimpleNamespace(read_speech=lambda _:None)
    provider._dictionary_ctc_reader=SimpleNamespace(read_speech=lambda _:None)
    pcm=bytes(64000);seen=[]
    async def decode(operation,audio,timeout):
        assert audio is pcm;seen.append(operation)
        if operation==provider._stop_recognizer.read_dictionary_control:return {'status':'NO_TRANSCRIPT'}
        if operation==provider._english_learning.read_speech:return {'status':'SPEECH','text':ui}
        assert operation==provider._dictionary_ctc_reader.read_speech and timeout==1.5
        return ctc
    provider._optional_native=decode
    original={'content':'听听写。','event':'Speech'}
    result=await provider._review_dictation_ambiguity(pcm,original,context())
    assert result['content']==('听拼写' if accepted else original['content'])
    assert bool(result.get('_learningControlUnclear')) is not accepted
    assert original=={'content':'听听写。','event':'Speech'}
    assert len(seen)==(3 if ui=='听拼写' else 2)


@pytest.mark.asyncio
@pytest.mark.parametrize('ctc,accepted',[
    ({'status':'SPEECH','text':'听拼写'},True),
    ({'status':'UNRESOLVED','freeLogDeficit':4.1913316086491355},False),
    ({'status':'UNRESOLVED','reviewCandidate':'听拼写','unpromptedAgreementRequired':True},False),
    ({'status':'BUSY'},False), (None,False),
])
async def test_two_biased_reads_cannot_override_original_dictation_acoustics(ctc,accepted):
    provider=object.__new__(ASRProvider);provider.language='zh';pcm=bytes(64000)
    supply_independent_spelling_agreement(provider)
    provider._stop_recognizer=SimpleNamespace(read_dictionary_control=lambda _:None)
    provider._english_learning=SimpleNamespace(read_speech=lambda _:None)
    if ctc is not None:provider._dictionary_ctc_reader=SimpleNamespace(read_speech=lambda _:None)
    async def read(operation,audio,timeout):
        assert audio is pcm
        if ctc is not None and operation==provider._dictionary_ctc_reader.read_speech:return ctc
        return {'status':'SPEECH','text':'听拼写'}
    provider._optional_native=read
    original={'content':'听听写','event':'Speech'}
    result=await provider._review_dictation_ambiguity(pcm,original,context())
    assert result['content']==('听拼写' if accepted else '听听写')
    assert bool(result.get('_learningControlUnclear')) is not accepted
    assert original=={'content':'听听写','event':'Speech'}
