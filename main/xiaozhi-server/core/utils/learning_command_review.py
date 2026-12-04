"""Accept a narrow learning control only after an independent acoustic decode."""
import re
from core.utils.english_lookup import english_audio_kind
from core.utils.learning_intents import learning_action, learning_candidate, normalize_learning


LOOKUP_REQUEST = re.compile(r'(?:查询|查一下|查汉字|查字|查词)[\u3400-\u9fff]{1,16}')
LOOKUP_TARGET = re.compile(r'(?:查询|查一下|查汉字|查字|查词)([\u3400-\u9fff]{1,16})')
STROKE_STEPS = re.compile(r'(?:请)?(?:帮我)?(?:看|看看|看一下)(?:这个字的?)?笔顺(?:吧|过程图)?')
ENGLISH_DEMONSTRATION_REFERENCE = re.compile(
    r'(?:请)?(?:帮我)?(?:这个[\u3400-\u9fff]{1,3}|它)的?(?:怎么|如何)(?:拼读|拼写|发音|听读)')


def compact(text):
    return re.sub(r'[\s，,。.!！?？、]+', '', str(text))


def explicit_lookup_target(text):
    """Only complete Chinese lookup requests, without dropping negations.

    This identifies a target for comparing two acoustic reads, not for routing
    or correcting words. Even a valid dictionary entry can be misrecognized.
    """
    value = normalize_learning(compact(text))
    match = LOOKUP_TARGET.fullmatch(value)
    if match:
        return match.group(1)
    # Independent decoders can punctuate the dictionary object differently:
    # 查汉字今天的今 / 查汉字，今天的“今”. Only an explicit positive
    # lookup frame may contain one balanced quote pair around Chinese text.
    # Quoting a whole command, negations and mismatched quotes stay untouched.
    framed = re.fullmatch(r'(?:查询|查一下|查汉字|查字|查词)(.+)', value)
    if not framed:
        return None
    quoted = re.fullmatch(r'([\u3400-\u9fff]*)([“‘「『\"\x27])([\u3400-\u9fff]{1,16})([”’」』\"\x27])([\u3400-\u9fff]*)', framed[1])
    pairs = {'“':'”', '‘':'’', '「':'」', '『':'』', '"':'"', "'":"'"}
    if not quoted or pairs.get(quoted[2]) != quoted[4]:
        return None
    target = quoted[1] + quoted[3] + quoted[5]
    return target if len(target) <= 16 else None


def redundant_character_lookup(text):
    """A complete positive lookup repeats a character present in its clue.

    This is only an agreement check. It never resolves homophones, rewrites
    the transcript, or supplies a target to either acoustic decoder.
    """
    target = explicit_lookup_target(text)
    if target is None or re.search(r'[不没无未别勿莫非]|取消|停止|暂停', target):
        return False
    match = re.fullmatch(r'([\u3400-\u9fff]{2,6})的([\u3400-\u9fff])', target)
    return bool(match and match[2] in match[1])


def confirmed_lookup_consensus(primary, secondary, third):
    """Two independent whole reads agree, without deleting words or a clause."""
    original = explicit_lookup_target(primary)
    second = explicit_lookup_target(secondary)
    last = explicit_lookup_target(third)
    if (original is None or second is None or last != second or original == second
            or len(original) < 2 or len(original) != len(second)):
        return False
    first_text, second_text, third_text = map(compact, (primary, secondary, third))
    return bool(second_text == third_text and len(first_text) == len(second_text)
                and sum(a != b for a, b in zip(first_text, second_text)) == 1)


def bookshelf_review_candidate(text):
    """A complete open request one character away from the shelf command.

    This only requests an independent acoustic read. It cannot authorize or
    rewrite a command, including a request for another object such as a bag.
    """
    value=normalize_learning(compact(text))
    target='打开书架'
    return bool(not re.search(r'[不没无未别勿莫非]',value)
                and value.startswith('打开') and len(value)==len(target)
                and sum(a!=b for a,b in zip(value,target))==1)


def control_kind(text, scope):
    if scope == 'english':
        return english_audio_kind(text)
    if learning_action('pinyin', text):
        return 'pinyin'
    return 'strokes' if STROKE_STEPS.fullmatch(text) else None


def uncertain_pinyin_request(text, scope):
    """An unsupported pronunciation-shaped request asks again, never acts.

    Preserve the transcript and dictionary context even if both decoders
    produce the same unclear syllables. Distinct audio requests remain chat.
    """
    value = compact(text)
    match = re.fullmatch(r'(?:请)?(?:帮我)?(听.{1,2}音)', value)
    return bool(scope == 'chinese' and not control_kind(value, scope)
                and match and match[1] not in {'听录音', '听声音', '听回音'})


def uncertain_english_pronunciation(text, scope):
    """An unresolved short listen request must retain the current word.

    This only asks for clarification; it never guesses which pronunciation
    action was intended or changes the microphone transcript.
    """
    value = compact(text)
    return bool(scope == 'english' and not control_kind(value, scope)
                and (re.fullmatch(r'(?:请)?(?:帮我)?听.{0,2}[读写]', value)
                     or ENGLISH_DEMONSTRATION_REFERENCE.fullmatch(value)))


def retelling_prefix_review(primary, secondary):
    """Review only a discourse cue; preserve the child's original narrative.

    Whole decodes must align without dropping words. One different body glyph
    in a long narrative may confirm alignment, but is never copied over it.
    """
    first, second = compact(primary), compact(secondary)
    if (not re.fullmatch(r'我的[\u3400-\u9fff]{2}是.{4,300}', first)
            or not second.startswith('我的复述是')):
        return None
    # A colon immediately after the discourse cue is punctuation, not a word
    # added to the child's narrative. Colons inside the body remain compared.
    left, right = (re.sub(r'^[：:]', '', value[5:]) for value in (first, second))
    if len(left) != len(right):
        return None
    differences = sum(a != b for a, b in zip(left, right))
    if differences > 1 or (differences and len(left) < 12):
        return None
    if not re.match(r'^\s*我的[\u3400-\u9fff]{2}是', str(primary)):
        return None
    return re.sub(r'^(\s*)我的[\u3400-\u9fff]{2}是', r'\1我的复述是', str(primary), count=1)


def review_scope(text, playback):
    if getattr(playback, 'client_is_speaking', True):
        return None
    value = compact(text)
    if (getattr(playback, 'story_retelling', False)
            and re.fullmatch(r'我的[\u3400-\u9fff]{2}是.{4,300}', value)
            and not value.startswith('我的复述是')):
        return 'retell'
    if not 3 <= len(value) <= 18 or re.search(r'不要|不用|不是|别|不想|取消|停止', value):
        return None
    # A single spurious onset character can hide an otherwise explicit lookup.
    # The independent decoder must remove only that character, preserving every
    # query character. Never strip a negation or alter the object being looked up.
    if (not learning_candidate(value) and value[0] not in '不没无未别勿莫非'
            and LOOKUP_REQUEST.fullmatch(value[1:])):
        return 'lookup'
    # Keep an explicitly requested interactive story in its learning route.
    # A malformed classifier may be a sound-alike, but only a complete second
    # decode can establish the exact supported request.
    if (not re.search(r'[不没无未别勿莫非]',value) and not learning_action('storyStart',value)
            and re.fullmatch(r'(?:给我)?讲.{0,3}互动故事(?:吧|好吗|可以吗)?',value)):
        return 'story'
    query = getattr(playback, 'dictionary_query', '')
    if not query:
        return None
    if re.fullmatch(r'[a-zA-Z]{1,32}', query):
        scope = 'english'
    elif re.fullmatch(r'[\u3400-\u9fff]{1,16}', query):
        scope = 'chinese'
    else:
        return None
    if control_kind(value, scope):
        return None  # Never replace an already valid request with another action.
    if scope == 'english' and ENGLISH_DEMONSTRATION_REFERENCE.fullmatch(value):
        return scope
    if scope == 'chinese' and re.fullmatch(
            r'(?:请)?(?:帮我)?(?:看|看看|看一下)(?:这个字的?)?.{2}(?:吧|过程图)?', value):
        return scope
    cue = r'(?:请|帮我|再|先){0,2}(?:(?:这个单词|这个词|它)的?(?:怎么|如何).{1,3}|(?:听|重播|再听|拼).{1,8})'
    return scope if re.fullmatch(cue, value) else None


def confirmed_review(primary, secondary, scope):
    """One character disagreement, same request frame, exact supported action.

    The second text must come from unprompted speech recognition of the same
    complete PCM; this function never supplies decoder hotwords or invents text.
    """
    first, second = compact(primary), compact(secondary)
    if scope == 'retell':
        return retelling_prefix_review(primary, secondary) is not None
    if scope == 'lookup':
        return bool(first and LOOKUP_REQUEST.fullmatch(second) and first[1:] == second
                    and first[0] not in '不没无未别勿莫非')
    if scope == 'story':
        return bool(not re.search(r'[不没无未别勿莫非]',first)
                    and learning_action('storyStart',second) and len(first)==len(second)
                    and sum(a!=b for a,b in zip(first,second))==1)
    if not control_kind(second, scope) or len(first) != len(second):
        return False
    return sum(a != b for a, b in zip(first, second)) == 1
