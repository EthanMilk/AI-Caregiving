"""Validate/cache the manager's English demos without changing the companion TTS."""
import base64
import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
import threading
import time
import wave
import json
from functools import lru_cache
from core.utils.education_words import valid_lookup_word, valid_word, audio_token

_cache_lock = threading.Lock()


@lru_cache(maxsize=1)
def _manifest(root):
    return json.loads((Path(root) / 'manifest.json').read_text(encoding='utf-8'))['files']


def local_cue(root, word, kind, path):
    try:
        manifest = _manifest(str(root))
        key = ('letter' if kind == 'word' and len(word) == 1 else kind) + '-' + word
        entry = manifest.get(key)
        with wave.open(str(path), 'rb') as sound:
            duration = round(sound.getnframes() * 1000 / sound.getframerate())
        steps = entry.get('steps') if isinstance(entry, dict) else None
        if steps is None and kind == 'spell':
            steps = [];position=0
            for index, letter in enumerate(word):
                with wave.open(str(Path(root) / ('letter-' + audio_token(letter) + '.wav')), 'rb') as sound:
                    rate = sound.getframerate()
                    end = position + (sound.getnframes() + int(rate * .08)) * 1000 / rate
                steps.append({'phase':'spell','index':index,'startMs':round(position),'endMs':round(end)})
                position = end
        elif steps is None:
            steps = [{'phase':'blend','index':0,'startMs':0,'endMs':duration}]
        return valid_cue({'word':word,'kind':kind,'durationMs':duration,'steps':steps})
    except (OSError, ValueError, TypeError, KeyError, wave.Error):
        return None


def valid_cue(value, word=None, kind=None):
    if not isinstance(value, dict):
        return None
    token, mode, duration = value.get('word'), value.get('kind'), value.get('durationMs')
    pinyin = mode == 'pinyin'
    locale = 'zh-CN' if pinyin else 'en-GB'
    if not isinstance(token, str) or value.get('locale', locale) != locale:
        return None
    if pinyin:
        valid_token = re.fullmatch(r'[a-zv]{1,12}[1-5]', token)
    else:
        valid_token = valid_word(token) or (
            mode == 'word' and value.get('locale') == 'en-GB' and valid_lookup_word(token)
        )
    if (not valid_token
            or mode not in {'word', 'spell', 'phonics', 'pinyin'} or (word is not None and token != word)
            or (kind is not None and kind != mode) or type(duration) is not int or not 1 <= duration <= 60000):
        return None
    source = value.get('steps')
    if not isinstance(source, list) or not 1 <= len(source) <= 96:
        return None
    steps = []
    previous = 0
    for step in source:
        if not isinstance(step, dict):
            return None
        phase, index, start, end = (step.get(key) for key in ('phase', 'index', 'startMs', 'endMs'))
        if (phase not in {'spell', 'phonics', 'blend'} or type(index) is not int or not 0 <= index < 64
                or type(start) is not int or type(end) is not int or not previous <= start < end <= duration
                or (phase == 'spell' and index >= len(token))):
            return None
        steps.append({'phase': phase, 'index': index, 'startMs': start, 'endMs': end})
        previous = end
    return {'word': token, 'kind': mode, 'durationMs': duration, 'steps': steps,
            'language': 'zh' if pinyin else 'en', 'locale': locale}


def cache_demo(value, word, kind):
    with _cache_lock:
        return _cache_demo(value, word, kind)


def resume_demo(path, cue, position_ms):
    """Resume at the last audible letter/group boundary, never midway through a phoneme."""
    cue = valid_cue(cue)
    if cue is None or type(position_ms) is not int or not 0 < position_ms < cue['durationMs']:
        return None, None
    step = next((item for item in cue['steps'] if item['startMs'] <= position_ms < item['endMs']), None)
    if step is None:
        return None, None
    offset = step['startMs']
    try:
        with wave.open(str(path), 'rb') as sound:
            params = sound.getparams()
            sound.setpos(round(offset*params.framerate/1000))
            frames = sound.readframes(sound.getnframes()-sound.tell())
        target=io.BytesIO()
        with wave.open(target,'wb') as output:
            output.setparams(params)
            output.writeframes(frames)
        duration=round(len(frames)*1000/(params.sampwidth*params.nchannels*params.framerate))
        steps=[{**item,'startMs':max(0,item['startMs']-offset),
                'endMs':min(duration,item['endMs']-offset)} for item in cue['steps'] if item['startMs']>=offset]
        new_cue={**cue,'durationMs':duration,'steps':steps}
        return cache_demo({'mime':'audio/wav','data':base64.b64encode(target.getvalue()).decode('ascii'),'cue':new_cue},cue['word'],cue['kind'])
    except (OSError,ValueError,wave.Error):
        return None,None


def _cache_demo(value, word, kind):
    """A single immutable, bounded WAV; payload and timeline must describe the same clip."""
    if not isinstance(value, dict) or value.get('mime') != 'audio/wav':
        return None, None
    cue = valid_cue(value.get('cue'), word, kind)
    encoded = value.get('data')
    if cue is None or not isinstance(encoded, str) or len(encoded) > 2796204:
        return None, None
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not 44 < len(raw) <= 2097152:
            return None, None
        with wave.open(io.BytesIO(raw), 'rb') as sound:
            if (sound.getnchannels() != 1 or sound.getsampwidth() != 2 or not 16000 <= sound.getframerate() <= 48000
                    or abs(round(sound.getnframes() * 1000 / sound.getframerate()) - cue['durationMs']) > 2
                    or len(sound.readframes(sound.getnframes())) != sound.getnframes() * 2):
                return None, None
        cache = Path(tempfile.gettempdir()) / 'xiaozhi-english-shared'
        if cache.is_symlink():
            return None, None
        cache.mkdir(mode=0o700, exist_ok=True)
        target = cache / (hashlib.sha256(raw).hexdigest() + '.wav')
        if target.is_symlink():
            return None, None
        entries = sorted((path for path in cache.glob('*.wav') if not path.is_symlink()
                          and re.fullmatch('[a-f0-9]{64}[.]wav', path.name)), key=lambda path: path.stat().st_mtime)
        if not target.exists() and len(entries) >= 64:
            # A file queued behind the Chinese introduction must remain alive.
            # Reject excess fresh clips instead of deleting audio still in use.
            stale = [path for path in entries if time.time() - path.stat().st_mtime > 90]
            if len(stale) < len(entries) - 63:
                return None, None
            for old in stale[:len(entries) - 63]:
                old.unlink(missing_ok=True)
        if not target.is_file():
            temporary = None
            try:
                with tempfile.NamedTemporaryFile(dir=cache, prefix='building-', suffix='.wav', delete=False) as output:
                    temporary = Path(output.name)
                    output.write(raw)
                os.replace(temporary, target)
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
        os.utime(target, None)
        return str(target), cue
    except (ValueError, OSError, wave.Error):
        return None, None


class EnglishAudioText(str):
    """String-compatible TTS segment metadata, retained through the existing epoch queue."""
    def __new__(cls, text, cue=None):
        value = super().__new__(cls, text)
        value.cue = cue
        return value


class ReadingPageText(str):
    def __new__(cls, text, card_id, page):
        value = super().__new__(cls, text)
        value.reading_page = {'cardId': card_id, 'page': page}
        return value

