"""Optional small CPU recognizer for complete stop requests, never device tools."""
import json
import hashlib
import threading
from pathlib import Path
from core.utils.speech_intents import pause_command, standby_command, definitions

# Normal capture retains up to two seconds before VAD onset. A spoken short
# stop therefore needs a bounded five-second WHOLE-input budget, not three.
# Never trim that prefix: it can contain a quiet negation or correction.
MAX_STOP_PCM_BYTES = 160000

# Separate from the stop grammar. Competing requests and whole negations are
# retained; the same vocabulary is used for every dictionary recording.
DICTIONARY_GRAMMAR = (
    '听 拼音', '听 拼写', '听 拼 读', '听 发音', '听 读音',
    '拼写', '拼 读', '发音', '听 听写', '听写', '天天 写', '今天 写',
    '填写', '听 音乐', '听 录音', '听 声音', '听 回音', '拼图',
    '不要 听 拼写', '别 听 拼写', '不要 听 拼 读', '不要 听写',
    '听 拼写 是 什么 意思', '我 今天 写 作业', '我 想 听写',
    '停止 播报', '不要 停止 播报', '打开 书架', '讲 故事', '[unk]')
DICTIONARY_GRAMMAR_SHA256 = hashlib.sha256(
    json.dumps(DICTIONARY_GRAMMAR, ensure_ascii=False).encode()).hexdigest()


_S31_ADDRESS_GRAMMAR = (
    "元 仔 在 吗", "有人 在 单 吗", "有 人 在 单 吗", "有人 在 吗", "有 人 在 吗",
    "有人 在 上班 吗", "有人 在 家 吗", "有人 在 单位 吗", "有人 在 单独 上课 吗",
    "有人 在 干 吗", "家里 有人 吗", "元 仔 家里 有人 吗",
    "元 带 在 吗", "人 在 在 吗", "人 仔 在 吗", "连 在 单 吗", "连载 在 吗", "[unk]",
)


def _complete_read(decoder, pcm):
    from core.utils.recognition_budget import native_work_allowed

    parts = []
    for offset in range(0, len(pcm), 4096):
        if not native_work_allowed():
            return "", []
        if decoder.AcceptWaveform(pcm[offset:offset + 4096]):
            parts.append(json.loads(decoder.Result()))
    parts.append(json.loads(decoder.FinalResult()))
    return ("".join(part.get("text", "").replace(" ", "") for part in parts),
            [word for part in parts for word in part.get("result", [])])


def _s31_open_address(text, words, name_second, rival):
    # The unrestricted read must still hear a short name-shaped question.
    # A competing "有人..." or a longer question vetoes the constrained result.
    if not text.endswith(("在吗", "在嘛", "再吗", "再嘛")):
        return False
    name_initial = text[0] in "元袁原圆园源员缘远愿"
    if len(text) == 4:
        if (text == rival and words and all(float(word.get("conf", 0)) >= .85 for word in words)):
            return False
        return name_initial or text[:2] in ("人仔", "人崽", "连载")
    if len(text) != 3 or not name_initial or len(words) != 3:
        return False
    # The open decoder can drop "仔". Require its unmatched interval to
    # contain the constrained syllable to within one 30 ms Vosk frame.
    left, right = float(words[0]["end"]), float(words[1]["start"])
    start, end = float(name_second["start"]), float(name_second["end"])
    return right - left >= .12 and end - start >= .09 and start >= left - .03 and end <= right + .03


def confident_dictionary_spelling(result):
    """Only a complete, high-confidence acoustic read; not a text alias."""
    text = str(result.get('text', '')).replace(' ', '')
    words = result.get('result', [])
    if (text != '听拼写' or not words
            or ''.join(str(word.get('word', '')) for word in words) != text
            or any(not .9 <= float(word.get('conf', 0)) <= 1 for word in words)):
        return None
    return text

# Confusable and negated phrases must compete with the stop vocabulary. A
# grammar containing stops only can report very high confidence for “听一下”.
STOP_GRAMMAR = [
    "停 一下", "先 停 一下", "请 停 一下", "请 先 停 一下", "你 先 停 一下",
    "暂停 播报", "停止 播报", "暂停", "停止", "别 说 了", "别 讲 了", "暂停 一下", "等等", "别 念 了", "等 一下",
    "不要 停止 播报", "别 停止 播报", "继续 播报", "停止 播报 是 什么 意思",
    "听 一下", "顶 一下", "提 一下", "挺 一下", "定 一下", "你 一下", "请问 一下", "想 一下",
    "不要 停 下来", "不要 关机", "现在 的 音量 是 多少", "讲 一个 温暖 的 小 故事", "[unk]",
    "待机", "待机 吧", "请 待机", "请 待机 吧", "进入 待机", "请 进入 待机", "先 待机 吧",
    "关机", "关机 吧", "请 关机", "请 关机 吧", "不要 待机", "别 待机",
    "待机 是 什么 意思", "我 不 想 待机", "手机", "快递", "耳机", "飞机", "白 鸡",
    "停止 播放", "暂停 播放", "不要 停止 播放", "停止 播放 是 什么 意思",
]
# Keep affirmative, negative and non-stop competitors together. These are
# fixed global grammar forms, never a requested transcript for one recording.
_BASE_GRAMMAR=tuple(STOP_GRAMMAR)
for _filler in definitions().get('pauseHesitations', ()):
    for _phrase in _BASE_GRAMMAR:
        if _phrase!='[unk]':
            STOP_GRAMMAR.extend((f'{_filler} {_phrase}',f'{_phrase} {_filler}',f'{_filler} {_phrase} {_filler}'))


def confirmed_stop(result):
    text = str(result.get("text", "")).replace(" ", "")
    words = result.get("result", [])
    if (not pause_command(text, early=True) or not words
            or "".join(str(w.get("word", "")) for w in words) != text
            or any(float(w.get("conf", 0)) < .8 for w in words)):
        return None
    return {"content": text, "event": "Speech", "language": "zh", "source": "LOCAL_STOP"}


def pause_candidate(result):
    text = str(result.get("text", "")).replace(" ", "")
    words = result.get("result", [])
    if (text not in ("顶一下", "提一下", "听一下") or not words
            or "".join(str(w.get("word", "")) for w in words) != text
            or any(float(w.get("conf", 0)) < .8 for w in words)):
        return None
    return {"content": text, "event": "Speech", "language": "zh", "source": "LOCAL_PAUSE_CANDIDATE"}


def confirmed_standby(result):
    """A whole independently decoded request, never a fuzzy text correction."""
    text = str(result.get("text", "")).replace(" ", "")
    words = result.get("result", [])
    if (not standby_command(text) or not words
            or "".join(str(w.get("word", "")) for w in words) != text
            or any(float(w.get("conf", 0)) < .9 for w in words)):
        return None
    return {"content": text, "event": "Speech", "language": "zh", "source": "LOCAL_STANDBY"}


class LocalStopRecognizer:
    def __init__(self, model_dir):
        from vosk import Model, KaldiRecognizer, SetLogLevel
        from config.logger import setup_logging
        self.logger = setup_logging().bind(tag=__name__)
        if not (Path(model_dir) / "am" / "final.mdl").is_file():
            raise ValueError("Short-stop model is not installed")
        # Vosk otherwise prints the entire control grammar synchronously
        # every time it builds a decoder. Keep native warnings and errors.
        SetLogLevel(-1)
        self.model = Model(str(model_dir))
        self.decoder_type = KaldiRecognizer
        self.lock = threading.Lock()
        self.grammar = json.dumps(STOP_GRAMMAR, ensure_ascii=False)
        # Build the first control grammar in the existing background model loader.
        # This decoder is empty and belongs exclusively to the first eligible clip.
        self._first_control_decoder = self.decoder_type(self.model, 16000, self.grammar)

    def recognize(self, pcm):
        return self._recognize(pcm, allow_standby=False)

    def recognize_control(self, pcm):
        # The caller still owns endpointing; this decoder never runs a tool.
        return self._recognize(pcm, allow_standby=True)

    def incremental_session(self):
        # The model is shared; every connection/capture owns a separate native
        # decoder. Construction and feeding run in bounded worker threads.
        return IncrementalStopSession(self.model, self.decoder_type, self.grammar)

    def confirm_s31_address(self, pcm, rival):
        """Compare a confused short question to a name and its ordinary competitors."""
        from core.utils.recognition_budget import native_work_allowed

        if (not isinstance(rival, str) or rival == "元仔在吗" or not 4 <= len(rival) <= 5
                or not all('\u3400' <= char <= '\u9fff' for char in rival)
                or not isinstance(pcm, bytes) or not 5760 <= len(pcm) <= MAX_STOP_PCM_BYTES
                or len(pcm) % 2 or not native_work_allowed() or not self.lock.acquire(blocking=False)):
            return False
        try:
            if any(self.model.vosk_model_find_word(char) < 0 for char in rival):
                return False
            grammar = tuple(dict.fromkeys((*_S31_ADDRESS_GRAMMAR, " ".join(rival))))
            decoder = self.decoder_type(self.model, 16000, json.dumps(grammar, ensure_ascii=False))
            decoder.SetWords(True)
            text, words = _complete_read(decoder, pcm)
            if (text != "元仔在吗" or [word.get("word") for word in words] != list(text)
                    or any(not .9 <= float(word.get("conf", 0)) <= 1 for word in words)
                    or not native_work_allowed()):
                return False
            open_decoder = self.decoder_type(self.model, 16000)
            open_decoder.SetWords(True)
            open_text, open_words = _complete_read(open_decoder, pcm)
            return _s31_open_address(open_text, open_words, words[1], rival)
        finally:
            self.lock.release()

    def read_dictionary_control(self, pcm):
        """Read the unchanged complete capture using the existing shared model."""
        from core.utils.recognition_budget import native_work_allowed
        if (not isinstance(pcm, bytes) or len(pcm) % 2
                or not 5760 <= len(pcm) <= MAX_STOP_PCM_BYTES):
            return {'status': 'INVALID'}
        if not native_work_allowed() or not self.lock.acquire(blocking=False):
            return {'status': 'BUSY'}
        try:
            decoder = self.decoder_type(self.model, 16000,
                json.dumps(DICTIONARY_GRAMMAR, ensure_ascii=False))
            decoder.SetWords(True)
            if not native_work_allowed():
                return {'status': 'BUSY'}
            decoder.AcceptWaveform(pcm)
            if not native_work_allowed():
                return {'status': 'BUSY'}
            decoded = json.loads(decoder.FinalResult())
            text = confident_dictionary_spelling(decoded)
            return {'status': 'SPEECH' if text else 'UNRESOLVED', 'text': text or '',
                    'fixedVocabularySha256': DICTIONARY_GRAMMAR_SHA256}
        finally:
            self.lock.release()

    def _recognize(self, pcm, allow_standby):
        from core.utils.recognition_budget import native_work_allowed
        if not native_work_allowed():
            return None
        if not 5760 <= len(pcm) <= MAX_STOP_PCM_BYTES or not self.lock.acquire(blocking=False):
            return None
        try:
            # Each probe owns its decoder. No audio, transcript or recognizer
            # state is shared across children, connections or capture epochs.
            decoder = getattr(self, '_first_control_decoder', None)
            if decoder is None:
                decoder = self.decoder_type(self.model, 16000, self.grammar)
            else:
                self._first_control_decoder = None
            decoder.SetWords(True)
            if not native_work_allowed():
                return None
            decoder.AcceptWaveform(pcm)
            if not native_work_allowed():
                return None
            decoded = json.loads(decoder.FinalResult())
            result = confirmed_stop(decoded)
            if result is None and allow_standby:
                result = confirmed_standby(decoded)
            candidate = pause_candidate(decoded) if result is None else None
            text = str(decoded.get('text', '')).replace(' ', '')
            # Diagnostic categories and confidence only; never log arbitrary
            # speech or retain PCM to debug the restricted short-stop path.
            category = 'CONFIRMED' if result else 'PAUSE_CANDIDATE' if candidate else 'LOW_CONFIDENCE' if pause_command(text, early=True) else 'OTHER_OR_UNKNOWN'
            confidence = min((float(w.get('conf', 0)) for w in decoded.get('result', [])), default=0)
            log = getattr(self, 'logger', None)
            if log is not None:
                log.info(f"短停止词声学结果: category={category}; minConfidence={confidence:.2f}; audioMs={len(pcm)//32}")
            return result or candidate
        finally:
            self.lock.release()


class IncrementalStopSession:
    """Feed each original PCM byte once; finalize only the whole received span.

    Vosk is genuinely incremental. Partial hypotheses never authorize a pause,
    standby or tool. Native endpoint segments are accumulated so an earlier
    negation/quoted prefix cannot disappear when Vosk starts a new segment.
    """
    def __init__(self, model, decoder_type, grammar):
        self.model, self.decoder_type, self.grammar = model, decoder_type, grammar
        self.decoder = None
        self.bytes_seen = 0
        self.parts = []
        self.closed = False
        self.lock = threading.Lock()

    def feed(self, pcm, final=False):
        from core.utils.recognition_budget import native_work_allowed
        with self.lock:
            if (self.closed or not isinstance(pcm, bytes) or len(pcm) % 2
                    or self.bytes_seen + len(pcm) > MAX_STOP_PCM_BYTES
                    or not native_work_allowed()):
                self.closed = True
                self.decoder = None
                return None
            if self.decoder is None:
                self.decoder = self.decoder_type(self.model, 16000, self.grammar)
                self.decoder.SetWords(True)
            self.bytes_seen += len(pcm)
            if pcm and self.decoder.AcceptWaveform(pcm):
                self.parts.append(json.loads(self.decoder.Result()))
            if not final:
                return None
            self.closed = True
            self.parts.append(json.loads(self.decoder.FinalResult()))
            self.decoder = None
            complete = {'text': ' '.join(str(p.get('text', '')) for p in self.parts),
                        'result': [w for p in self.parts for w in p.get('result', [])]}
            # Deliberately no fuzzy pause candidate and no standby here. Only
            # a high-confidence, whole-span explicit reversible pause is early.
            return confirmed_stop(complete) if native_work_allowed() else None

