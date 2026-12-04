"""Only complete, independently reviewable units may leave a child reply buffer."""
import re
from difflib import SequenceMatcher

_FILLER = re.compile(r'^(?:好[的呀啊嘞]?|嗯[嗯]?|我在|我在听|收到|明白[了]?|没问题|当然可以|让我想想|请稍等)[，,。！!\s]*$')
_PAIRS = [('“', '”'), ('‘', '’'), ('（', '）'), ('(', ')'), ('「', '」'), ('【', '】')]

_QUESTION_TYPES = (r'为什么|为何|怎么回事|什么原因', r'怎样|怎么|如何', r'有多少|多少|几',
                   r'哪里|哪儿|什么地方', r'是谁|谁', r'是什么|什么是', r'什么时候|何时')
_QUESTION_ONLY = re.compile(r'^(?:这是(?:一)?个(?:很|非常)?(?:好|有趣的?|值得思考的?)问题|'
                            r'我们(?:一起)?来(?:看看|了解一下)|这个问题(?:很|非常)有意思)[。！!\s]*$')


def opening_repeats_question(unit, question):
    """Suppress a question restatement only on ordinary factual answers."""
    if re.search(r'问我|提问我|考考我|出(?:一|个|道).*题|猜谜|脑筋急转弯|反问|用问句|'
                 r'帮我(?:想|写|提).{0,5}(?:问题|问句)|翻译|复述|重复|扮演|讲故事', question):
        return False
    spoken = unit.strip()
    if _QUESTION_ONLY.fullmatch(spoken):
        return True
    if not re.search(r'[?？][”’"]?$|[呢吗][。！!]?$', spoken):
        return False
    if re.search(r'你(?:是指|指的是|想问|说的是|想了解|能否|能不能|可以告诉)|能具体|哪一种|哪一项', spoken):
        return False
    compact = lambda value: re.sub(r'[\W_]+', '', value).lower()
    asked, lead = compact(question), compact(spoken)
    if len(asked) < 3 or len(lead) < 3:
        return False
    if lead in asked or asked in lead:
        return True
    for kind in _QUESTION_TYPES:
        if re.search(kind, asked) and re.search(kind, lead):
            # Require shared subject words in addition to question form.
            words = lambda text: re.sub(r'请问|请告诉我|你知道|为什么|为何|什么|如何|怎么|多少|[的了在有是哪吗呢呀会我你]', '', text)
            left, right = words(asked), words(lead)
            return (len(set(left) & set(right)) >= 2
                    and SequenceMatcher(None, left, right, autojunk=False).find_longest_match().size >= 2)
    return False


def strip_opening_filler(text):
    return re.sub(r'^(?:(?:好的?|好呀|好啊|好嘞|嗯嗯?|我在听|我在|收到|明白了?|没问题|当然可以|让我想想|请稍等)[，,。！!\s]+)+', '', text)


def compact_knowledge_question(text):
    """Use the short context only for a fully specified new question."""
    from core.utils.s31_streaming_input import standalone_question
    words = text.strip().rstrip('。！？!?')
    if not 4 <= len(words) <= 54 or re.search(
        r'[我你他她它]|这个|那个|这些|那些|刚才|前面|上面|上一|下一|前者|后者|'
        r'原来|继续|接着|再说|对比|比较|举例|详细|分步骤|翻译|故事|讲讲|[。？！?!；;\n]', words
    ):
        return False
    return (standalone_question(words) or re.fullmatch(
        r'(?:请问)?(?:为什么|为何)[\u3400-\u9fff]{5,38}', words) is not None)


def separate_explanation(text, question):
    """Release an independent claim at a clear transition into its explanation."""
    marker = re.search(r'[，,](?=\s*(?:例如|比如|举个例子|换句话说|也就是说|具体来说|具体而言|举例来说|'
                       r'进一步说|从原理上说))', text)
    if marker:
        boundary = marker.start()
    else:
        marker = re.search(r'(?:形成|造成|引起|导致|产生|决定)的[，,]', text)
        if not marker:
            return text
        tail = text[marker.end():].lstrip()
        if len(tail) < 3 or re.match(r'^(?:但|而|不过|其实|只是|只有|如果|除非|不|还要|还需|也要|也需)', tail):
            return text
        boundary = marker.end() - 1
    claim = text[:boundary].strip()
    if (len(claim) < 6 or re.search(r'[。！？!?；;：:，,、\n"“”‘’「」【】（）()]', claim)
            or re.search(r'^(?:如果|假如|当|除非|只要|只有|无论|虽然|因为|比如|例如|所谓|为了)', claim)
            or re.search(r'(?:包括|例如|比如|可以|可能|需要|通过|取决于|分为|是|有|和|与|及|的原因)$', claim)
            or not re.search(r'是.{2,}|有.{2,}|会.{2,}|能.{2,}|形成|来自|造成|导致|产生|反射|等于', claim)):
        return text
    if (re.search(r'为什么|为何|什么原因', question)
            and not re.search(r'因为|由于|源于|导致|造成|引起|使得|形成|来自|分解|吸收|散射|折射|'
                              r'蒸发|凝结|释放', claim)):
        return text
    return text[:boundary] + '。' + text[boundary + 1:]


def reviewable_prefix(text, first=True, *, minimum_chars=None):
    """A comma, an unfinished quote, or a filler is not a formal first answer."""
    if not isinstance(text, str):
        return 0
    if minimum_chars is None:
        minimum_chars = 0 if first else 96
    # A semicolon or a model-authored line break may also close an independent
    # first statement. Preserve incomplete conditions, lists and quoted speech.
    pattern = r'[。！？!?；;\n]' if first else r'[。！？!?]'
    for match in re.finditer(pattern, text):
        if match[0] in '；;\n':
            clause = text[:match.start()].strip()
            if (len(clause) < 5 or not re.search(r'是|有|会|能|形成|来自|称为|等于', clause)
                    or re.search(r'^(?:如果|当|除非|假如|因为|虽然|只要|只有|无论|第一[、，,])', clause)
                    or re.search(r'[，、,：:]$|例如$|包括$|比如$|可能$|需要$', clause)):
                continue
        end = match.end()
        while end < len(text) and text[end] in '”’）」】\"':
            end += 1
        candidate = text[:end]
        if any(candidate.count(left) != candidate.count(right) for left, right in _PAIRS):
            continue
        if candidate.count('"') % 2:
            continue
        if _FILLER.fullmatch(candidate.strip()):
            continue
        if len(candidate.strip()) < minimum_chars:
            continue
        if not re.search(r'[\w\u4e00-\u9fff]', candidate):
            continue
        return end
    return 0

