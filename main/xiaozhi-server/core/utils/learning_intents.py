"""Shared learning candidate gate; device authorization remains separate."""
from functools import lru_cache
import json
from pathlib import Path
import re


@lru_cache(maxsize=1)
def rules():
    return json.loads((Path(__file__).resolve().parents[1] / 'resources/learning_intents_v2.json').read_text('utf-8'))


def normalize_learning(text, reading=False):
    value = re.sub(r'[，,。！!？?、\s]+$', '', str(text).strip())
    prefixes = sorted((p for p in rules()['politePrefixes'] if not reading or p != '我想听'),key=len,reverse=True)
    for _ in range(3):
        value = re.sub(r'^(?:'+'|'.join(map(re.escape,prefixes))+')','',value)
    return value


def learning_candidate(text):
    value = normalize_learning(text)
    if value in {'继续','重播','再听'} or re.match(r'不要|不用|别|不想',value):
        return False
    if re.match(r'(?:(?:我(?:们)?|你(?:们)?|他(?:们)?|她(?:们)?)(?:家的?)?(?:孩子|宝宝)?|孩子|爸爸|妈妈)的名字',value):
        return False
    return (learning_action('englishDictionaryEntry', text)
            or learning_action('reviewStart', text)
            or learning_action('reviewResume', text)
            or bool(re.search(rules()['candidatePattern'],value)))


def learning_action(name,text):
    return bool(re.fullmatch(rules()['actions'].get(name,r'(?!)'),normalize_learning(text)))


def reading_intent(text):
    # Keep “听” when “我想听” would otherwise be stripped as a generic prefix.
    normalized = normalize_learning(text, reading=True).strip()
    actions = rules()['readingActions']
    if re.fullmatch(actions['rejectBook'], normalized):
        return 'rejectBook'
    parts = re.split(r'[，,、；;。]\s*', normalized)
    if len(parts) == 2:
        first, second = map(reading_intent, parts)
        if first == 'shelf' and second == 'ordinal':
            return 'shelfSelect'
        if first in {'rejectBook', 'cancelledTitle'} and second in {'title', 'restartTitle'}:
            return 'restartTitle' if second == 'restartTitle' else 'title'
        if first == 'cancelled' and second == 'replay':
            return 'replay'
    negative = re.match(rules()['readingNegation'], normalized)
    if negative:
        normalized = normalized[negative.end():]
    normalized = re.sub(r'^(?:问一下|问)', '', normalized)
    for action, pattern in actions.items():
        if re.fullmatch(pattern, normalized):
            return ('cancelledTitle' if action == 'title' else 'cancelled') if negative else action
    return None
