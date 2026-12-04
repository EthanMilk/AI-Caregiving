from copy import deepcopy
from types import SimpleNamespace

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.english_learning_asr import primary_ctc_independent_phonics


def evidence(**changes):
    return {'status': 'SPEECH', 'text': '听拼读', 'scope': 'COMPLETE_UNCHANGED_PCM',
            'sharedPrimaryAcousticModel': True, 'competitorLogDeficit': -4.17, **changes}


@pytest.mark.parametrize('primary', ['听偏读。', '天偏读。', '听拼读', '听听读'])
@pytest.mark.parametrize('other', ['天天读。', '今天读。'])
def test_daily_readback_needs_existing_ctc_acceptance_and_an_independent_complete_form(primary, other):
    assert primary_ctc_independent_phonics(primary, '听拼读', other, '听拼读。', evidence()) == '听拼读。'


@pytest.mark.parametrize('primary', ['天天读', '今天读', '不要听拼读', '别听拼读', '听拼读是什么意思',
                                     '听听写', '听拼写', '亲子读', '我想读', '听拼读然后讲故事', 'apple'])
def test_statements_boundaries_and_other_requests_are_not_rewritten(primary):
    assert primary_ctc_independent_phonics(primary, '听拼读', '天天读', '听拼读', evidence()) is None


@pytest.mark.parametrize('changes', [
    {'status': 'UNRESOLVED'}, {'status': 'BUSY'}, {'status': 'UNAVAILABLE'},
    {'text': '听拼写'}, {'text': '听听读'}, {'scope': 'CROPPED_PCM'},
    {'sharedPrimaryAcousticModel': False}, {'competitorLogDeficit': -.5},
    {'competitorLogDeficit': 0}, {'competitorLogDeficit': None},
    {'competitorLogDeficit': float('nan')}, {'competitorLogDeficit': float('inf')},
    {'competitorLogDeficit': float('-inf')}, {'competitorLogDeficit': True},
])
def test_missing_weak_or_conflicting_ctc_never_authorizes_a_command(changes):
    assert primary_ctc_independent_phonics('听偏读', '听拼读', '天天读', '听拼读', evidence(**changes)) is None


@pytest.mark.parametrize('context,other,form', [
    ('听拼写', '天天读', '听拼读'), ('听拼读', '听写', '听拼读'),
    ('听拼读', '不要听拼读', '听拼读'), ('听拼读', '听音乐', '听拼读'),
    ('听拼读', '天天读', '拼读'), ('听拼读', '天天读', '听听读'),
    ('听拼读', '天天读', '听拼写'), ('听拼读', '天天读', '听拼读然后讲故事'),
])
def test_context_does_not_erase_competing_requests_or_supply_an_unheard_prefix(context, other, form):
    assert primary_ctc_independent_phonics('听偏读', context, other, form, evidence()) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('status,accepted', [('SPEECH', True), ('UNRESOLVED', False), ('BUSY', False), ('timeout', False)])
async def test_final_turn_preserves_pcm_and_evidence_or_repeats_without_chat(status, accepted):
    item = object.__new__(ASRProvider)
    item.language = 'zh'
    context = lambda _: None
    free = lambda _: None
    expert = lambda _: None
    ctc = lambda _: None
    item._english_learning = SimpleNamespace(read_speech=context)
    item._english_lookup = SimpleNamespace(verifier=SimpleNamespace(read_speech=free))
    item._phonics_form_reader = SimpleNamespace(read_speech=expert)
    item._dictionary_ctc_reader = SimpleNamespace(read_speech=ctc)
    audio = b'\x01\x03' * 32000
    calls = []
    primary = {'content': '听偏读。', 'event': 'Speech'}
    before = deepcopy(primary)
    page = SimpleNamespace(dictionary_query='apple', client_is_speaking=False)
    async def read(operation, pcm, timeout):
        assert pcm is audio
        calls.append(operation)
        if operation is ctc:
            assert timeout == 1.5
            if status == 'timeout':
                import asyncio
                raise asyncio.TimeoutError()
            return evidence(status=status)
        return {'status': 'SPEECH', 'text': '天天读' if operation is free else '听拼读'}
    async def unexpected(*args, **kwargs):
        pytest.fail('A verified or disputed phonics turn fell through into chat')
    item._optional_native = read
    item.enrich_lookup = unexpected
    result = await item._finalize_listening(audio, primary, page)
    diagnostic = result['_learningAcousticDiagnostic']
    assert len(calls) == 4 and primary == before and page.dictionary_query == 'apple'
    assert diagnostic['primary'] == '听偏读。' and diagnostic['secondary'] == '天天读'
    assert diagnostic['third'] == '听拼读'
    if accepted:
        assert result['content'] == '听拼读' and result['source'] == 'INDEPENDENT_PHONICS_FORM_REVIEW'
        assert diagnostic['status'] == 'CTC_FORM_VERIFIED' and '_learningControlUnclear' not in result
    else:
        assert result['content'] == '听偏读。' and result['_learningControlUnclear']
        assert diagnostic['status'] == 'CONFLICT'
