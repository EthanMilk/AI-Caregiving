import asyncio
from types import SimpleNamespace

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.english_learning_asr import short_phonics_review_candidate, short_phonics_readback_agreement


def page(query='apple', speaking=False):
    return SimpleNamespace(dictionary_query=query, client_is_speaking=speaking)


def provider():
    item = object.__new__(ASRProvider)
    item.language = 'zh'
    item._english_lookup = SimpleNamespace(verifier=SimpleNamespace(read_speech=lambda _: None))
    item._phonics_form_reader = SimpleNamespace(read_speech=lambda _: None)
    return item


@pytest.mark.asyncio
@pytest.mark.parametrize('primary_text', ['新曲？', '清清楚。', '気？', '気づて。', '先。', 'Thank。', 'Think。', '清清楚楚。'])
@pytest.mark.parametrize('other,form', [('听，听，读。', '听读'), ('听拼读。', '拼读'), ('听听读', '听听读'), ('听读。', '听读'), ('拼读。', '拼读')])
async def test_two_unprompted_whole_readings_can_recover_a_primary_lost_syllable(other, form, primary_text):
    item = provider(); audio = b'\x10\x01' * 32000; calls = []
    async def read(operation, pcm, timeout):
        assert pcm is audio
        calls.append(operation)
        assert timeout == (2.5 if operation is item._english_lookup.verifier.read_speech else 3.0)
        return {'status': 'SPEECH', 'text': other if operation is item._english_lookup.verifier.read_speech else form}
    item._optional_native = read
    primary = {'content': primary_text, 'event': 'Speech'}
    result = await item._review_short_phonics_control(audio, primary, page())
    assert result['content'] == other and result['source'] == 'INDEPENDENT_SHORT_PHONICS_REVIEW'
    assert result['_learningAcousticDiagnostic']['primary'] == primary_text
    assert result['_learningAcousticDiagnostic']['third'] == form
    assert len(calls) == 2 and primary == {'content': primary_text, 'event': 'Speech'}


@pytest.mark.parametrize('other,form', [
    ('新曲', '新曲'), ('李白', '李白'), ('故事', '故事'),
    ('听听读', '拼读'), ('听拼读', '听读'), ('听拼读', '听听读'),
    ('听篇读', '听读'), ('请听读', '听读'), ('听拼写', '听拼写'),
    ('不要听读', '听读'), ('听听读', '不要听读'), ('听听写', '听听读'),
    ('听听读是什么意思', '听读'), ('听听读', '听读是什么意思'),
    ('听听读然后讲故事', '听读'), ('听听读', ''),
])
def test_real_words_boundaries_and_different_complete_forms_do_not_create_a_control(other, form):
    assert short_phonics_readback_agreement('新曲？', other, form) is None


@pytest.mark.parametrize('text', ['不要', '停止', '取消', '听写', '拼读', '音乐', '录音', '声音', '我想', '李白是谁', '听拼读是什么意思', '好', '好的', '嗯', '谢谢', '听偏读', '听拼写', 'NO', 'not', 'stop', 'pause', 'cancel', 'who', 'where', 'how'])
def test_a_supported_or_explicit_competing_request_does_not_enter_short_recovery(text):
    assert not short_phonics_review_candidate(text, page())


@pytest.mark.asyncio
@pytest.mark.parametrize('query,speaking,event,language', [
    ('今', False, 'Speech', 'zh'), ('apple', True, 'Speech', 'zh'),
    ('apple', False, 'Music', 'zh'), ('apple', False, 'Speech', 'en'),
    ('', False, 'Speech', 'zh'),
])
async def test_wrong_context_cannot_invoke_the_readers(query, speaking, event, language):
    item = provider(); item.language = language
    async def unexpected(*args, **kwargs):
        pytest.fail('Unrelated context invoked the phonics readers')
    item._optional_native = unexpected
    primary = {'content': '新曲', 'event': event}
    assert await item._review_short_phonics_control(bytes(64000), primary, page(query, speaking)) is primary


@pytest.mark.asyncio
@pytest.mark.parametrize('failure', ['BUSY', 'UNAVAILABLE', 'NO_TRANSCRIPT', 'timeout'])
async def test_unavailable_evidence_preserves_the_original_turn(failure):
    item = provider()
    async def read(operation, *args, **kwargs):
        if operation is item._phonics_form_reader.read_speech:
            if failure == 'timeout':
                raise asyncio.TimeoutError()
            return {'status': failure}
        return {'status': 'SPEECH', 'text': '听听读'}
    item._optional_native = read
    primary = {'content': '新曲', 'event': 'Speech'}
    assert await item._review_short_phonics_control(bytes(64000), primary, page()) is primary


@pytest.mark.asyncio
async def test_finalized_verified_short_form_is_not_overwritten_by_later_routes():
    item = provider(); audio = bytes(64000)
    async def read(operation, *args, **kwargs):
        return {'status': 'SPEECH', 'text': '听读' if operation is item._phonics_form_reader.read_speech else '听听读'}
    item._optional_native = read
    async def unexpected(*args, **kwargs):
        pytest.fail('Verified short form fell through into a later route')
    item._review_unrelated_dictionary_control = unexpected
    result = await item._finalize_listening(audio, {'content': '新曲？', 'event': 'Speech'}, page())
    assert result['content'] == '听听读' and result['source'] == 'INDEPENDENT_SHORT_PHONICS_REVIEW'


@pytest.mark.asyncio
@pytest.mark.parametrize('primary_text', ['清清楚。', '気づて。', '先。'])
async def test_a_disputed_phonics_read_asks_again_before_unrelated_or_foreign_chat(primary_text):
    item = provider()
    async def read(operation, *args, **kwargs):
        return {'status': 'SPEECH', 'text': '听拼写' if operation is item._phonics_form_reader.read_speech else '听听读'}
    item._optional_native = read
    async def unexpected(*args, **kwargs):
        pytest.fail('A disputed phonics turn fell into a later recognition or chat route')
    item._review_foreign_learning_script = unexpected
    result = await item._finalize_listening(bytes(64000), {'content': primary_text, 'event': 'Speech'}, page())
    assert result['content'] == primary_text and result['_learningControlUnclear']
    assert result['_learningAcousticDiagnostic']['status'] == 'CONFLICT'


@pytest.mark.asyncio
@pytest.mark.parametrize('word', ['新曲', '李白', '擎天柱', '猫', 'Thank', 'cat', 'apple', 'A'])
async def test_matching_complete_reads_of_real_words_do_not_become_phonics(word):
    item = provider()
    async def read(*args, **kwargs):
        return {'status': 'SPEECH', 'text': word}
    item._optional_native = read
    result = await item._review_short_phonics_control(bytes(64000), {'content': word, 'event': 'Speech'}, page())
    assert result['content'] == word and '_learningControlUnclear' not in result and 'source' not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,other,expert', [('Thank', '新曲', '新曲'), ('近着', '清楚', '近处'), ('苹果', '香蕉', '香蕉')])
async def test_conflicting_complete_readings_repeat_without_changing_the_dictionary_word(primary, other, expert):
    item = provider()
    async def read(operation, *args, **kwargs):
        return {'status': 'SPEECH', 'text': expert if operation is item._phonics_form_reader.read_speech else other}
    item._optional_native = read
    result = await item._review_short_phonics_control(bytes(64000), {'content': primary, 'event': 'Speech'}, page())
    assert result['content'] == primary and result['_learningControlUnclear'] and 'source' not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('primary,other,expert', [('Thank', 'thank。', '感谢'), ('cat', 'Cat', '凯特'), ('A', 'a', '诶')])
async def test_primary_and_bilingual_word_agreement_is_not_overridden_by_a_nonphonics_homophone(primary, other, expert):
    item = provider()
    async def read(operation, *args, **kwargs):
        return {'status': 'SPEECH', 'text': expert if operation is item._phonics_form_reader.read_speech else other}
    item._optional_native = read
    result = await item._review_short_phonics_control(bytes(64000), {'content': primary, 'event': 'Speech'}, page())
    assert result['content'] == primary and '_learningControlUnclear' not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('statement', ['天天读', '今天读'])
async def test_a_retained_daily_reading_statement_does_not_become_a_playback_command(statement):
    item = provider(); calls = []
    async def read(operation, *args, **kwargs):
        calls.append(operation)
        return {'status': 'SPEECH', 'text': statement}
    item._optional_native = read
    result = await item._review_short_phonics_control(bytes(64000), {'content': statement, 'event': 'Speech'}, page())
    assert len(calls) == 2 and result['content'] == statement
    assert 'source' not in result and '_learningControlUnclear' not in result


@pytest.mark.asyncio
@pytest.mark.parametrize('statement', ['天天读', '今天读'])
async def test_actual_conflicting_whole_readings_cannot_skip_into_chat_from_a_daily_reading_confuser(statement):
    item = provider(); audio = bytes(64000)
    async def read(operation, pcm, **kwargs):
        assert pcm is audio
        return {'status': 'SPEECH', 'text': '天拼读' if operation is item._phonics_form_reader.read_speech else '听天读'}
    item._optional_native = read
    async def unexpected(*args, **kwargs):
        pytest.fail('Disputed daily-reading confuser fell into chat or another recognition route')
    item._review_foreign_learning_script = unexpected
    result = await item._finalize_listening(audio, {'content': statement, 'event': 'Speech'}, page())
    assert result['content'] == statement and result['_learningControlUnclear']
    assert result['_learningAcousticDiagnostic']['secondary'] == '听天读'
    assert result['_learningAcousticDiagnostic']['third'] == '天拼读'


@pytest.mark.asyncio
@pytest.mark.parametrize('statement', ['天天读', '今天读'])
@pytest.mark.parametrize('other,expert', [('听拼读。', '听拼读'), ('听拼读。', '拼读'), ('听听读。', '听读')])
async def test_only_two_actual_complete_command_readings_can_recover_a_daily_reading_confuser(statement, other, expert):
    item = provider()
    async def read(operation, *args, **kwargs):
        return {'status': 'SPEECH', 'text': expert if operation is item._phonics_form_reader.read_speech else other}
    item._optional_native = read
    result = await item._review_short_phonics_control(bytes(64000), {'content': statement, 'event': 'Speech'}, page())
    assert result['content'] == other and result['source'] == 'INDEPENDENT_SHORT_PHONICS_REVIEW'
    assert result['_learningAcousticDiagnostic']['primary'] == statement


@pytest.mark.parametrize('text', ['不要天天读', '天天读是什么意思', '我天天读', '每天读', '今天读完', '天天写', '今天写'])
def test_daily_reading_review_does_not_expand_to_negations_questions_or_other_statements(text):
    assert not short_phonics_review_candidate(text, page())


def provider_without_form_reader():
    item = provider()
    item._phonics_form_reader = None
    item._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    return item


@pytest.mark.asyncio
@pytest.mark.parametrize('second,third,accepted,unclear', [
    ('听拼读。', '听拼读', True, False),
    ('听拼读', '天天读', False, True),
    ('听拼读', '不要听拼读', False, True),
    ('天天读', '天天读', False, False),
    ('听拼读', '拼读', False, True),
])
async def test_missing_optional_form_model_uses_only_exact_existing_whole_audio_consensus(second, third, accepted, unclear):
    item = provider_without_form_reader(); audio = bytes(64000); calls = []
    async def read(operation, pcm, timeout):
        assert pcm is audio and timeout == 2.5
        calls.append(operation)
        return {'status': 'SPEECH', 'text': second if operation is item._english_lookup.verifier.read_speech else third}
    item._optional_native = read
    original = {'content': '天天读', 'event': 'Speech'}
    result = await item._review_short_phonics_control(audio, original, page())
    assert len(calls) == 2 and original['content'] == '天天读'
    assert result['content'] == (second if accepted else original['content'])
    assert bool(result.get('_learningControlUnclear')) is unclear
    assert (result.get('source') == 'UNPROMPTED_SHORT_PHONICS_CONSENSUS') is accepted
    if accepted:
        assert result['_learningAcousticDiagnostic']['readers'] == 'QWEN_AND_PARAFORMER'
        assert result['_learningAcousticDiagnostic']['completeOriginalPcm'] is True
        async def forbidden(*args, **kwargs):
            pytest.fail('Verified full-audio consensus fell through into another route')
        item._review_foreign_learning_script = forbidden
        finalized = await item._finalize_listening(audio, original, page())
        assert finalized['source'] == 'UNPROMPTED_SHORT_PHONICS_CONSENSUS'


@pytest.mark.asyncio
async def test_missing_an_independent_reader_cannot_authorize_a_fallback():
    item = provider_without_form_reader(); item._chinese_learning = None
    async def forbidden(*args, **kwargs):
        pytest.fail('Incomplete model pair invoked recognition')
    item._optional_native = forbidden
    original = {'content': '天天读', 'event': 'Speech'}
    assert await item._review_short_phonics_control(bytes(64000), original, page()) is original


@pytest.mark.asyncio
@pytest.mark.parametrize('primary', ['不要天天读', '天天读是什么意思', '我的答案是16', '16', '我天天读'])
async def test_fallback_keeps_negations_questions_and_answers_out_of_control_recovery(primary):
    item = provider_without_form_reader()
    async def forbidden(*args, **kwargs):
        pytest.fail('An explicit statement or answer invoked control recovery')
    item._optional_native = forbidden
    original = {'content': primary, 'event': 'Speech'}
    assert await item._review_short_phonics_control(bytes(64000), original, page()) is original
