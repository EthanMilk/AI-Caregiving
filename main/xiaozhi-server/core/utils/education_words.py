"""Dictionary lexical bounds are independent of the short acoustic verifier."""
import re
import unicodedata


def normalize_word(value):
    return re.sub(r'\s+', ' ', str(value or '').strip().lower().replace('’', "'").replace('‐', '-').replace('‑', '-'))


def valid_word(value):
    word = normalize_word(value)
    return (len(word) <= 64 and sum('a' <= c <= 'z' for c in word) <= 32
            and bool(re.fullmatch(r"[a-z]+(?:['-][a-z]+)*(?: [a-z]+(?:['-][a-z]+)*)*", word)))


def valid_lookup_word(value):
    word = normalize_word(unicodedata.normalize('NFKC', value))
    if word in {'a.m.', 'p.m.'}:
        return True
    parts = re.split(r"[' -]", word)
    letters = [c for part in parts for c in part if unicodedata.name(c, '').startswith('LATIN ')]
    return (0 < len(word) <= 64 and all(parts) and bool(letters)
            and len(letters) + sum('0' <= c <= '9' for c in word) == sum(map(len, parts))
            and sum(map(len, parts)) <= 32)


def audio_token(letter):
    return {"'": 'apostrophe', '-': 'hyphen', ' ': 'space'}.get(letter, letter)
