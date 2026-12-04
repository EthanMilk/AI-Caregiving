import json
from pathlib import Path

import pytest

from core.utils.learning_intents import learning_action, learning_candidate, rules


@pytest.mark.parametrize('text', [
    '英语单词。', '英语词典', '英文词典', '打开英语词典',
    '请帮我查英语单词', '查英文字母',
])
def test_module_entry_is_an_explicit_local_learning_request(text):
    assert learning_action('englishDictionaryEntry', text)
    assert learning_candidate(text)


@pytest.mark.parametrize('text', [
    '不要查英语单词', '别打开英语词典', '我不想查英语单词',
    '英语单词很好玩', '我们在聊英语词典', '我的名字是英语单词',
])
def test_negations_and_conversation_do_not_open_the_dictionary(text):
    assert not learning_action('englishDictionaryEntry', text)
    assert not learning_candidate(text)


def test_backend_and_voice_gateway_share_the_same_intent_contract():
    backend = (Path(__file__).resolve().parents[3].parent /
               'manager-api/src/main/resources/education/learning-intents-v2.json')
    assert rules() == json.loads(backend.read_text('utf8'))
