"""Optional unprompted whole-audio review of Chinese learning controls."""
from functools import lru_cache
from pathlib import Path
import re
import threading

from core.utils.recognition_budget import native_work_allowed

MAX_PCM_BYTES = 480000
_load_lock = threading.Lock()
MEANING_BOUNDARY = re.compile(r'不|没|无|未|非|别|莫|勿|取消|停止|暂停|[“”‘’「」『』\"]|什么|为何|为什么|怎么|吗')
OTHER_AUDIO = re.compile(r'(?:请|请你|帮我|我想){0,3}听(?:录音|声音|回音|音乐)(?:吧)?')
PET_FOODS = ('苹果','草莓','香蕉','西瓜','葡萄','梨','面包','饼干','布丁','蛋糕')
_FEED_BOUNDARY = re.compile(r'不|没|无|未|别|勿|莫|非|取消|停止|暂停|[“”‘’「」『』\"\x27]|什么|怎么|如何|为何|吗')
_OTHER_FOOD_REQUEST = re.compile(r'^(?:我|你|他|她|它|谁|想|要|给|看|拿|买|卖|吃|切|洗|削|查|学|讲|说|听|这|那|有|喜欢|需要)')


def pet_feed_food(text):
    from core.utils.learning_command_review import compact
    value=compact(text)
    return next((food for food in PET_FOODS if value=='投喂'+food),None)


def pet_feed_candidate(text):
    """A bounded food-shaped utterance may be reviewed, never text-corrected."""
    from core.utils.learning_command_review import compact
    value=compact(text)
    if pet_feed_food(value) or _FEED_BOUNDARY.search(value) or _OTHER_FOOD_REQUEST.search(value):
        return False
    return any(value.endswith(food) and len(value)==len(food)+2
               and re.fullmatch(r'[\u3400-\u9fff]{2}',value[:-len(food)]) for food in PET_FOODS)


def chinese_learning_context(playback, *, during_playback=False):
    if playback is None or (not during_playback and getattr(playback, 'client_is_speaking', True)):
        return False
    return bool(re.fullmatch(r'[\u3400-\u9fff]{1,16}', getattr(playback, 'dictionary_query', ''))
                or getattr(playback, 'lesson_language', '') == 'zh')


def learning_control_action(text):
    from core.utils.learning_command_review import compact, control_kind
    from core.utils.learning_intents import learning_action
    value = compact(text)
    food=pet_feed_food(value)
    if food:
        return 'petFeed:'+food
    kind = control_kind(value, 'chinese')
    if kind:
        return kind
    for name in ('nextCharacter', 'previousCharacter', 'characterNumber', 'readingNumber', 'pinyinDiagram'):
        if learning_action(name, value):
            return name
    return None


def unclear_control_boundary(primary, secondary):
    """An unexplained prefix/suffix cannot disappear into a shorter command."""
    from core.utils.learning_command_review import compact
    first, second = compact(primary), compact(secondary)
    action=learning_control_action(second)
    if action and action.startswith('petFeed:'):
        return False  # Food reviews never shorten or block the original request.
    return bool(learning_control_action(second) and not learning_control_action(first)
                and len(first) > len(second)
                and (first.startswith(second) or first.endswith(second))
                and not MEANING_BOUNDARY.search(first) and not OTHER_AUDIO.fullmatch(first))


def learning_control_conflict(primary, secondary):
    """An explicit contrary whole read must veto an apparent primary control.

    Unknown near-phonetic words do not replace a valid primary. Nor can a
    recognized negation, question or competing action be silently ignored.
    """
    from core.utils.english_lookup import english_audio_kind
    from core.utils.learning_command_review import compact
    first, second = compact(primary), compact(secondary)
    original = learning_control_action(first)
    other = learning_control_action(second)
    if (not original or original.startswith('petFeed:') or not second or original == other):
        return False
    return bool(other or MEANING_BOUNDARY.search(second) or OTHER_AUDIO.fullmatch(second)
                or english_audio_kind(second)
                or re.fullmatch(r'(?:请|帮我){0,2}听(?:听)?写(?:吧)?', second))


def confirmed_learning_control(primary, secondary):
    """Use a complete decoded control, preserving explicit semantic boundaries.

    Unsupported secondary text never becomes a child's new statement. This
    guard supplies no recognition prompts, phonetic aliases or expected words.
    """
    from core.utils.learning_command_review import compact
    first, second = compact(primary), compact(secondary)
    new_action = learning_control_action(second)
    if new_action is None:
        return False
    if first == second:
        return True
    if new_action.startswith('petFeed:'):
        food=pet_feed_food(second)
        return bool(pet_feed_candidate(first) and len(first)==len(second) and first.endswith(food))
    if MEANING_BOUNDARY.search(first) or OTHER_AUDIO.fullmatch(first):
        return False
    old_action = learning_control_action(first)
    # An independent read cannot delete an unclear leading/trailing phrase.
    # A real negation was heard as “只有听拼音”; accepting a shorter “听拼音”
    # discarded that boundary. Keep every already valid primary request too.
    return old_action is None and len(first) == len(second)


def pinyin_fallback_candidate(primary, secondary, playback):
    """An unclear whole auxiliary read must still contain the pinyin word.

    No leading words are removed. A separate unprompted complete read must
    subsequently produce the supported control; this function never acts.
    """
    from core.utils.learning_command_review import compact
    if (playback is None or getattr(playback, 'client_is_speaking', True)
            or not re.fullmatch(r'[\u3400-\u9fff]{1,16}', getattr(playback, 'dictionary_query', ''))):
        return False
    first, second = compact(primary), compact(secondary)
    boundary = r'不|没|无|未|别|勿|莫|非|取消|停止|暂停|[“”‘’「」『』\"\x27]|什么|为何|怎么|如何|吗|我|你|他|她|想|要|听写|天天|今天'
    return bool(re.fullmatch(r'[\u3400-\u9fff]{3}', first)
                and re.fullmatch(r'[\u3400-\u9fff]{3}', second)
                and second.endswith('拼音') and not learning_control_action(first)
                and not learning_control_action(second)
                and not re.search(boundary, first + second)
                and not OTHER_AUDIO.fullmatch(first) and not OTHER_AUDIO.fullmatch(second))


@lru_cache(maxsize=1)
def _load(directory):
    import sherpa_onnx
    root = Path(directory)
    model = sherpa_onnx.OfflineRecognizer.from_paraformer(
        paraformer=str(root / 'model.int8.onnx'), tokens=str(root / 'tokens.txt'),
        num_threads=2, provider='cpu')
    return model, threading.Lock()


class ChineseLearningRecognizer:
    def __init__(self, directory):
        root = Path(directory).resolve()
        if not all((root / name).is_file() for name in ('model.int8.onnx', 'tokens.txt')):
            raise ValueError('CHINESE_LEARNING_MODEL_UNAVAILABLE')
        with _load_lock:
            self.model, self.lock = _load(str(root))

    def read_speech(self, pcm):
        if not isinstance(pcm, bytes) or len(pcm) % 2 or not 5760 <= len(pcm) <= MAX_PCM_BYTES:
            return {'status': 'INVALID_AUDIO'}
        if not native_work_allowed() or not self.lock.acquire(blocking=False):
            return {'status': 'BUSY'}
        try:
            import numpy as np
            samples = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768
            # Fixed silent context protects short utterances at feature/model
            # boundaries. Preserve every microphone sample in its original
            # order; no target-dependent cuts, resampling or gain changes.
            samples = np.pad(samples, (4800, 4800))
            stream = self.model.create_stream()
            stream.accept_waveform(16000, samples)
            if not native_work_allowed():
                return {'status': 'BUSY'}
            self.model.decode_stream(stream)
            text = str(stream.result.text).strip()
            if not text or len(text) > 1000:
                return {'status': 'NO_TRANSCRIPT'}
            return {'status': 'SPEECH', 'text': text}
        except Exception:
            return {'status': 'UNAVAILABLE'}
        finally:
            self.lock.release()
