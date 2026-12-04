"""One-turn context from a verified hardware readback, never from an LLM."""
from dataclasses import dataclass
import json
import re
import time
from core.utils.speech_intents import numeric_reply, definitions, normalize, pause_remainder, pause_command, comparison_spelling


@dataclass(frozen=True)
class SettingContext:
    session_id: str
    kind: str
    at: float
    value_requested: bool = False


def valid_control_context(value):
    return (value in ('VOLUME', 'BRIGHTNESS') if isinstance(value, str) else
            isinstance(value, dict) and set(value) == {'kind', 'valueRequested'}
            and value.get('kind') in ('VOLUME', 'BRIGHTNESS') and value.get('valueRequested') is True)


def _setting_text(text):
    if isinstance(text, str) and text.lstrip().startswith('{'):
        try:
            text = json.loads(text).get('content', '')
        except (ValueError, AttributeError):
            return ''
    if not isinstance(text, str) or len(text) > 100:
        return ''
    return re.sub(r'[\s，,。！!？?、]', '', comparison_spelling(text))


def setting_followup(text):
    value = _setting_text(text)
    value = pause_remainder(value) or value
    pattern = definitions()['followupSettingPattern'].replace('{number}',definitions()['numberPattern'])
    def matches(part):
        return bool(re.fullmatch(pattern, normalize(part)))
    if matches(value):
        return True
    # Repeated spoken retries may share one endpoint. Keep the original ASR
    # text; only pass along the same verified target, not multiple writes.
    for repeats in (2, 3):
        size, remainder = divmod(len(value), repeats)
        if size and not remainder and value[:size] * repeats == value and matches(value[:size]):
            return True
    return False


def setting_candidate(text):
    value = _setting_text(text)
    return (not value.startswith('我的答案是')
            and bool(re.search(definitions()['settingCandidatePattern'].replace('{number}',definitions()['numberPattern']), value)))


def remember_setting(conn, kind, at=None, value_requested=False):
    if kind in ('VOLUME', 'BRIGHTNESS'):
        conn.voice_setting_context = SettingContext(getattr(conn, 'session_id', ''), kind,
                                                    time.monotonic() if at is None else at, value_requested is True)


def current_setting_context(conn, at=None):
    context = getattr(conn, 'voice_setting_context', None)
    now = time.monotonic() if at is None else at
    return context if (isinstance(context, SettingContext) and context.kind in ('VOLUME', 'BRIGHTNESS')
        and context.session_id == getattr(conn, 'session_id', None) and 0 <= now - context.at <= 30) else None


def setting_response(text, value_requested=False):
    """Classify a response without consuming or extending the original TTL."""
    value = _setting_text(text)
    if pause_command(value):
        return 'PAUSE'
    value = pause_remainder(value) or value
    if setting_followup(text) or (value_requested and numeric_reply(value) is not None):
        return 'RELATED'
    if re.fullmatch(r'(?:嗯|呃|额|啊|哦|噢|唔|好的|好吧|那个|这个|谢谢|知道了)+', value) or not value:
        return 'IGNORE'
    # A brief undecodable answer to an actual value question asks again.
    # Clear cancellation, a new topic or another hardware request wins.
    switch = re.search(r'不|别|取消|算了|结束|待机|关机|再见|拜拜|查|学|读|讲|聊|算|打开|关闭|摄像|相机|屏幕|亮度|音量|声音|今天|我想|我好|我很|我有|我累|我的答案', value)
    if value_requested and not switch and re.fullmatch(r'[\u4e00-\u9fff]{1,4}', value):
        return 'REPEAT'
    return 'CLEAR'


def matches_setting_capture(conn, capture, at=None):
    context = current_setting_context(conn, at)
    if not getattr(capture, 'setting_kind', ''):
        return context is None
    return (context is not None and context.kind == capture.setting_kind
            and context.at == getattr(capture, 'setting_context_at', None)
            and context.session_id == getattr(capture, 'setting_context_session', None)
            and context.value_requested == getattr(capture, 'setting_value_requested', False))


def take_setting_context(conn, text, at=None, capture=None):
    if capture is not None and not matches_setting_capture(conn, capture, at):
        return None  # Do not consume another question created while ASR queued.
    context = current_setting_context(conn, at)
    if context is not None and setting_response(text, context.value_requested) in ('IGNORE', 'REPEAT', 'PAUSE'):
        return None  # Noise never consumes a real question, nor refreshes it.
    conn.voice_setting_context = None
    if context is not None:
        if setting_followup(text):
            return context.kind
        value = _setting_text(text)
        if context.value_requested and numeric_reply(pause_remainder(value) or value) is not None:
            return {'kind': context.kind, 'valueRequested': True}
    return None
