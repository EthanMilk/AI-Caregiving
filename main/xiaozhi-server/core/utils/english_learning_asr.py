"""Contextual whole-audio review limited to English dictionary controls.

The fixed UI context contains competing requests as well as supported controls.
It is never a per-recording expected transcript and cannot supply chat text.
"""
import hashlib
import re

from core.utils.bilingual_english import BilingualEnglishVerifier
from core.utils.english_lookup import english_audio_kind
from core.utils.learning_command_review import compact

# sherpa-onnx expects ASCII comma-separated hotwords. Keep the same
# vocabulary and competing requests for every complete-audio review.
UI_CONTEXT = '英语词典,拼读,拼写,发音,其他请求,听写,音乐,录音,声音,回音,拼图,故事,书架'
CONTEXT_SHA256 = hashlib.sha256(UI_CONTEXT.encode()).hexdigest()
COMPACT_CONTEXT = '拼读,拼写,拼音,听写,音乐,录音,声音,回音,拼图'
COMPACT_CONTEXT_SHA256 = hashlib.sha256(COMPACT_CONTEXT.encode()).hexdigest()
DAILY_WRITING_CONFUSERS = frozenset({'天天写', '今天写'})
DAILY_READING_CONFUSERS = frozenset({'天天读', '今天读'})
_BOUNDARY = re.compile(r'[不没无未别勿莫非“”‘’「」『』\"\x27]|什么|为何|为什么|怎么|如何|吗|取消|停止|暂停')
_OTHER_REQUEST = re.compile(r'^(?:我|你|他|她|它|谁|想|让|给|要|会|能|爱|学|练|做|每天|天天|今天|明天|昨天)|听听写|听写|拼图|音乐|录音|声音|回音')
_NEGATIVE_FORM = re.compile(r'(?:请)?(?P<negation>不要|别)(?P<body>[\u3400-\u9fff]{1,2}[读写])(?:吧)?')


def foreign_script_control_candidate(text, playback):
    """A short script mismatch may request two unprompted acoustic reads."""
    if (playback is None or getattr(playback, 'client_is_speaking', True)
            or not re.fullmatch(r'[a-zA-Z]{1,32}', getattr(playback, 'dictionary_query', ''))):
        return False
    value=compact(text)
    return bool(2 <= len(value) <= 5 and re.search(r'[\u3040-\u30ff\uac00-\ud7af]',value)
                and re.fullmatch(r'[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+',value)
                and not _BOUNDARY.search(value) and not _OTHER_REQUEST.search(value))


def unprompted_dictionary_control_candidate(text, playback):
    """An unrelated three-character decode may request full acoustic review."""
    if (playback is None or getattr(playback, 'client_is_speaking', True)
            or not re.fullmatch(r'[a-zA-Z]{1,32}', getattr(playback, 'dictionary_query', ''))):
        return False
    value=compact(text)
    return bool(re.fullmatch(r'[\u3400-\u9fff]{3}',value)
                and not english_audio_kind(value) and not _BOUNDARY.search(value)
                and not _OTHER_REQUEST.search(value) and not english_control_candidate(value,playback))


def _short_phonics_primary_frame(value):
    return bool(re.fullmatch(r'[a-zA-Z]{1,8}|[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]{1,5}', value))


def short_phonics_review_candidate(text, playback):
    """A short unrelated or script-mismatched primary requests evidence only."""
    if (playback is None or getattr(playback, 'client_is_speaking', True)
            or not re.fullmatch(r'[a-zA-Z]{1,32}', getattr(playback, 'dictionary_query', ''))):
        return False
    value = compact(text)
    # A full daily-reading statement can be a short-command misdecode. It
    # may request independent readings, but is never a command text alias.
    # Matching ordinary readings retain the child's original statement.
    return bool(_short_phonics_primary_frame(value)
                and value not in {'好', '好的', '嗯', '哦', '对', '是', '是的', '谢谢', '再见', '你好', '早安', '晚安'}
                and value.casefold() not in {'no', 'nope', 'not', 'stop', 'pause', 'cancel', 'ok', 'okay', 'yes',
                                           'who', 'what', 'why', 'where', 'when', 'which', 'how'}
                and not english_audio_kind(value)
                and not english_control_candidate(value, playback)
                and not re.search(r'谁|哪|几|啥|是否|是不是', value)
                and not _BOUNDARY.search(value)
                and (not _OTHER_REQUEST.search(value) or value in DAILY_READING_CONFUSERS))


def short_phonics_readback_agreement(primary, unprompted, independent):
    """Keep a whole decoded form, with only an optional leading 听 difference."""
    first, other, form = map(compact, (primary, unprompted, independent))
    if (not _short_phonics_primary_frame(first)
            or (not recovery_readback_allowed(first) and first not in DAILY_READING_CONFUSERS)
            or any(not recovery_readback_allowed(text) for text in (other, form))
            or not 2 <= len(other) <= 5 or english_audio_kind(other) != 'phonics'
            or not (form == other or (other.startswith('听') and form == other[1:]))
            or english_audio_kind(form) != 'phonics'):
        return None
    return unprompted


def primary_ctc_independent_phonics(primary, context, unprompted, independent, evidence):
    """Resolve a daily-reading misdecode only with two acoustic models.

    The CTC branch shares the primary model; the independent complete FireRed
    reading supplies the second model. Qwen context is never counted twice.
    Ordinary daily-reading primaries, negatives and dictation stay excluded.
    """
    import math
    first, ui, other, form = map(compact, (primary, context, unprompted, independent))
    if (not re.fullmatch(r'[听天][\u3400-\u9fff]读', first)
            or not recovery_readback_allowed(first)
            or english_audio_kind(ui) != 'phonics'
            or other not in DAILY_READING_CONFUSERS or form != '听拼读'
            or not isinstance(evidence, dict) or evidence.get('status') != 'SPEECH'
            or compact(evidence.get('text', '')) != form
            or evidence.get('scope') != 'COMPLETE_UNCHANGED_PCM'
            or evidence.get('sharedPrimaryAcousticModel') is not True):
        return None
    # Existing CTC acceptance limits still apply. Additionally the supported
    # whole phrase must beat competing requests, rather than merely be close.
    deficit = evidence.get('competitorLogDeficit')
    if (not isinstance(deficit, (int, float)) or isinstance(deficit, bool)
            or not math.isfinite(deficit) or deficit > -math.log(2)):
        return None
    return independent


def unprompted_dictionary_control_agreement(primary, second, third):
    """Two unprompted complete reads must request the same dictionary action.

    Supported three-syllable synonyms can agree on an action without erasing
    extra words. The original primary and both whole readings remain traceable.
    """
    first,other,last=compact(primary),compact(second),compact(third)
    action=english_audio_kind(other); last_action=english_audio_kind(last)
    if (len(first)!=3 or len(other)!=3 or len(last)!=3
            or any(_BOUNDARY.search(value) or _OTHER_REQUEST.search(value) for value in (first,other,last))):
        return None
    if action in {'phonics','spell'} and last_action==action:
        return {'phonics':'听拼读','spell':'听拼写'}[action]
    # A supported complete phonics request from one independent model can
    # agree with a one-character phonetic confusion from the other. Keep the
    # full three-syllable frame and exclude pronouns, speed modifiers and
    # dictation; this is not a mapping of the primary proper noun itself.
    phonics_frame=lambda value:bool(re.fullmatch(r'听[拼听偏篇片天]读',value))
    if ((action=='phonics' and phonics_frame(last))
            or (last_action=='phonics' and phonics_frame(other))):
        return '听拼读'
    return None


def confirmed_unprompted_control(primary, secondary, third):
    """No aliases, dropped syllables, or single biased read can select a control."""
    first,second,last=compact(primary),compact(secondary),compact(third)
    return bool(len(first)==len(second) and second==last and english_audio_kind(second)
                and not _BOUNDARY.search(first) and not _OTHER_REQUEST.search(first))


def confirmed_spelling_readbacks(primary, contextual, readbacks):
    """A contextual spelling correction needs two complete unprompted reads.

    Qwen's contextual and free streams share weights; the callers provide
    free Qwen plus Paraformer, not two copies of the contextual result.
    """
    expected = compact(contextual)
    return bool(english_audio_kind(expected) == 'spell'
                and confirmed_english_control(primary, contextual)
                and len(readbacks) == 2
                and all(isinstance(row, dict) and row.get('status') == 'SPEECH'
                        and compact(row.get('text', '')) == expected for row in readbacks))


def recovery_readback_allowed(text):
    value=compact(text)
    return not _BOUNDARY.search(value) and not _OTHER_REQUEST.search(value)


def control_recovery_readback_allowed(primary, secondary):
    """An ambiguous dictation read may request evidence, never authorize action.

    A genuine dictation primary remains excluded. An unclear three-character
    primary still needs either qualified CTC plus an exact compact read, or
    agreement between two independent unprompted whole-audio reads.
    """
    value=compact(primary)
    return bool(recovery_readback_allowed(secondary)
                or (compact(secondary)=='听听写'
                    and re.fullmatch(r'[\u3400-\u9fff]{2}写',value)
                    and recovery_readback_allowed(value) and not english_audio_kind(value)))


def negative_english_control_candidate(text, playback):
    """Unclear negative controls request unprompted review, never an action."""
    if (playback is None or getattr(playback, 'client_is_speaking', True)
            or not re.fullmatch(r'[a-zA-Z]{1,32}', getattr(playback, 'dictionary_query', ''))):
        return False
    match = _NEGATIVE_FORM.fullmatch(compact(text))
    return bool(match and not _OTHER_REQUEST.search(match['body'])
                and not _BOUNDARY.search(match['body'])
                and english_audio_kind(match['body']) is None)


def confirmed_negative_english_control(primary, secondary):
    first = _NEGATIVE_FORM.fullmatch(compact(primary))
    second = _NEGATIVE_FORM.fullmatch(compact(secondary))
    return bool(first and second and first['negation'] == second['negation']
                and len(first['body']) == len(second['body'])
                and not _OTHER_REQUEST.search(first['body'])
                and not _BOUNDARY.search(first['body'])
                and english_audio_kind(first['body']) is None
                and english_audio_kind(second['body']) is not None)


def english_control_candidate(text, playback, allow_playback=False):
    if (playback is None or (getattr(playback, 'client_is_speaking', True) and not allow_playback)
            or not re.fullmatch(r'[a-zA-Z]{1,32}', getattr(playback, 'dictionary_query', ''))):
        return False
    value = compact(text)
    # This complete three-syllable confuser was observed on the microphone.
    # It requests an independent whole-audio decode, never a text alias.
    if value in DAILY_WRITING_CONFUSERS and getattr(playback, 'client_is_speaking', True):
        return False
    if _BOUNDARY.search(value) or (_OTHER_REQUEST.search(value) and value not in DAILY_WRITING_CONFUSERS):
        return False
    return bool(2 <= len(value) <= 5 and (english_audio_kind(value)
                or re.fullmatch(r'[\u3400-\u9fff]{2}[读写]', value)))


def dictation_ambiguity_candidate(text, playback):
    """A known ambiguous read requests two full acoustic checks, never acts."""
    return bool(playback is not None
                and not getattr(playback, 'client_is_speaking', True)
                and re.fullmatch(r'[a-zA-Z]{1,32}', getattr(playback, 'dictionary_query', ''))
                and compact(text) == '听听写')


def confirmed_english_control(primary, secondary):
    first, second = compact(primary), compact(secondary)
    action = english_audio_kind(second)
    original_action = english_audio_kind(first)
    if first in DAILY_WRITING_CONFUSERS and action != 'spell':
        return False
    return bool(action and len(first) == len(second)
                and not _BOUNDARY.search(first)
                and (not _OTHER_REQUEST.search(first) or first in DAILY_WRITING_CONFUSERS)
                and (original_action is None or original_action == action))


class EnglishLearningRecognizer(BilingualEnglishVerifier):
    """One shared model, with fixed UI context isolated to each audio stream."""
    stream_hotwords = UI_CONTEXT
    stream_max_new_tokens = 48


class CompactEnglishControlRecognizer(BilingualEnglishVerifier):
    """Fixed secondary context; requires separate primary acoustic evidence."""
    stream_hotwords = COMPACT_CONTEXT
    stream_max_new_tokens = 24
