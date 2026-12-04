"""Review short Chinese over playback without guessing words or device actions."""
import re

from core.utils.fast_stop import explicit_stop
from core.utils.speech_input import playback_echo, playback_backchannel, recognition_issue
from core.utils.speech_semantics import equivalent_speech
from core.utils.speech_intents import absolute_setting, numeric_reply, pause_remainder, pause_command, normalize
from core.utils.speech_semantics import echo_text
from difflib import SequenceMatcher


def owns_playback_boundary(conn, playback):
    sentence = getattr(conn, 'sentence_id', None)
    if sentence == playback.sentence_id:
        return True
    return (not getattr(conn, 'client_is_speaking', False)
            and getattr(conn, 'client_abort', False)
            and getattr(conn, 'playback_abort_boundary', None) == (playback.sentence_id, sentence))


async def pause_captured_playback(conn, playback):
    """Pause only the captured reply or recognize its exact earlier abort."""
    if not owns_playback_boundary(conn, playback):
        return False
    if getattr(conn, 'client_is_speaking', False):
        from core.handle.abortHandle import handleAbortMessage
        await handleAbortMessage(conn)
    return owns_playback_boundary(conn, playback)


def confirmed_playback_request(result, playback):
    """Only complete, independently supported non-echo speech may preempt.

    This decides reversible playback suspension, never an action/observation.
    A primary transcript alone, a noisy mixed fragment or a failed verifier
    cannot become permission to cancel the currently audible reply.
    """
    if (getattr(playback, 'interruption_mode', None) != 'asr'
            or not getattr(playback, 'client_is_speaking', False)
            or not getattr(playback, 'sentence_id', None)
            or not isinstance(result, dict) or recognition_issue(result, 'zh')
            or result.get('_playbackUncertain') or result.get('_playbackEchoConfirmed')):
        return False
    evidence = result.get('_playbackAcousticDiagnostic')
    if (not isinstance(evidence, dict) or evidence.get('status') not in
            {'AGREEMENT', 'SEMANTIC_AGREEMENT', 'ACOUSTIC_ENGLISH_CONTROL'}):
        return False
    text = result.get('content')
    return (isinstance(text, str) and bool(text.strip())
            and not playback_echo(playback, result) and not playback_backchannel(playback, result))


def s31_playback_proof(result, playback, *, board_confirmed=False):
    """Cancel active S31 playback only with independently confirmed input."""
    if board_confirmed or confirmed_playback_request(result, playback):
        return True
    if not isinstance(result, dict):
        return False
    if explicit_stop(result):
        return result.get('source') in ('LOCAL_STOP', 'QWEN_PLAYBACK_STOP')
    from core.utils.speech_intents import standby_command
    return result.get('source') == 'LOCAL_STANDBY' and standby_command(result.get('content', ''))


def clean_text(value):
    return re.sub(r'[\s，,。.!！?？、]+', '', str(value or ''))


def reviewable_playback(pcm, primary, playback):
    # A native spelling clip plus the unchanged two-second pre-roll can make
    # a short, hesitant user request exceed six seconds. Keep one bounded
    # whole-input review instead of treating that mixture as fresh chat.
    english_context = bool(getattr(playback,'english_demo_word','') or re.fullmatch(
        r'[A-Za-z]{1,32}',getattr(playback,'dictionary_query','')))
    max_bytes = 320000 if english_context else 192000
    if (getattr(playback, 'interruption_mode', None) != 'asr'
            or not getattr(playback, 'client_is_speaking', False)
            or not isinstance(primary, dict) or recognition_issue(primary, 'zh')
            or not isinstance(pcm, bytes) or len(pcm) % 2 or not 5760 <= len(pcm) <= max_bytes):
        return False
    text = clean_text(primary.get('content'))
    # Native letter audio can produce a mixed fragment such as "A你".
    # A single Han character must not let that fragment bypass acoustic
    # review and interrupt the device as a fresh child's statement.
    supported = (bool(re.fullmatch(r'[\u4e00-\u9fff0-9%％]{2,40}', text))
                 and len(re.findall(r'[\u4e00-\u9fff]', text)) >= 2) or absolute_setting(text) is not None
    supported = supported or bool(re.fullmatch(
        r'(?:[A-Za-z]{1,32}[\u4e00-\u9fff]|[\u4e00-\u9fff][A-Za-z]{1,32})', text))
    supported = supported or bool(re.fullmatch(r'[A-Za-z][\u4e00-\u9fff0-9%％]{2,39}', text))
    # A decoder can turn the speaker's fading Chinese audio into an English
    # phrase. Overlapping conversational phrases need the same independent
    # readback, including when the old reply drains before ASR returns.
    phrase = primary.get('content')
    if isinstance(phrase, str):
        supported = supported or bool(re.fullmatch(
            r"[A-Za-z][A-Za-z'-]{0,23}(?:\s+[A-Za-z][A-Za-z'-]{0,23}){1,7}[.!?。！？]*", phrase.strip()))
    supported = supported or (getattr(playback, 'setting_kind', '') and numeric_reply(text) is not None)
    return (bool(supported)
            and text not in {'好的', '好啊', '好呀', '谢谢', '谢谢你', '知道了', '明白了'}
            and not explicit_stop(primary) and not playback_echo(playback, primary)
            and not playback_backchannel(playback, primary))


def contaminated_pause(text, playback):
    """Two decoders can agree on the same mixture of user and loudspeaker.

    An unclear suffix matching our actual reference cannot become a fresh
    child statement or a guessed value. A complete new setting/question keeps
    its normal acoustic comparison; only pausing is allowed on uncertainty.
    """
    remainder = pause_remainder(text)
    if not remainder or absolute_setting(remainder) is not None:
        return False
    suffix = echo_text(remainder)
    spoken = echo_text(getattr(playback,'playback_echo_current_text',''))
    if len(suffix)<4 or not spoken:
        return False
    if suffix in spoken:
        return True
    blocks = SequenceMatcher(None,suffix,spoken,autojunk=False).get_matching_blocks()
    coverage = sum(block.size for block in blocks if block.size>=3)
    return coverage >= 5 and coverage / len(suffix) >= .6


def reviewed_playback(primary, readback, playback, english_control_review=False, *, spelling_readbacks=()):
    """Require whole, independently decoded speech before changing a transcript.

    Camera, standby, volume writes and arbitrary sentences are never promoted
    from a disagreeing second decoder. An unclear fragment alone cannot
    interrupt playback. A recognizable pause/setting request can pause for
    clarification, without sending suspect words to chat or observations.
    A fixed English UI review may confirm its exact dictionary control only.
    """
    primary_text = primary.get('content', '')
    secondary = readback.get('text', '') if isinstance(readback, dict) else ''
    result = dict(primary)
    def compound_pause(value):
        remainder = pause_remainder(value)
        prefix = normalize(value)[:-len(remainder)] if remainder else ''
        # Bare 停 at the start of a garbled word (e.g. 停要...) is not a
        # verified request. Both independent whole-input decoders must agree
        # that an explicit pause precedes an unclear suffix.
        return bool(prefix and pause_command(prefix, early=True))
    pause_requested = (absolute_setting(primary_text) is not None
                       or (compound_pause(primary_text) and compound_pause(secondary)))
    def uncertain():
        result['_playbackUncertain'] = True
        result['_playbackPauseRequested'] = pause_requested
        return result
    status = readback.get('status', 'UNAVAILABLE') if isinstance(readback, dict) else 'UNAVAILABLE'
    diagnostic = {'status': status, 'primaryText': primary_text, 'reviewText': secondary}
    result['_playbackAcousticDiagnostic'] = diagnostic
    if status != 'SPEECH' or not isinstance(secondary, str) or not secondary.strip():
        return uncertain()
    if contaminated_pause(primary_text,playback) or contaminated_pause(secondary,playback):
        diagnostic['status'] = 'MIXED_PAUSE_REFERENCE'
        return uncertain()
    if clean_text(primary_text) == clean_text(secondary):
        diagnostic['status'] = 'AGREEMENT'
        return result
    if equivalent_speech(primary_text, secondary, playback):
        diagnostic['status'] = 'SEMANTIC_AGREEMENT'
        return result
    if playback_echo(playback, secondary):
        diagnostic['status'] = 'ACOUSTIC_ECHO'
        result['_playbackEchoConfirmed'] = True
        return result
    # Never override explicit negation, quoted speech, or a question about a
    # command with a guessed action from a second model.
    if re.search(r'不|别|莫|勿|[“”‘’「」『』\"]|什么|为何|为什么|怎么|吗', primary_text):
        diagnostic['status'] = 'PRESERVED_BOUNDARY'
        return uncertain()
    if english_control_review:
        from core.utils.english_learning_asr import (
            english_control_candidate, confirmed_english_control, confirmed_spelling_readbacks, CONTEXT_SHA256)
        from core.utils.english_lookup import english_audio_kind
        if (english_control_candidate(primary_text, playback, allow_playback=True)
                and confirmed_english_control(primary_text, secondary)):
            if (english_audio_kind(secondary) == 'spell' and english_audio_kind(primary_text) is None
                    and not confirmed_spelling_readbacks(primary_text, secondary, spelling_readbacks)):
                diagnostic['status'] = 'UNCONFIRMED_SPELLING_CONTROL'
                return uncertain()
            diagnostic.update(status='ACOUSTIC_ENGLISH_CONTROL', fixedUiContextSha256=CONTEXT_SHA256)
            if spelling_readbacks:
                diagnostic.update(unpromptedReadbacks=spelling_readbacks, completeOriginalPcm=True,
                                  contextAndUnpromptedQwenShareWeights=True)
            result.update(content=secondary, source='QWEN3_ENGLISH_PLAYBACK_CONTROL')
            result.pop('englishCandidate', None)
            result.pop('englishUncertain', None)
            return result
    if explicit_stop(secondary):
        diagnostic['status'] = 'ACOUSTIC_STOP'
        result.update(content=secondary, source='QWEN_PLAYBACK_STOP')
        result.pop('englishCandidate', None)
        result.pop('englishUncertain', None)
        return result
    diagnostic['status'] = 'DISAGREEMENT'
    return uncertain()
