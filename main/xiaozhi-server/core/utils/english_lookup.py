"""Bounded acoustic English candidates; the primary transcript is never rewritten."""
import json
import math
import re
import threading
from functools import lru_cache
from pathlib import Path
from core.utils.english_words import normalize_english_word, english_word_hint
from core.utils.recognition_budget import native_work_allowed
from core.utils.learning_intents import learning_action, reading_intent, rules

WORDS = frozenset('cat ship book fish dog sun moon pen red green tree map cake rain bird school apple water friend evidence family happy'.split())
LOOKUP = re.compile(r'^(?:请)?(?:帮我)?(?:查一下|查查|查询|查完|查一个|查个|查)(?:英文)?(?:单词|字母)[：:，, ]*(.{1,64}?)[。！？?!]?$')
SHORT_NON_LOOKUP = frozenset('好 好的 好吧 嗯 嗯嗯 哦 啊 是 是的 对 对的 不 别 不要 不是 不对 没错 谢谢 再见 你好 嗨 你是谁 我是谁 待机 待机吧 关机 关机吧 停 停下 停一下 暂停 继续 别说了 摄像头 音量 亮度'.split())
SHORT_ENGLISH_CHAT = frozenset('hi hey hello yes yep yeah no nope ok okay bye thanks'.split())
_load_lock = threading.Lock()


def validated_english_candidate(candidate, source):
    """Keep acoustic scores intact; a weak, independently matched word is confirmation-only."""
    if (source != 'AUDIO' or not isinstance(candidate, dict)
            or not isinstance(candidate.get('word'), str) or not candidate['word']
            or normalize_english_word(candidate['word']) != candidate['word']):
        return None
    proof = candidate.get('verification')
    matched = (isinstance(proof, dict) and proof.get('engine') == 'qwen3_asr'
               and proof.get('word') == candidate['word'])
    confirmation = candidate.get('requiresConfirmation') is True
    if candidate.get('provenance') == 'BILINGUAL_OPEN' and matched and confirmation and 'confidence' not in candidate:
        return {'word': candidate['word'], 'requiresConfirmation': True, 'provenance': 'BILINGUAL_OPEN',
                'verification': {'engine': 'qwen3_asr', 'word': candidate['word']}}
    score = candidate.get('confidence')
    if candidate['word'] not in WORDS or type(score) not in (int, float) or not 0 <= score <= 1:
        return None
    if score < .8 and not (matched and confirmation):
        return None
    value = {'word': candidate['word'], 'confidence': score}
    if matched:
        value['verification'] = {'engine': 'qwen3_asr', 'word': candidate['word']}
    if confirmation:
        value['requiresConfirmation'] = True
    return value


def english_audio_kind(text):
    """Exact learning controls are not ambiguous English acoustic input."""
    command = re.sub(r'[\s，,。.!！?？、]+', '', str(text))
    command = re.sub(r'^(?:请|帮我|再|先){0,2}', '', command)
    command = re.sub(r'(?:吧|好吗|可以吗)$', '', command)
    for kind, action in (('spell', '拼写'), ('phonics', '(?:拼读|听读)'), ('word', '(?:发音|读)')):
        if re.fullmatch(r'(?:这个单词|这个词|它)?的?(?:怎么|如何)' + action, command):
            return kind
    if re.fullmatch(r'(?:听(?:一下)?)?拼写(?:一下|一遍)?', command):
        return 'spell'
    if re.fullmatch(r'(?:听(?:一下)?)?(?:拼读|听读)(?:一下|一遍)?', command):
        return 'phonics'
    if re.fullmatch(r'(?:听(?:一下)?(?:单词)?发音|读(?:一下)?单词)(?:一下|一遍)?', command):
        return 'word'
    return None


def dictionary_diagram_kind(text):
    command = re.sub(r'[\s，,。.!！?？、]+', '', str(text))
    if not re.fullmatch(r'(?:请)?(?:给我)?(?:显示|展示|看看|看|有没有|有|能不能显示|可以显示)?(?:这个单词的|这个字的)?(?:图示卡片|图示|拼写图|拼读图|笔顺图|图)(?:吗|呢|吧)?', command):
        return None
    return ('spell' if '拼写图' in command else 'phonics' if '拼读图' in command
            else 'steps' if '笔顺图' in command else 'overview')


def short_ambiguous_word(text):
    word = re.sub(r'[\s。！？?!.,，]+$', '', str(text).strip())
    acknowledgement = re.sub(r'[\s，,。.!！?？、]+', '', word)
    # These are complete learning controls, even when only three characters.
    # Sending 听拼音 / 下一段 to the English word verifier wastes its budget
    # and can attach an unrelated English candidate to a correct transcript.
    if (any(learning_action(name, word) for name in rules()['actions'])
            or reading_intent(word) in {'next', 'previous', 'nextPage', 'previousPage',
                'nextScreen', 'previousScreen', 'resume', 'replay', 'shelf', 'finished'}
            or acknowledgement in {'下一题', '上一题'}):
        return False
    if english_audio_kind(word) or dictionary_diagram_kind(word) or re.fullmatch(r'(?:嗯|哦)?(?:是|是的|对|对的|没错|好的|嗯嗯|嗯|就是这个)(?:就是这个|就查这个|查这个|没错)?(?:呀|啊)?', acknowledgement):
        return False
    mixed = re.fullmatch(r'(.+?)([\u4e00-\u9fff]{1,2})', word)
    normalized = normalize_english_word(word)
    return bool((re.fullmatch(r'[\u4e00-\u9fff]{1,3}', word) and word not in SHORT_NON_LOOKUP)
        or (normalized and english_word_hint(word) and normalized not in WORDS | SHORT_ENGLISH_CHAT)
        or (mixed and english_word_hint(word) and mixed.group(1).lower() not in SHORT_ENGLISH_CHAT))


def english_lookup_scope(text):
    text = str(text).strip()
    match = LOOKUP.fullmatch(text)
    if match and not match.group(1).isascii():
        return 'explicit'
    # A standalone I/A can be a letter or a noise hallucination. It needs
    # independent audio evidence, just as other ambiguous short words do.
    return 'short' if (short_ambiguous_word(text)
        or re.fullmatch(r'[A-Za-z][\s。.!！?？]*', text)) else None


@lru_cache(maxsize=1)
def _load(path):
    import vosk
    return vosk.Model(path)


class EnglishLookupRecognizer:
    def __init__(self, path, verifier=None):
        from vosk import KaldiRecognizer
        directory = Path(path).resolve()
        if not (directory / 'am/final.mdl').is_file():
            raise ValueError('ENGLISH_LOOKUP_MODEL_UNAVAILABLE')
        with _load_lock:
            self.model = _load(str(directory))
        self.decoder = KaldiRecognizer
        self.verifier = verifier

    def candidate(self, pcm, primary):
        return self.analyze(pcm, primary)[0]

    def _read_word(self, pcm, primary):
        if not native_work_allowed():
            return {'status': 'BUSY'}
        read = getattr(getattr(self, 'verifier', None), 'read_word', None)
        if not callable(read):
            return None
        try:
            value = read(pcm, primary)
            return value if isinstance(value, dict) else None
        except Exception:
            return {'status': 'UNAVAILABLE'}

    def _open_candidate(self, readback, scope, diagnostic):
        word = readback.get('word') if isinstance(readback, dict) else None
        if (readback and readback.get('status') == 'WORD' and isinstance(word, str)
                and normalize_english_word(word) == word and word and word not in SHORT_ENGLISH_CHAT
                and (scope != 'short' or len(word) >= 2)):
            candidate = {'word': word, 'provenance': 'BILINGUAL_OPEN', 'requiresConfirmation': True,
                         'verification': {'engine': 'qwen3_asr', 'word': word}}
            if scope == 'short':
                candidate['scope'] = 'short'
            return candidate, {**diagnostic, 'status': 'OPEN_CANDIDATE', 'decoder': 'qwen3-asr-open', 'word': word, 'confidence': None,
                               'bilingualStatus': 'MATCH'}
        return None, {**diagnostic, **({'bilingualStatus': readback['status']} if readback and readback.get('status') != 'WORD' else {})}

    def analyze(self, pcm, primary):
        text = str(primary).strip()
        scope = english_lookup_scope(text)
        if scope is None:
            return None, None
        diagnostic = {'scope': scope, 'status': 'INVALID_AUDIO', 'decoder': 'vosk-vocabulary'}
        # Short words must not start a second decoder for a long Chinese utterance.
        # Capture contains up to 1.5s preroll and 1s endpoint silence. The
        # previous 3s limit rejected perfectly short words before decoding.
        maximum = 192000 if scope == 'short' else 480000
        if not isinstance(pcm, bytes) or not 5760 <= len(pcm) <= maximum or len(pcm) % 2:
            return None, diagnostic
        readback_checked, readback_value = False, None
        def bilingual():
            nonlocal readback_checked, readback_value
            if not readback_checked:
                readback_value = self._read_word(pcm, text)
                readback_checked = True
            return readback_value
        try:
            primary_word = re.sub(r'[\s。.!！?？]+$', '', text).lower()
            if scope == 'short' and re.fullmatch(r'[a-z]', primary_word):
                readback = bilingual()
                if (readback and readback.get('status') == 'WORD'
                        and readback.get('word') == primary_word):
                    return {'word': primary_word, 'provenance': 'BILINGUAL_OPEN',
                        'requiresConfirmation': True, 'scope': 'short',
                        'verification': {'engine': 'qwen3_asr', 'word': primary_word}}, {
                        **diagnostic, 'status': 'ISOLATED_LETTER_CONFIRMATION_REQUIRED',
                        'decoder': 'qwen3-asr-open', 'word': primary_word, 'bilingualStatus': 'MATCH'}
                return None, {**diagnostic, 'status': 'ISOLATED_LETTER_UNVERIFIED',
                    'bilingualStatus': readback.get('status', 'UNAVAILABLE') if readback else 'UNAVAILABLE'}
            if scope == 'short' and english_word_hint(primary_word):
                readback = bilingual()
                if readback and readback.get('status') == 'WORD':
                    if readback.get('word') == primary_word:
                        return None, {**diagnostic, 'status':'PRIMARY_BILINGUAL_AGREEMENT', 'word':primary_word,
                                      'decoder':'qwen3-asr-open', 'bilingualStatus':'MATCH'}
                    return self._open_candidate(readback, scope, diagnostic)
            # This is a confirmation candidate from the teaching vocabulary,
            # with an unknown token, rather than a global replacement of ASR.
            if not native_work_allowed():
                return None, {**diagnostic, 'status': 'BUSY'}
            decoder = self.decoder(self.model, 16000, json.dumps(sorted(WORDS) + ['[unk]']))
            decoder.SetWords(True)
            # Warm up the acoustic decoder and finalize short final consonants
            # without waiting for network audio or modifying the recording.
            if not native_work_allowed():
                return None, {**diagnostic, 'status': 'BUSY'}
            decoder.AcceptWaveform(b'\0' * 9600 + pcm + b'\0' * 9600)
            if not native_work_allowed():
                return None, {**diagnostic, 'status': 'BUSY'}
            words = json.loads(decoder.FinalResult()).get('result', [])
            if not isinstance(words, list) or not words or len(words) > 80:
                return self._open_candidate(bilingual(), scope, {**diagnostic, 'status': 'NO_WORDS'})
            last = words[-1]
            word, confidence = last.get('word'), last.get('conf', 0)
            start, end = last.get('start', 0), last.get('end', 0)
            if type(start) in (int, float) and type(end) in (int, float):
                start, end = start - .3, end - .3
            diagnostic = {'scope': scope, 'status': 'REJECTED', 'decoder': 'vosk-vocabulary',
                          'word': word if isinstance(word, str) and normalize_english_word(word) == word else '',
                          'confidence': round(confidence, 4) if type(confidence) in (int, float) and math.isfinite(confidence) and 0 <= confidence <= 1 else None}
            if scope == 'short' and len(words) != 1:
                return None, {**diagnostic, 'status': 'NOT_SINGLE_WORD'}
            duration = len(pcm) / 32000
            if word not in WORDS:
                return self._open_candidate(bilingual(), scope, diagnostic)
            if (type(confidence) not in (int, float) or not 0 <= confidence <= 1
                    or type(start) not in (int, float) or type(end) not in (int, float)
                    or not -.06 <= start < duration or not start < end <= duration + .06
                    or not .15 <= end - start <= 2 or not -.06 <= duration - end <= 1.2):
                return None, diagnostic
            candidate = {'word': word, 'confidence': confidence}
            if scope == 'short':
                candidate['scope'] = 'short'
            verifier = getattr(self, 'verifier', None)
            status = None
            readback = bilingual()
            if readback is not None:
                if readback.get('status') == 'WORD' and readback.get('word') != word:
                    return self._open_candidate(readback, scope, diagnostic)
                status = 'MATCH' if readback.get('status') == 'WORD' else readback.get('status')
            elif verifier is not None:
                try:
                    status = verifier.verify(pcm, text, word)
                except Exception:
                    status = 'UNAVAILABLE'
            if status is not None:
                diagnostic['bilingualStatus'] = status
                if scope == 'short' and status == 'PRIMARY_CHINESE':
                    return None, {**diagnostic, 'status': 'BILINGUAL_CHINESE_CONFIRMED'}
                if status == 'MATCH':
                    candidate['verification'] = {'engine': 'qwen3_asr', 'word': word}
            if confidence < .8:
                if status != 'MATCH':
                    return None, diagnostic
                # Do not discard a second model's exact recognition before
                # checking it, or inflate the vocabulary decoder's low score.
                candidate['requiresConfirmation'] = True
                return candidate, {**diagnostic, 'status': 'BILINGUAL_CONFIRMATION_REQUIRED'}
            return candidate, {**diagnostic, 'status': 'CANDIDATE'}
        except Exception:
            return None, {**diagnostic, 'status': 'DECODER_ERROR'}
