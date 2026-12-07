"""Conservative recognition checks; never invent or silently rewrite a command."""
import re
import time
from difflib import SequenceMatcher
from dataclasses import dataclass, replace
from core.utils.speech_semantics import echo_text, meaningful_difference
from core.utils.speech_intents import numeric_reply, pause_command, standby_command, pause_comparison


_S31_ADDRESS = re.compile(
    r"(?P<prefix>\s*(?:(?:你好|您好|哈喽|嗨)[，,、\s]*)?)(?:袁仔|元崽)在(?P<suffix>[吗嗎][？?。！!\s]*)"
)
_S31_AMBIGUOUS_ADDRESS = re.compile(
    r"(?P<prefix>\s*)(?P<name>有人在[单單]|[连連]在[单單]|人在在|人仔在|"
    r"[元袁原圆圓园園源][\u3400-\u9fff]在)(?P<suffix>[吗嗎][？?。！!\s]*)"
)


def _s31_address_text(conn, result, playback):
    if ((getattr(conn, "features", None) or {}).get("s31_dialogue_ui_v1") is not True
            or getattr(conn, "education_mode", None)
            or playback.client_is_speaking or getattr(conn, "client_is_speaking", False)):
        return ""
    pet_name = (getattr(conn, "pet_settings", None) or {}).get("petName")
    if assistant_name(conn) != "元仔" and pet_name != "元仔":
        return ""
    if isinstance(result, dict):
        if (result.get("event") not in (None, "", "Speech")
                or result.get("language") not in (None, "", "zh", "zh-CN", "zh-TW", "yue")
                or result.get("_asrStatus")):
            return ""
        text = result.get("content")
    else:
        text = result
    return text if isinstance(text, str) else ""


def s31_address_review_candidate(conn, result, playback):
    text = _s31_address_text(conn, result, playback)
    match = _S31_AMBIGUOUS_ADDRESS.fullmatch(text)
    if match is None or match["name"] == "元仔在" or _S31_ADDRESS.fullmatch(text):
        return None
    # Keep the whole competing question. The local decoder must actually
    # choose the registered name over this speaker's observed alternative.
    return (match["name"] + "吗").translate(str.maketrans("單連圓園帶", "单连圆园带"))


def correct_s31_address(conn, result, playback, *, acoustic_confirmation=False):
    """Resolve a whole address before using it for both the caption and the reply."""
    text = _s31_address_text(conn, result, playback)
    match = _S31_ADDRESS.fullmatch(text)
    if not match and acoustic_confirmation:
        match = _S31_AMBIGUOUS_ADDRESS.fullmatch(text)
    if not match:
        return result
    corrected = match["prefix"] + "元仔在" + match["suffix"]
    return {**result, "content": corrected} if isinstance(result, dict) else corrected


def consume_direct_wake_repeat(conn, result, playback):
    """Only the first transcript after this physical wake can duplicate its signal."""
    phrase = getattr(conn, 'direct_wake_phrase', None)
    text = result.get('content') if isinstance(result, dict) else result
    if not phrase or not isinstance(text, str) or not text.strip():
        return False
    conn.direct_wake_phrase = None
    if (playback.client_is_speaking or getattr(conn, 'client_is_speaking', False)
            or isinstance(result, dict) and result.get('event') not in (None, '', 'Speech')):
        return False
    # Match the entire utterance, including optional greetings. Never strip
    # a wake prefix from a real question, a quoted remark or a safety request.
    spoken = re.sub(r'[\s，,。.!！?？、]+', '', text)
    return re.fullmatch(r'(?:你好|您好|哈喽|嗨)?' + re.escape(phrase)
                        + r'(?:你好|您好|哈喽|嗨)?', spoken) is not None


def standalone_profile_wake(conn, result):
    profile = getattr(conn, 's31_stream_wake_profile', None)
    if not profile:
        return False
    if isinstance(result, dict):
        if (result.get('event') not in (None, '', 'Speech', 'Speech_Noise')
                or result.get('_asrStatus')):
            return False
        result = result.get('content')
    return (isinstance(result, str) and
            re.sub(r'[\s，,。.!！?？、]+', '', result) == profile[0])


@dataclass(frozen=True)
class PlaybackSnapshot:
    interruption_mode: str
    client_is_speaking: bool
    playback_stopped_at: float
    sentence_id: object
    playback_echo_current_sentence: object
    playback_echo_current_text: str
    playback_echo_history: tuple
    wake_greeting: bool = False
    learning_repeat_word: str = ''
    english_demo_word: str = ''
    captured_at: float = None
    setting_kind: str = ''
    setting_value_requested: bool = False
    listen_acknowledged: bool = False
    setting_context_at: float = None
    setting_context_session: str = ''
    pinyin_demo_character: str = ''
    reading_library: bool = False
    dictionary_query: str = ''
    lesson_language: str = ''
    story_retelling: bool = False
    preroll_playback_reference: object = None
    lesson_answer_min_chars: int = 0
    learning_kind: str = ''
    s31_quality: bool = False


def mandarin_retry(playback, result, language):
    if (not getattr(playback, 's31_quality', False) or playback.client_is_speaking
            or playback.lesson_language or playback.dictionary_query
            or language not in ('zh', 'zh-cn', 'zh_cn') or not isinstance(result, dict)
            or result.get('language') not in ('ja', 'ko')):
        return False
    return recognition_issue(result, language) == 'LANGUAGE_MISMATCH'


def ambiguous_character_lookup(text):
    # The dictionary resolves an ambiguous isolated ming2 from the active
    # character if possible, and offers both spellings otherwise.
    return re.sub(r'^((?:请)?(?:帮我)?)明(字怎么写[。！？!?\s]*)$', r'\1名\2', text)


def capture_playback(conn, at=None):
    """Freeze the reference BEFORE ASR yields, not when its result returns.

    Playback can finish or a new reply can start during inference. That must
    not turn audio captured over the old story into a new user's expression.
    """
    at = time.monotonic() if at is None else at
    from core.utils.device_control_context import current_setting_context
    setting = current_setting_context(conn, at)
    mode = getattr(conn, 'education_mode', {})
    # A lookup inside a lesson keeps its run/cursor so that "continue class"
    # can return to it. The dictionary controls still own the visible word.
    dictionary_query = (str(mode.get('query') or '')[:32]
                        if mode.get('kind') in {'dictionary', 'lesson'} else '')
    english_lookup = bool(dictionary_query and dictionary_query.isascii()
                          and any(char.isalpha() for char in dictionary_query))
    return PlaybackSnapshot(
        getattr(conn, 'interruption_mode', 'vad'),
        getattr(conn, 'client_is_speaking', False),
        getattr(conn, 'playback_stopped_at', -100),
        getattr(conn, 'sentence_id', None),
        getattr(conn, 'playback_echo_current_sentence', None),
        getattr(conn, 'playback_echo_current_text', '')[-4096:],
        tuple(getattr(conn, 'playback_echo_history', ())[-8:]),
        bool(getattr(conn, 'sentence_id', None) and
             getattr(conn, 'wake_greeting_sentence', None) == conn.sentence_id),
        (getattr(conn, 'education_playback_word', '')
         if (not getattr(conn, 'client_is_speaking', False)
             and getattr(conn, 'device_listening_after_sentence', None) == getattr(conn, 'sentence_id', None)
             and getattr(conn, 'education_playback_sentence', None) == getattr(conn, 'sentence_id', None)
             and getattr(conn, 'education_mode', {}).get('query') == getattr(conn, 'education_playback_word', '')) else ''),
        (getattr(conn, 'education_playback_word', '')
         if getattr(conn, 'education_playback_sentence', None) == getattr(conn, 'sentence_id', None) else ''),
        at,
        setting.kind if setting is not None else '',
        setting.value_requested if setting is not None else False,
        bool(not getattr(conn, 'client_is_speaking', False) and getattr(conn, 'sentence_id', None)
             and getattr(conn, 'device_listening_after_sentence', None) == getattr(conn, 'sentence_id', None)),
        setting.at if setting is not None else None,
        setting.session_id if setting is not None else '',
        (getattr(conn,'education_pinyin_character','') if getattr(conn,'education_playback_kind','')=='pinyin'
         and getattr(conn,'education_playback_sentence',None)==getattr(conn,'sentence_id',None) else ''),
        getattr(conn, 'education_mode', {}).get('kind') == 'library',
        dictionary_query,
        ('zh' if mode.get('kind') == 'lesson' and mode.get('asrLanguage') == 'zh'
         and not english_lookup else ''),
        bool(mode.get('kind') == 'story' and type(mode.get('branch')) is int
             and mode['branch'] in (1, 2)),
        lesson_answer_min_chars=(mode['answerMinChars'] if mode.get('kind')=='lesson'
            and type(mode.get('answerMinChars')) is int and 2<=mode['answerMinChars']<=8 else 0),
        learning_kind=(mode.get('kind','') if mode.get('kind') in {'lesson','dictionary','read','story','library'} else ''),
        s31_quality=getattr(conn, 's31_quality_session', False),
    )


def extend_capture_playback(first, received):
    """Add only references already present when later PCM arrived.

    One spoken story grows as subsequent synthesis segments are sent. Keep
    its recording-time epoch and speaking flag, never consult future state or
    merge another reply into an old capture.
    """
    if (not isinstance(first, PlaybackSnapshot) or not isinstance(received, PlaybackSnapshot)
            or first.interruption_mode != 'asr' or not first.client_is_speaking
            or not first.sentence_id or first.sentence_id != received.sentence_id
            or received.playback_echo_current_sentence != first.sentence_id):
        return first
    if (first.playback_echo_current_text == received.playback_echo_current_text
            and first.playback_echo_history == received.playback_echo_history):
        return first
    return replace(first, playback_echo_current_sentence=received.playback_echo_current_sentence,
                   playback_echo_current_text=received.playback_echo_current_text,
                   playback_echo_history=received.playback_echo_history)


def stale_native_listening_fragment(conn, result, playback):
    """A short pre-play recording cannot cancel a later native English demo.

    Its frozen listening provenance stays unchanged. Explicit commands,
    questions, negations, first-person speech and longer turns keep their
    existing routes; this does not turn old audio into new playback speech.
    """
    sentence = getattr(conn, 'sentence_id', None)
    word = getattr(conn, 'education_playback_word', '')
    if (not isinstance(playback, PlaybackSnapshot) or playback.client_is_speaking
            or getattr(conn, 'interruption_mode', '') != 'asr'
            or not getattr(conn, 'client_is_speaking', False) or not sentence
            or playback.sentence_id == sentence
            or getattr(conn, 'education_playback_sentence', None) != sentence
            or getattr(conn, 'education_playback_kind', '') not in {'word', 'spell', 'phonics'}
            or not re.fullmatch(r'[a-zA-Z]{1,32}', word)
            or playback.dictionary_query != word):
        return False
    text = result.get('content', '') if isinstance(result, dict) else str(result or '')
    if re.search(r'[?？]', text):
        return False
    english = re.fullmatch(r'[A-Za-z]{1,16}(?:[ \t]+[A-Za-z]{1,16}){1,2}[.!。！]*', text.strip())
    if english:
        # A short noun phrase from the previous listening turn must not
        # interrupt a new demonstration. Preserve new commands, questions,
        # personal speech and independently verified dictionary words.
        if getattr(conn, 'education_mode', {}).get('kind') != 'dictionary':
            return False
        words = re.findall(r'[A-Za-z]+', text.casefold())
        protected = {'i','my','me','we','our','us','you','your','he','she','they','it',
                     'no','not','never','stop','pause','cancel','listen','read','spell','play',
                     'show','look','lookup','open','close','what','why','how','where','when',
                     'who','which','can','could','would','please','help','want','need'}
        return (sum(map(len, words)) <= 24 and not protected.intersection(words)
                and not (isinstance(result, dict) and result.get('englishCandidate')))
    value = re.sub(r'[\s，,。.!！?？、]+', '', text)
    if (not re.fullmatch(r'[\u3400-\u9fff]{2,4}', value)
            or re.search(r'[不没无未别勿莫非]|取消|停止|暂停|谁|哪|怎|什么|为何|吗', value)
            or re.match(r'^(?:我|你|他|她|它)', value)
            or value in {'同意', '愿意', '可以', '是的', '明白', '知道了'}):
        return False
    from core.utils.learning_intents import learning_candidate, reading_intent
    from core.utils.english_lookup import english_audio_kind
    from core.utils.device_control_context import setting_candidate
    lesson_control = re.fullmatch(r'下一题|下一步|上一题|上一步|继续上课|下一课|重新回答|提示|提示一下', value)
    return not (learning_candidate(value) or reading_intent(value) or english_audio_kind(value)
                or lesson_control or setting_candidate(value)
                or pause_command(value) or standby_command(value))


def remember_playback(conn, text, at=None):
    at = time.monotonic() if at is None else at
    history = getattr(conn, "playback_echo_history", [])
    conn.playback_echo_history = [(stamp, value) for stamp, value in history if at - stamp < 20][-7:] + [(at, text[:600])]
    sentence = getattr(conn, "sentence_id", None)
    if sentence:
        previous = (getattr(conn, "playback_echo_current_text", "")
                    if getattr(conn, "playback_echo_current_sentence", None) == sentence else "")
        conn.playback_echo_current_sentence = sentence
        # A complete currently-playing story can exceed the short tail window.
        # Retain only text whose sentence_start was actually sent, bounded per connection.
        conn.playback_echo_current_text = (previous + text[:600])[-4096:]


def playback_echo(conn, result, at=None):
    """Suppress only text matching this connection's currently audible reply.

    This is a fallback for asynchronous software references, not speaker
    identification. New commands pass; ambiguous verbatim repeats during
    playback are ignored, including confirmations spoken in the notice itself.
    """
    if getattr(conn, "interruption_mode", "vad") != "asr":
        return False
    tail = getattr(conn, 'preroll_playback_reference', None)
    if (not getattr(conn, 'client_is_speaking', False)
            and getattr(tail, 'english_demo_word', '') and isinstance(result, dict)
            and result.get('englishUncertain') is True
            and re.fullmatch(r'[A-Za-z]{1,3}[\s。.!！?？]*', str(result.get('content', '')))):
        # An unverified final letter can reach VAD after native playback ends.
        # Its actual PCM is still in onset history. A verified follow-reading
        # word/letter remains eligible after the listening acknowledgement.
        return True
    at = _recording_time(conn, at)
    if not getattr(conn, "client_is_speaking", False) and at - getattr(conn, "playback_stopped_at", -100) > .7:
        return False
    text = result.get("content", "") if isinstance(result, dict) else str(result)
    clean = echo_text
    recognized = clean(text)
    if (recognized and recognized==getattr(conn,'pinyin_demo_character','')
            and not getattr(conn,'listen_acknowledged',False)
            and not pause_command(text) and not standby_command(text)):
        return True
    # Only an actual device listening acknowledgement can release a reply
    # identical to our just-spoken numeric value. Freeze this at capture time.
    if (not getattr(conn, 'client_is_speaking', False) and getattr(conn, 'listen_acknowledged', False)
            and getattr(conn, 'setting_value_requested', False) and numeric_reply(text) is not None):
        return False
    # A genuine follow-up recorded AFTER the device acknowledged listening is
    # different from its own demonstration captured during playback. Keep the
    # recording-time boundary immutable, including if ASR completes much later.
    if (not getattr(conn, 'client_is_speaking', False)
            and recognized == getattr(conn, 'learning_repeat_word', '') and recognized):
        return False
    if (getattr(conn, 'client_is_speaking', False) and getattr(conn, 'english_demo_word', '')
            and isinstance(result, dict)):
        candidate = result.get('englishCandidate')
        # A noisy transcription of our English clip must not start another
        # lookup/confirmation loop. Exact Chinese hardware controls keep their
        # separate acoustic path; genuine follow-reading starts after listening.
        if result.get('englishUncertain') is True:
            return True
        if isinstance(candidate, dict) and (candidate.get('word') == conn.english_demo_word
                or not isinstance(candidate.get('verification'), dict)):
            return True
    if len(recognized) < 2:
        return False
    recent = [value for stamp, value in getattr(conn, "playback_echo_history", []) if 0 <= at - stamp < 20]
    current = getattr(conn, "playback_echo_current_sentence", None)
    if current and current == getattr(conn, "sentence_id", None):
        recent.append(getattr(conn, "playback_echo_current_text", ""))
    for value in recent + ["".join(recent)[-2000:]]:
        spoken = clean(value)
        if recognized in spoken:
            return True
        if len(recognized) >= 8 and spoken and not meaningful_difference(text, value):
            matches = SequenceMatcher(None, recognized, spoken, autojunk=False).get_matching_blocks()
            longest = max((block.size for block in matches), default=0)
            coverage = sum(block.size for block in matches if block.size >= 3)
            if longest / len(recognized) >= .92 or (longest >= 6 and coverage / len(recognized) >= .8):
                return True
    return False


def playback_backchannel(conn, result, at=None):
    """A hesitation or explicit keep-playing request must not cancel playback.

    Keep actual one-word answers and every command. Use the capture snapshot,
    so an old quiet acknowledgement cannot be swallowed by newer playback.
    """
    if getattr(conn, 'interruption_mode', None) != 'asr':
        return False
    at = _recording_time(conn, at)
    if (not getattr(conn, 'client_is_speaking', False)
            and at - getattr(conn, 'playback_stopped_at', -100) > .7):
        return False
    text = result.get('content', '') if isinstance(result, dict) else str(result or '')
    value = re.sub(r'[\W_]+', '', text)
    keep_playing = bool(getattr(conn, 'client_is_speaking', False) and re.fullmatch(
        r'(?:请|你|请你)?(?:不要(?:停止|暂停)(?:播放|播报|讲故事)|不要停(?:下|下来)?|别停(?:下|下来)?|继续(?:讲|说|播放|播报|讲故事))(?:吧|啊)?', pause_comparison(text)))
    greeting_ack = (getattr(conn, 'wake_greeting', False)
                    and value in {'在吗', '你在吗', '还在吗', '你还在吗', '在呢', '我在', '你好', '嗨'})
    native_greeting = (getattr(conn, 'client_is_speaking', False)
                       and getattr(conn, 'english_demo_word', '')
                       and value.casefold() in {'hi', 'hey', 'hello', 'ok', 'okay'})
    # A hesitation can be decoded as a lone English function word before the
    # remainder of a Chinese keep-playing sentence arrives. Wait for that
    # remainder instead of cancelling a dictionary clip for an incomplete
    # utterance. Verified word lookups, questions and lesson answers remain.
    native_fragment = (getattr(conn, 'client_is_speaking', False)
                       and getattr(conn, 'english_demo_word', '')
                       and getattr(conn, 'learning_kind', '') == 'dictionary'
                       and not re.search(r'[?？]', text)
                       and value.casefold() in {'i','he','she','it','we','they','you','a','an','the','and','but','so'}
                       and not (isinstance(result, dict) and result.get('englishCandidate')))
    if not greeting_ack and not native_greeting and not native_fragment and not keep_playing and not re.fullmatch(r'[嗯呃额唔哎诶欸]{1,3}', value):
        return False
    current = getattr(conn, 'playback_echo_current_sentence', None)
    if (current and current == getattr(conn, 'sentence_id', None)
            and getattr(conn, 'playback_echo_current_text', '')):
        return True
    return any(0 <= at - stamp < 20 and bool(spoken)
               for stamp, spoken in getattr(conn, 'playback_echo_history', ()))


def _recording_time(reference, at):
    # Frozen audio must have the same echo decision before and after inference.
    # Live callers can still supply a clock for deterministic probes/tests.
    if isinstance(reference, PlaybackSnapshot) and reference.captured_at is not None:
        return reference.captured_at
    return time.monotonic() if at is None else at


def playback_control_from_mixed_echo(conn, result):
    """Separate an exact stop/end command from the currently sent reply only.

    Do not repair guessed ASR words, stitch letters into a command, rewrite a
    personal narrative, or extract camera/volume actions from mixed speech.
    Ambiguity leaves the transcript untouched for the normal guarded path.
    """
    if (getattr(conn, "interruption_mode", None) != "asr"
            or not getattr(conn, "client_is_speaking", False)
            or getattr(conn, "playback_echo_current_sentence", None) != getattr(conn, "sentence_id", None)):
        return None
    clean = lambda value: re.sub(r"[\W_]+", "", value).casefold()
    text = result.get("content", "") if isinstance(result, dict) else str(result or "")
    recognized = clean(text)
    spoken = clean(getattr(conn, "playback_echo_current_text", ""))
    if not 8 <= len(recognized) <= 256 or not spoken or recognized in spoken:
        return None
    matches = SequenceMatcher(None, recognized, spoken, autojunk=False).get_matching_blocks()
    if max((block.size for block in matches), default=0) < 6:
        return None
    echo = set()
    for block in matches:
        if block.size >= 3:
            echo.update(range(block.a, block.a + block.size))
    remaining = [(i, ch) for i, ch in enumerate(recognized) if i not in echo]
    if not echo or not remaining or remaining[-1][0] - remaining[0][0] + 1 != len(remaining):
        return None
    command = "".join(ch for _, ch in remaining)
    # If the AI itself said this command, a text overlap cannot attribute it.
    if command in spoken:
        return None
    from core.utils.speech_intents import pause_command, standby_command
    if pause_command(command) or standby_command(command):
        return command
    return None


def playback_pause_candidate(conn, result):
    """A bounded, reversible pause only; never a rewritten child statement.

    Actual device trials repeatedly produced these isolated near-homophones
    for a spoken stop. During playback they can request a listening pause;
    they cannot select a tool, end consent, or become observation evidence.
    """
    if (getattr(conn, "interruption_mode", None) != "asr"
            or not getattr(conn, "client_is_speaking", False)
            or not getattr(conn, "sentence_id", None)
            or recognition_issue(result, "zh") or playback_echo(conn, result)):
        return False
    text = result.get("content", "") if isinstance(result, dict) else str(result or "")
    value = re.sub(r"[\s，,。.!！?？、]+", "", text)
    return bool(re.fullmatch(r"(?:请|你)?(?:先)?(?:顶一下|提一下|听一下|暂停|停止)(?:吧)?", value))


def recognition_issue(result, expected_language="auto"):
    if not isinstance(result, dict):
        return None
    event = str(result.get("event", ""))
    if event and event not in ("Speech", "Speech_Noise"):
        return "NON_SPEECH"
    text = str(result.get("content", ""))
    if expected_language in ("zh", "zh-cn", "zh_cn"):
        han = len(re.findall(r"[\u4e00-\u9fff]", text))
        foreign = len(re.findall(r"[\u3040-\u30ff\uac00-\ud7af]", text))
        if foreign and foreign >= han:
            return "LANGUAGE_MISMATCH"
    return None


def assistant_name(conn):
    name = getattr(conn, "monitor_assistant_name", None)
    if name and re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9]{1,12}", name):
        return name
    for word in conn.config.get("wakeup_words", []):
        match = re.fullmatch(r"([\u4e00-\u9fffA-Za-z0-9]{1,12})在吗[？?]?", word)
        if match:
            return match.group(1)
    return "小智"
