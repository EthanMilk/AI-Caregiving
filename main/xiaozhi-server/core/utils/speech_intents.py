"""Shared intent definitions. Parsing never runs a tool or alters ASR text."""
from functools import lru_cache
from importlib.resources import files
import json
import re
from unicodedata import normalize as normalize_unicode


# Match the bounded arithmetic form checked by Manager API's PetSafety.
_OPERAND = r'(?:[0-9]{1,4}|[零一二三四五六七八九两]|[一二三四五六七八九]?十[一二三四五六七八九]?)'
_ARITHMETIC = re.compile(
    rf'(?:请问\s*)?{_OPERAND}\s*(?:加|减|乘以|乘|除以|\+|-|×|÷)\s*{_OPERAND}'
    r'\s*(?:等于|得|是)\s*(?:几|多少)[。!?]*'
)


def complete_arithmetic(text):
    if not isinstance(text, str) or len(text) > 64:
        return False
    value = normalize_unicode('NFKC', text).strip().lstrip(',，、。!? \t\r\n')
    return _ARITHMETIC.fullmatch(value) is not None


@lru_cache(maxsize=1)
def definitions():
    path = files('core').joinpath('resources').joinpath('speech_intents_v1.json')
    value = json.loads(path.read_text('utf-8'))
    if value.get('version') != 1:
        raise ValueError('UNSUPPORTED_SPEECH_INTENTS')
    return value


def text_content(value):
    if isinstance(value, dict):
        return str(value.get('content') or '')
    return str(value or '')


def quoted(text):
    return bool(re.search(r'[“”‘’「」『』\"]', text))


def comparison_spelling(text):
    value = text_content(text)
    for source,target in sorted(definitions()['orthography'].items(),key=lambda item:len(item[0]),reverse=True):
        value = value.replace(source,target)
    return value


def normalize(text):
    value = re.sub(r'[，,。！!？?、\s]', '', comparison_spelling(text))
    prefixes = definitions()['assistantAliases'] + definitions()['politePrefixes']
    pattern = r'^(?:' + '|'.join(map(re.escape, sorted(prefixes, key=len, reverse=True))) + ')'
    for _ in range(3):
        value = re.sub(pattern, '', value)
    return value


def pause_comparison(text):
    """Compare a pause clause; never strip words from the actual transcript."""
    value = normalize(text)
    hesitations = '|'.join(map(re.escape, definitions().get('pauseHesitations', ())))
    if hesitations:
        value = re.sub(r'^(?:'+hesitations+r'){1,2}|(?:'+hesitations+r'){1,2}$','',value)
    return normalize(value)


def pause_command(text, early=False):
    text = text_content(text)
    if quoted(text):
        return False
    config = definitions()
    verbs = [v for v in config['pauseVerbs'] if not early or v not in config['earlyPauseExcluded']]
    pattern = config['pausePattern'].replace('{verbs}', '|'.join(map(re.escape, verbs)))
    return bool(re.fullmatch(pattern, pause_comparison(text)))


@lru_cache(maxsize=1)
def _session_control_patterns():
    config = definitions()
    return tuple((intent, re.compile(config['sessionControlPattern'].replace(
        '{verbs}', '|'.join(map(re.escape, config[verbs])))))
        for intent, verbs in (('STANDBY', 'standbyVerbs'), ('END_CHAT', 'endChatVerbs')))


def session_control(text):
    text = text_content(text)
    if quoted(text):
        return None
    value = normalize(text)
    return next((intent for intent, pattern in _session_control_patterns() if pattern.fullmatch(value)), None)


def standby_command(text):
    """Whether this command ends the active interaction."""
    return session_control(text) is not None


def pause_remainder(text):
    """Comparison-only split; a prefix does not authorize its following words."""
    text = text_content(text)
    if quoted(text):
        return None
    value = normalize(text)
    # Longest complete pause avoids interpreting 停一下 as 停 + 一下.
    for cut in range(min(30,len(value)-1),0,-1):
        if pause_command(value[:cut]):
            return value[cut:]
    return None


def number_value(text):
    """Only conventional 0..100 forms; repeated units are not numbers."""
    if not isinstance(text, str):
        return None
    value = comparison_spelling(text).replace('两', '二').replace('〇', '零')
    if re.fullmatch(r'[0-9]+', value):
        result = int(value) if len(value) <= 4 else -1
    elif re.fullmatch(r'[零一二三四五六七八九]{1,3}', value):
        result = int(''.join(str('零一二三四五六七八九'.index(ch)) for ch in value))
    elif value in ('百', '一百'):
        result = 100
    elif re.fullmatch(r'[一二三四五六七八九]?十[一二三四五六七八九]?', value):
        before, after = value.split('十')
        result = ('零一二三四五六七八九'.index(before) if before else 1) * 10 + ('零一二三四五六七八九'.index(after) if after else 0)
    else:
        return None
    return result if 0 <= result <= 100 else None


def numeric_reply(text):
    value = re.sub(r'[\s，,。.!！?？、]', '', comparison_spelling(text))
    matched = re.fullmatch(r'(百分之)?([0-9一二两三四五六七八九十百零〇]+)([%％])?(?:吧)?', value)
    if not matched:
        return None
    number = number_value(matched.group(2))
    return (number, bool(matched.group(1) or matched.group(3))) if number is not None else None


def absolute_setting(text):
    text = text_content(text)
    if quoted(text):
        return None
    config = definitions()
    for entry in config['absoluteSettings']:
        pattern = entry['pattern'].replace('{number}', config['numberPattern'])
        matched = re.fullmatch(pattern, normalize(text))
        if matched:
            number = number_value(matched.group(1))
            return (entry['kind'], number) if number is not None else None
    return None
