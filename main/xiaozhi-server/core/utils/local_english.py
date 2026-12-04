"""Small optional Windows English word clips; the companion's TTS voice is unchanged."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import threading
import wave

_WINDOWS = os.name == 'nt'
_slot = threading.Lock()
_script = Path(__file__).resolve().parents[2] / 'config/assets/education/synthesize-english-word.ps1'


def _valid_wave(path):
    if path.is_symlink() or not path.is_file() or not 44 < path.stat().st_size <= 524288:
        return False
    try:
        with wave.open(str(path), 'rb') as clip:
            return (clip.getnchannels() == 1 and clip.getsampwidth() == 2
                    and clip.getframerate() == 16000 and .1 <= clip.getnframes() / 16000 <= 10)
    except (OSError, wave.Error):
        return False


def _render(word, target):
    executable = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32/WindowsPowerShell/v1.0/powershell.exe'
    result = subprocess.run([str(executable), '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden',
                             '-STA', '-ExecutionPolicy', 'Bypass', '-File', str(_script),
                             '-Word', word, '-OutputPath', str(target)],
                            capture_output=True, text=True, encoding='utf-8', check=True,
                            timeout=5, creationflags=subprocess.CREATE_NO_WINDOW)
    value = json.loads(result.stdout.lstrip('\ufeff'))
    return value.get('locale', '') if isinstance(value, dict) else ''


def _word_audio(word):
    if not _WINDOWS or not isinstance(word, str) or not re.fullmatch('[a-z]{1,16}', word):
        return None, ''
    temporary = None
    if not _slot.acquire(blocking=False):
        return None, ''
    try:
        parent = Path(tempfile.gettempdir()) / 'xiaozhi-education-pronunciation'
        if parent.is_symlink():
            return None, ''
        parent.mkdir(mode=0o700, exist_ok=True)
        cache = parent / 'local-english'
        if cache.is_symlink():
            return None, ''
        cache.mkdir(mode=0o700, exist_ok=True)
        target = cache / ('word-' + hashlib.sha256(word.encode('ascii')).hexdigest() + '.wav')
        metadata = target.with_suffix('.json')
        if _valid_wave(target):
            locale = ''
            if metadata.is_file() and not metadata.is_symlink() and metadata.stat().st_size <= 128:
                try:
                    value = json.loads(metadata.read_text(encoding='utf-8'))
                    locale = value.get('locale', '') if isinstance(value, dict) else ''
                except ValueError:
                    pass
            return str(target), locale if locale in {'en-US', 'en-GB'} else ''
        with tempfile.NamedTemporaryFile(dir=cache, prefix='building-', suffix='.wav', delete=False) as handle:
            temporary = Path(handle.name)
        locale = _render(word, temporary)
        if locale not in {'en-US', 'en-GB'} or not _valid_wave(temporary) or target.is_symlink() or metadata.is_symlink():
            return None, ''
        os.replace(temporary, target)
        metadata.write_text(json.dumps({'locale': locale}), encoding='utf-8')
        for old in sorted(cache.glob('word-*.wav'), key=lambda path: path.stat().st_mtime, reverse=True)[64:]:
            if old.parent == cache and not old.is_symlink() and re.fullmatch('word-[a-f0-9]{64}\\.wav', old.name):
                old.unlink(missing_ok=True)
                sidecar = old.with_suffix('.json')
                if not sidecar.is_symlink():
                    sidecar.unlink(missing_ok=True)
        return str(target), locale
    except (OSError, ValueError, wave.Error, subprocess.SubprocessError):
        return None, ''
    finally:
        try:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        except OSError:
            pass
        finally:
            _slot.release()


async def word_audio(word):
    # Starting .NET speech must never block the WebSocket/audio event loop.
    return await asyncio.to_thread(_word_audio, word)
