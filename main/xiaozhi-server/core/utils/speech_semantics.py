"""Comparison-only semantics. Raw words remain the user's ASR transcript."""
import re

from core.utils.speech_intents import absolute_setting, numeric_reply, number_value, pause_command, standby_command, text_content, comparison_spelling


def comparison_text(text):
    value = comparison_spelling(text).casefold()
    pattern = r'百分之([0-9一二两三四五六七八九十百零〇]+)|([0-9一二两三四五六七八九十百零〇]+)[%％]'
    def percent(match):
        number = number_value(match.group(1) or match.group(2))
        return '百分比' + str(number) if number is not None else match.group(0)
    value = re.sub(pattern, percent, value)
    return re.sub(r'[\s，,。.!！?？、]+', '', value)


def semantic_key(text, percent_context=False):
    bare = numeric_reply(text)
    if bare is not None:
        return ('NUMBER', bare[0], bool(bare[1] or percent_context))
    setting = absolute_setting(text)
    if setting is not None:
        return ('SETTING', *setting)
    if pause_command(text):
        return ('PAUSE',)
    if standby_command(text):
        return ('STANDBY',)
    return ('TEXT', comparison_text(text))


def equivalent_speech(primary, secondary, reference=None):
    implied_percent = getattr(reference, 'setting_kind', '') in ('VOLUME', 'BRIGHTNESS')
    return semantic_key(primary, implied_percent) == semantic_key(secondary, implied_percent)


def echo_text(text):
    bare = numeric_reply(text)
    if bare is not None:
        return str(bare[0])
    return re.sub(r'[\W_]+', '', comparison_text(text)).casefold()


def numbers_in(text):
    value = comparison_spelling(text)
    values = set()
    bare = numeric_reply(value)
    setting = absolute_setting(value)
    if bare is not None:
        values.add(bare[0])
    if setting is not None:
        values.add(setting[1])
    for match in re.finditer(r'(百分之)?([0-9]+|[零〇一二两三四五六七八九十百]+)([%％])?', value):
        token = match.group(2)
        if not token.isascii() and len(token) == 1 and not (match.group(1) or match.group(3)):
            continue  # An embedded 一 in 一会儿 is not a numeric fact.
        number = number_value(token)
        if number is not None:
            values.add(number)
    return values


def targets_in(text):
    value = comparison_spelling(text)
    return {kind for kind, pattern in (('VOLUME', r'音量|声音'), ('BRIGHTNESS', r'屏幕|亮度'),
                                      ('CAMERA', r'摄像头|相机')) if re.search(pattern, value)}


def meaningful_difference(recognized, spoken):
    """Text similarity cannot erase a changed target, value or negation."""
    # Complete commands must take the acoustic path if they were not an
    # exact echo. A long story may already mention both 60 and 100; a global
    # bag of its numbers cannot establish that this new request was spoken.
    if absolute_setting(recognized) is not None:
        return True
    if numbers_in(recognized) - numbers_in(spoken):
        return True
    if targets_in(recognized) - targets_in(spoken):
        return True
    negative = lambda value: bool(re.search(r'不要|不用|不想|不必|别|勿|莫|不调', text_content(value)))
    return negative(recognized) or negative(recognized) != negative(spoken)
