"""Lexical limits mirrored by EducationWords; acoustic candidates are single words."""
import re
from core.utils.education_words import normalize_word, valid_word


def normalize_english_word(value):
    if not isinstance(value, str):
        return ''
    word = normalize_word(value)
    if not valid_word(word) or ' ' in word:
        return ''
    return word


def english_word_hint(value):
    if not isinstance(value, str):
        return False
    word = normalize_english_word(value)
    if word:
        return sum('a' <= letter <= 'z' for letter in word) >= 2
    mixed = re.fullmatch(r'(.+?)[\u4e00-\u9fff]{1,2}', value)
    word = normalize_english_word(mixed.group(1)) if mixed else ''
    return bool(word and sum('a' <= letter <= 'z' for letter in word) >= 3)
