import json
from pathlib import Path

import pytest

from core.utils.learning_intents import learning_action, learning_candidate, rules


@pytest.mark.parametrize('text', [
    '开始复习。', '开始今天的复习', '请帮我开始复习吧',
    '今天复习什么？', '查看今天的复习安排',
])
def test_review_enters_the_authenticated_learning_route(text):
    assert learning_action('reviewStart', text)
    assert learning_candidate(text)


@pytest.mark.parametrize('text', [
    '不要开始复习', '先不要开始今天的复习', '开始复习是什么意思',
    '他说开始复习', '今天复习什么是什么意思', '我今天不想复习',
])
def test_review_does_not_rewrite_negation_narration_or_questions(text):
    assert not learning_action('reviewStart', text)
    assert not learning_candidate(text)


@pytest.mark.parametrize('text', [
    '继续复习。', '请帮我继续今天的复习吧', '接着复习',
])
def test_review_resume_has_its_own_authenticated_learning_route(text):
    assert learning_action('reviewResume', text)
    assert learning_candidate(text)
    assert not learning_action('reviewStart', text)


@pytest.mark.parametrize('text', [
    '不要继续复习', '先不要接着复习', '继续复习是什么意思',
    '他说继续复习', '继续复习吗', '我今天不想继续复习',
])
def test_review_resume_never_drops_a_negation_or_question(text):
    assert not learning_action('reviewResume', text)
    assert not learning_candidate(text)


def test_review_intent_is_the_same_in_both_services():
    other = Path(__file__).resolve().parents[2] / 'manager-api/src/main/resources/education/learning-intents-v2.json'
    assert json.loads(other.read_text('utf8')) == rules()
