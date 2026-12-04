"""Operator-armed, bounded local text diagnostics for an authenticated test device.

Disabled by default. No HTTP/tool can arm it, and it never writes audio or
credentials to general logs. A short-lived arm.json is required for every run.
"""
import asyncio
import json
import math
import os
from pathlib import Path
import re
import threading
import time


class LearningTrace:
    def __init__(self, directory=None, clock=time.time):
        self.directory = Path(directory).resolve() if directory else None
        self.clock = clock
        self._lock = threading.Lock()

    @staticmethod
    def _text(value, limit=500):
        value = str(value or '')[:limit]
        value = re.sub(r'(?i)Bearer\s+\S+|sk-[a-zA-Z0-9_-]{10,}|[0-9a-f]{32}\.[a-zA-Z0-9]{10,}', '[REDACTED]', value)
        return value

    async def record(self, conn, text, source, mode, route, result=None, displayed=False):
        if (self.directory is None or not getattr(conn, 'read_config_from_api', False)
                or getattr(conn, 'need_bind', True)):
            return
        result = result if isinstance(result, dict) else {}
        card = result.get('card') if isinstance(result.get('card'), dict) else {}
        after = result.get('mode') if isinstance(result.get('mode'), dict) else {}
        event = {'at': self.clock(), 'source': source, 'route': route,
                 'text': self._text(text),
                 'asrText': self._text(text) if source == 'AUDIO' else '',
                 'spokenText': self._text(text, 300) if source == 'TTS' else '',
                 'displayText': self._text(result.get('inputText', text)) if source != 'TTS' else '',
                 'capturedDuringPlayback': result.get('capturePlayback'),
                 'clientSpeaking': bool(getattr(conn, 'client_is_speaking', False)),
                 'sentenceId': self._text(getattr(conn, 'sentence_id', ''), 40),
                 'beforeKind': self._text(mode.get('kind'), 30),
                 'beforeQuery': self._text(mode.get('query'), 16),
                 'resolvedQuery': self._text(after.get('query'), 16),
                 'runId': self._text(after.get('runId'), 32), 'stepIndex': after.get('stepIndex'),
                 'cardTitle': self._text(card.get('title'), 80),
                 'cardId': self._text(card.get('id'), 64),
                 'cardWord': self._text(card.get('word'), 16),
                 'cardLanguage': self._text(card.get('language'), 8),
                 'cardMode': self._text(card.get('englishMode') or card.get('strokeView'), 16),
                 'strokes': len(card.get('medians', [])) if isinstance(card.get('medians'), list) else 0,
                 'displayed': bool(displayed),
                 'rpc': self._text(getattr(conn, 'education_rpc_status', ''), 30) if card.get('id') else '',
                 'reply': self._text(result.get('reply'), 300)}
        acoustic = result.get('englishAcoustic')
        if source == 'AUDIO' and 'captureSentenceId' in result:
            event['captureSentenceId'] = self._text(result.get('captureSentenceId'), 40)
        window = result.get('captureWindow')
        if isinstance(window, dict) and window.get('clock') == 'SERVER_RECEIVED_PCM_ENDPOINT':
            numbers = [window.get(key) for key in ('startedAt', 'endedAt', 'durationMs')]
            if (all(type(n) in (int, float) and math.isfinite(n) for n in numbers)
                    and numbers[0] <= numbers[1] and 0 < numbers[2] <= 30000):
                event['captureWindow'] = {key: window[key] for key in
                    ('startedAt', 'endedAt', 'durationMs', 'clock')}
        review = result.get('learningAcoustic')
        if route == 'PLAYBACK_ABORT_SENT':
            event['interruptedSentenceId'] = self._text(result.get('interruptedSentenceId'), 40)
        if isinstance(review, dict):
            event['learningAcoustic'] = {key: self._text(review.get(key), 80)
                for key in ('primary', 'secondary', 'third', 'scope', 'status')}
        if isinstance(acoustic, dict):
            event['englishAcoustic'] = {key: self._text(acoustic.get(key), 32) for key in ('scope', 'status', 'word')}
            if isinstance(acoustic.get('decoder'), str):
                event['englishAcoustic']['decoder'] = self._text(acoustic['decoder'], 32)
            if acoustic.get('bilingualStatus') in {'MATCH', 'PRIMARY_CHINESE', 'UNRESOLVED', 'BUSY', 'UNAVAILABLE', 'INVALID_AUDIO', 'NO_TRANSCRIPT'}:
                event['englishAcoustic']['bilingualStatus'] = acoustic['bilingualStatus']
            confidence = acoustic.get('confidence')
            if type(confidence) in (int, float) and math.isfinite(confidence) and 0 <= confidence <= 1:
                event['englishAcoustic']['confidence'] = confidence
        playback = result.get('playbackAcoustic')
        if isinstance(playback, dict):
            event['playbackAcoustic'] = {key: self._text(playback.get(key), 120)
                for key in ('status', 'primaryText', 'reviewText')}
        decision = result.get('asrDecision')
        if isinstance(decision, dict) and decision.get('action') in {'ACCEPT', 'IGNORE', 'REPEAT'}:
            event['asrDecision'] = {'action': decision['action'], 'reason': self._text(decision.get('reason'), 40)}
        try:
            await asyncio.to_thread(self._write, str(getattr(conn, 'device_id', '')).lower(), event)
        except Exception:
            # A diagnostic failure must never prevent recognition, playback or grading.
            return

    def _write(self, mac, event):
        with self._lock:
            self._write_locked(mac, event)

    def _write_locked(self, mac, event):
        control = self.directory / 'arm.json'
        if control.is_symlink() or control.stat().st_size > 2048:
            return
        arm = json.loads(control.read_text(encoding='utf-8'))
        now = self.clock()
        start, end = arm.get('armed_at'), arm.get('expires_at')
        capture = arm.get('capture_id')
        limit = arm.get('max_events', 48)
        if (not isinstance(capture, str) or not re.fullmatch('[a-f0-9]{32}', capture)
                or not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}', mac)
                or arm.get('device_id') != mac
                or not all(type(t) in (int, float) and math.isfinite(t) for t in (start, end))
                or not start <= now < end or not 0 < end - start <= 900
                or type(limit) is not int or not 1 <= limit <= 64):
            return
        target = self.directory / (capture + '.jsonl')
        if target.is_symlink():
            return
        if target.exists():
            if target.stat().st_size > 131072:
                return
            if len(target.read_text(encoding='utf-8').splitlines()) >= limit:
                return
        with target.open('a', encoding='utf-8') as output:
            output.write(json.dumps(event, ensure_ascii=False) + '\n')


learning_trace = LearningTrace(os.environ.get('XIAOZHI_LEARNING_TRACE_DIR'))
