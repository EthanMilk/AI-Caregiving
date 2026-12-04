from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from core.utils.english_words import normalize_english_word
from core.utils.english_lookup import EnglishLookupRecognizer, validated_english_candidate


@pytest.mark.parametrize('word',["internationalization", "mother-in-law", "can't", 'a'*32])
def test_extended_word_acoustic_agreement_and_confirmation_use_dictionary_bounds(word):
    obj = object.__new__(EnglishLookupRecognizer)
    obj.model, obj.decoder = object(), MagicMock()
    obj.verifier = SimpleNamespace(read_word=MagicMock(return_value={'status':'WORD','word':word}))
    candidate, diagnostic = obj.analyze(b'\0'*32000, word)
    assert candidate is None and diagnostic['status']=='PRIMARY_BILINGUAL_AGREEMENT'
    obj.decoder.assert_not_called()
    candidate, _ = obj.analyze(b'\0'*32000, word+'猫')
    assert candidate['word']==word and candidate['requiresConfirmation'] is True
    assert validated_english_candidate(candidate,'AUDIO')['word']==word
    assert validated_english_candidate(candidate,'TEXT') is None


@pytest.mark.parametrize('word',['a'*33,'cat dog','cat--dog','-cat','cat-','cat/dog',None])
def test_single_word_extension_never_turns_sentences_or_invalid_input_into_candidates(word):
    assert not normalize_english_word(word)
