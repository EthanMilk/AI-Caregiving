"""Review ordinary S31 Mandarin questions with a second local transcription."""
from contextlib import contextmanager
from contextvars import ContextVar
from math import isfinite, log
import re


_MANDARIN_ACOUSTICS = ContextVar("s31_mandarin_acoustics", default=None)
MIN_CTC_GAP = log(4)
_IGNORABLE = re.compile(r"[\s，、。！？,!?；;]")
_NEGATION = re.compile(r"[不没无未别勿莫非]|取消|停止|暂停")
_QUANTITY = re.compile(r"[0-9零〇一二两三四五六七八九十百千万亿半几]")
_TERM = re.compile(r"(?P<term>[\u3400-\u9fff]{1,8})(?:为什么|是什么|在哪里|是谁|有多少)")
_ASK = re.compile(r"(?:为什么|什么|怎么|如何|哪里|哪儿|谁|多少|几(?:个|只|种|次|天|岁|本)|吗|吗呢|呢)")


def compact(text):
    return _IGNORABLE.sub("", text).rstrip(".")


def ordinary_question(result, playback, language):
    from core.utils.speech_decision import decide_input
    from core.utils.speech_intents import absolute_setting, complete_arithmetic, pause_command, standby_command

    if (not isinstance(result, dict) or result.get("language") != "zh"
            or result.get("source") or any(key.startswith("_") for key in result)
            or result.get("englishCandidate") or result.get("englishUncertain")
            or decide_input(result, playback, language).action != "ACCEPT"):
        return False
    text = result.get("content", "").strip()
    return (len(re.findall(r"[\u3400-\u9fff]", text)) >= 4
            and re.search("[A-Za-z]", text) is None
            and (text.endswith(("？", "?")) or _ASK.search(text) is not None)
            and not (absolute_setting(text) or complete_arithmetic(text)
                     or pause_command(text) or standby_command(text)))


class MandarinAcoustics:
    def __init__(self):
        self.frames = None
        self.tokenizer = None
        self.blank = None
        self.captures = 0

    def _accept_frames(self, module, arguments, output):
        self.captures += 1
        if self.captures == 1 and output.ndim == 3 and output.shape[0] == 1 and output.shape[1] > 4:
            # The first four SenseVoice positions carry tags, not audio.
            self.frames = output[0, 4:].detach()
        else:
            self.frames = None

    def gap(self, primary, independent):
        """Compare two hypotheses against the already-decoded acoustic frames."""
        if self.frames is None or self.tokenizer is None:
            return None
        import torch
        from core.utils.dictionary_ctc_evidence import ctc_sequence_scores

        candidates = [self.tokenizer.encode(text) for text in (primary, independent)]
        if (not all(candidates) or any(len(ids) > 100 for ids in candidates)
                or any(not 0 <= i < self.frames.shape[-1] for ids in candidates for i in ids)):
            return None
        lp = torch.log_softmax(self.frames.float(), dim=-1).cpu().numpy()
        scores = ctc_sequence_scores(lp, candidates, self.blank)
        return float(scores[1] - scores[0]) if all(isfinite(value) for value in scores) else None


@contextmanager
def collect_acoustics(enabled):
    evidence = MandarinAcoustics() if enabled else None
    token = _MANDARIN_ACOUSTICS.set(evidence)
    try:
        yield evidence
    finally:
        _MANDARIN_ACOUSTICS.reset(token)


@contextmanager
def capture_primary_frames(auto_model):
    # The caller holds SenseVoice's inference lock until the hook is removed.
    evidence = _MANDARIN_ACOUSTICS.get()
    handle = None
    if evidence is not None:
        try:
            model = auto_model.model
            evidence.blank = model.blank_id
            evidence.tokenizer = auto_model.kwargs["tokenizer"]
            handle = model.ctc.ctc_lo.register_forward_hook(evidence._accept_frames)
        except (AttributeError, KeyError, TypeError):
            evidence.tokenizer = None
    try:
        yield
    finally:
        if handle is not None:
            handle.remove()


def changed_parts(primary, independent):
    """Locate the smallest changed span by excluding shared start and end."""
    start = 0
    for left, right in zip(primary, independent):
        if left != right:
            break
        start += 1
    end = 0
    for left, right in zip(reversed(primary[start:]), reversed(independent[start:])):
        if left != right:
            break
        end += 1
    return start, (primary[start:len(primary) - end], independent[start:len(independent) - end])


def conflict_details(primary, independent):
    start, (left, right) = changed_parts(primary, independent)
    if _NEGATION.search(left + right):
        return "NEGATION", start, left, right, ()
    if _QUANTITY.search(left + right):
        return "QUANTITY", start, left, right, ()
    terms = tuple(match.group("term") for text in (primary, independent)
                  if (match := _TERM.match(text)))
    return "TERM", start, left, right, terms if len(terms) == 2 and terms[0] != terms[1] else ()


def replace_term(text, start, left, right):
    """Keep the primary punctuation around an acoustically supported correction."""
    offset = 0
    first = None
    for index, char in enumerate(text):
        if _IGNORABLE.fullmatch(char):
            continue
        if offset == start:
            first = index
        if offset == start + len(left) - 1 and first is not None:
            # Leave uncertain internal punctuation to the display prompt.
            if text[first:index + 1] == left:
                return text[:first] + right + text[index + 1:]
            return None
        offset += 1
    return None


def clarification_notice(conn, dispute):
    kind, terms = dispute
    if kind == "QUANTITY":
        return "请再说一下问题里的数字或数量。"
    if kind == "NEGATION":
        return "请再说一下肯定或否定的部分。"
    if terms:
        from core.handle.petHandle import text_allowed
        notice = f"你问的是「{terms[0]}」还是「{terms[1]}」？"
        if text_allowed(conn, notice):
            return notice
    return "请再说一下问题里提到的人或事物。"
