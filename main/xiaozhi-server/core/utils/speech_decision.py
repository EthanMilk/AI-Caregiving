"""One input disposition before chat, device writes, grading or observations.

These are verifiable routing boundaries, not a fabricated ASR confidence or
speaker identity score. Original words are retained for accepted input.
"""
from dataclasses import dataclass
import re

from core.utils.device_control_context import setting_response
from core.utils.speech_input import recognition_issue, playback_echo, playback_backchannel
from core.utils.speech_intents import text_content


@dataclass(frozen=True)
class InputDecision:
    action: str
    reason: str


def decide_input(result, playback, language='auto'):
    if isinstance(result, dict) and result.get('_acousticNoWords') is True:
        return InputDecision('IGNORE', 'NO_ACOUSTIC_WORDS')
    if isinstance(result, dict) and result.get('_isolatedLetterUnclear') is True:
        return InputDecision('IGNORE' if playback.client_is_speaking else 'REPEAT',
                             'DICTIONARY_TARGET_UNCLEAR')
    if isinstance(result, dict) and result.get('_playbackEchoConfirmed'):
        return InputDecision('IGNORE', 'ACOUSTIC_ECHO')
    if isinstance(result, dict) and result.get('_playbackUncertain'):
        return InputDecision('REPEAT' if result.get('_playbackPauseRequested') else 'IGNORE',
                             'ACOUSTIC_DISAGREEMENT')
    if isinstance(result, dict) and result.get('_learningControlUnclear'):
        return InputDecision('REPEAT', 'LEARNING_CONTROL_UNCLEAR')
    if isinstance(result, dict) and result.get('_lookupTargetUnclear'):
        return InputDecision('REPEAT', 'DICTIONARY_TARGET_UNCLEAR')
    issue = recognition_issue(result, language)
    if issue == 'NON_SPEECH' or not any(char.isalnum() for char in text_content(result)):
        return InputDecision('IGNORE', 'NON_SPEECH')
    if issue:
        return InputDecision('REPEAT', issue)
    if isinstance(result, dict) and result.get('englishUncertain') is True:
        from core.utils.chinese_learning_asr import chinese_learning_context
        from core.utils.english_lookup import validated_english_candidate
        # A bare, unverified foreign fragment must not replace a confirmed
        # Chinese page with an empty English-pending mode. Explicit English
        # requests and independently supported candidates keep their routes.
        if (chinese_learning_context(playback, during_playback=True)
                and re.fullmatch(r"[a-zA-Z][a-zA-Z'’\-]{0,63}[\s。.!！?？]*", text_content(result))
                and validated_english_candidate(result.get('englishCandidate'), 'AUDIO') is None):
            # An unverified fragment under the device's own explanation must
            # neither pause it nor replace the current Chinese lookup object.
            return InputDecision('IGNORE' if playback.client_is_speaking else 'REPEAT',
                                 'LEARNING_LANGUAGE_UNCLEAR')
    if playback_backchannel(playback, result):
        return InputDecision('IGNORE', 'PLAYBACK_BACKCHANNEL')
    if playback_echo(playback, result):
        return InputDecision('IGNORE', 'PLAYBACK_ECHO')
    if getattr(playback, 'setting_kind', '') in ('VOLUME', 'BRIGHTNESS'):
        state = setting_response(text_content(result), getattr(playback, 'setting_value_requested', False))
        if state in ('IGNORE', 'REPEAT'):
            return InputDecision(state, 'SETTING_ACK' if state == 'IGNORE' else 'SETTING_VALUE_UNCLEAR')
    return InputDecision('ACCEPT', 'ACCEPTED')
