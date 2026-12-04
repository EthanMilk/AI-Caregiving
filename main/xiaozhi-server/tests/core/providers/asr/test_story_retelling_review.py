from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.learning_command_review import review_scope, retelling_prefix_review
from core.utils.speech_input import capture_playback
from core.utils.speech_decision import decide_input


PRIMARY = '我的附数是，小松鼠在书页的折角找到了借书卡。'
SECONDARY = '我的复述是小松鼠在输页的折角找到了借书卡'


@pytest.mark.parametrize('mode,expected', [
    ({'kind': 'story', 'branch': 1}, True), ({'kind': 'story', 'branch': 2}, True),
    ({'kind': 'story'}, False), ({'kind': 'story', 'branch': True}, False),
    ({'kind': 'lesson', 'branch': 1}, False), ({'kind': 'dictionary', 'branch': 1}, False),
])
def test_retell_review_uses_immutable_chosen_story_branch(mode, expected):
    conn = SimpleNamespace(education_mode=mode, client_is_speaking=False)
    snapshot = capture_playback(conn)
    conn.education_mode = {}
    assert snapshot.story_retelling is expected
    assert (review_scope(PRIMARY, snapshot) == 'retell') is expected


def test_whole_read_confirms_only_prefix_without_copying_a_different_narrative_glyph():
    assert retelling_prefix_review(PRIMARY, SECONDARY) == PRIMARY.replace('我的附数是', '我的复述是', 1)


@pytest.mark.parametrize('colon', ['：', ':'])
def test_intro_colon_is_punctuation_and_body_disagreement_rule_is_unchanged(colon):
    secondary = SECONDARY.replace('我的复述是', '我的复述是' + colon)
    assert retelling_prefix_review(PRIMARY, secondary) == PRIMARY.replace('我的附数是', '我的复述是', 1)
    assert retelling_prefix_review(PRIMARY, secondary.replace('借书卡', '借收卡')) is None
    assert retelling_prefix_review(PRIMARY, secondary.replace('书卡', '书:卡')) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('third,status,accepted', [
    ('我的复述是：小松鼠在书页的折角找到了借书卡。', 'SPEECH', True),
    ('我的复述是，小松鼠在书页的折角找到了借收卡。', 'SPEECH', True),
    ('我的复述是小松鼠没有找到借书卡', 'SPEECH', False),
    ('我的复述是小松鼠在输页的折角找到了借书卡', 'SPEECH', False),
    ('我的复数是小松鼠在书页的折角找到了借收卡', 'SPEECH', False),
    ('', 'BUSY', False), ('', 'UNAVAILABLE', False), ('', 'NO_SPEECH', False),
    ('', 'TIMEOUT', False), ('', 'ERROR', False),
])
async def test_independent_retell_fallback_preserves_original_body_and_shared_audio(third, status, accepted):
    provider = object.__new__(ASRProvider)
    primary = '我的复数是小松鼠在书页的折角找到了借收卡。'
    pcm = bytes(269440)
    chinese = SimpleNamespace(read_speech=lambda _: None)
    bilingual = SimpleNamespace(read_speech=lambda _: None)
    provider._chinese_learning = chinese
    provider._english_lookup = SimpleNamespace(verifier=bilingual)
    calls = []
    async def read(operation, audio, timeout):
        assert audio is pcm
        calls.append((operation, timeout))
        if operation == chinese.read_speech:
            assert timeout == 2.5
            return {'status': 'SPEECH', 'text': SECONDARY}
        assert operation == bilingual.read_speech and timeout == 4.0
        if status == 'TIMEOUT':
            raise TimeoutError()
        if status == 'ERROR':
            raise RuntimeError('optional reader unavailable')
        return {'status': status, 'text': third}
    provider._optional_native = read
    snapshot = capture_playback(SimpleNamespace(education_mode={'kind': 'story', 'branch': 1}))
    original = {'content': primary, 'event': 'Speech'}
    result = await provider._review_learning_control(pcm, original, snapshot)
    assert len(calls) == 2
    assert original == {'content': primary, 'event': 'Speech'}
    assert result['content'] == (primary.replace('我的复数是', '我的复述是', 1) if accepted else primary)
    assert bool(result.get('_learningControlUnclear')) is not accepted
    diagnostic = result['_learningAcousticDiagnostic']
    assert diagnostic['secondary'] == SECONDARY
    assert diagnostic['thirdStatus'] == ('UNAVAILABLE' if status == 'ERROR' else status)
    assert diagnostic['status'] == ('CONFIRMED' if accepted else 'UNRESOLVED')
    if not accepted:
        assert decide_input(result, snapshot).reason == 'LEARNING_CONTROL_UNCLEAR'


@pytest.mark.asyncio
@pytest.mark.parametrize('review', [{'status': 'BUSY'}, {'status': 'SPEECH', 'text': '我不要复述'},
                                  {'status': 'SPEECH', 'text': SECONDARY}])
async def test_retell_fallback_requires_first_cue_evidence_and_a_different_reader(review):
    provider = object.__new__(ASRProvider)
    decoder = SimpleNamespace(read_speech=lambda _: None)
    provider._chinese_learning = decoder
    provider._english_lookup = SimpleNamespace(verifier=decoder)
    calls = []
    async def read(operation, audio, timeout):
        calls.append(operation)
        return review
    provider._optional_native = read
    snapshot = capture_playback(SimpleNamespace(education_mode={'kind': 'story', 'branch': 1}))
    original = {'content': '我的复数是小松鼠在书页的折角找到了借收卡。', 'event': 'Speech'}
    result = await provider._review_learning_control(bytes(192000), original, snapshot)
    assert len(calls) == 1
    assert result['content'] == original['content']


@pytest.mark.parametrize('secondary', [
    '我的复述是小松鼠在书页找到了借书卡',
    '我的复述是小松鼠没有找到借书卡',
    '我的复述是我今天在学校很难过', '我想讲一个新故事', '',
])
def test_dropped_added_or_different_narratives_cannot_be_used_as_a_retelling(secondary):
    assert retelling_prefix_review(PRIMARY, secondary) is None


@pytest.mark.asyncio
async def test_selected_reader_gets_same_complete_audio_and_original_narrative_is_preserved():
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    pcm = b'\x10\x01' * 96000
    decoder = SimpleNamespace(read_speech=lambda _: None)
    provider._chinese_learning = decoder
    async def read(operation, audio, timeout):
        assert operation == decoder.read_speech and audio is pcm and timeout == 2.5
        return {'status': 'SPEECH', 'text': SECONDARY}
    provider._optional_native = read
    original = {'content': PRIMARY, 'event': 'Speech'}
    snapshot = capture_playback(SimpleNamespace(education_mode={'kind': 'story', 'branch': 1}))
    result = await provider._review_learning_control(pcm, original, snapshot)
    assert result['content'] == PRIMARY.replace('我的附数是', '我的复述是', 1)
    assert result['_learningAcousticDiagnostic']['secondary'] == SECONDARY
    assert original['content'] == PRIMARY


@pytest.mark.asyncio
@pytest.mark.parametrize('review', [{'status': 'BUSY'}, {'status': 'UNAVAILABLE'},
    {'status': 'SPEECH', 'text': '我的复述是小松鼠没有找到借书卡'}])
async def test_unresolved_prefix_does_not_escape_to_chat_or_replace_child_story(review):
    provider = object.__new__(ASRProvider)
    provider.language = 'zh'
    provider._chinese_learning = SimpleNamespace(read_speech=lambda _: None)
    async def read(*args, **kwargs): return review
    async def unexpected(*args, **kwargs): pytest.fail('Unresolved retelling escaped to chat')
    provider._optional_native = read
    provider.enrich_lookup = unexpected
    snapshot = capture_playback(SimpleNamespace(education_mode={'kind': 'story', 'branch': 1}))
    original = {'content': PRIMARY, 'event': 'Speech'}
    result = await provider._finalize_listening(bytes(192000), original, snapshot)
    assert result['content'] == PRIMARY
    assert decide_input(result, snapshot).reason == 'LEARNING_CONTROL_UNCLEAR'


@pytest.mark.parametrize('text', ['我的复述是，书页有折角。', '不要复述故事。',
    '他说“我的附数是，小松鼠找到了卡”', '我的复数是三加四i。'])
def test_other_contexts_and_negations_keep_their_original_meaning(text):
    snapshot = capture_playback(SimpleNamespace(education_mode={'kind': 'lesson'}))
    assert review_scope(text, snapshot) != 'retell'
