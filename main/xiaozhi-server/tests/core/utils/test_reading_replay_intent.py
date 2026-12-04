import pytest
from core.utils.learning_intents import reading_intent


@pytest.mark.parametrize('text', ['重听这一段。', '重听这段', '再听这一段', '重新听这一段',
    '请把这一段再听一遍', '这一段重新听一遍', '再听一遍', '重读这一段'])
def test_spoken_replay_forms_keep_the_same_reading_paragraph(text):
    assert reading_intent(text) == 'replay'


@pytest.mark.parametrize('text', ['不要重听这一段', '别重听这段', '我不想重新听这一段'])
def test_replay_negation_cancels_the_request(text):
    assert reading_intent(text) == 'cancelled'


@pytest.mark.parametrize('text', ['再听', '重听这一段是什么意思', '他说重听这一段', '我今天重听课文'])
def test_unrelated_narratives_and_bare_dictionary_replay_do_not_become_reading_replay(text):
    assert reading_intent(text) != 'replay'
