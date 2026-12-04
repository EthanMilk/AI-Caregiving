"""Content-free S31 timing events, joined by connection and turn across restarts."""
import atexit
from collections import OrderedDict
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import queue
import sqlite3
import threading
import time
import unicodedata


_events = queue.Queue(maxsize=512)
_lock = threading.Lock()
_worker = None
_secret = os.urandom(32)
_recent = OrderedDict()


def question_key(question, profile):
    normalized = unicodedata.normalize('NFKC', question).casefold().strip().rstrip('。！？.!?')
    return hmac.digest(_secret, (str(profile) + '\0' + normalized).encode(), hashlib.sha256).hex()


def first_seen(question, profile):
    key = question_key(question, profile)
    with _lock:
        fresh = key not in _recent
        _recent[key] = None
        _recent.move_to_end(key)
        if len(_recent) > 100:
            _recent.popitem(last=False)
        return fresh


def record(connection, turn, at, stage, values):
    global _worker
    if not os.environ.get('XIAOZHI_S31_VOICE_ROOT'):
        return
    with _lock:
        if _worker is None or not _worker.is_alive():
            _worker = threading.Thread(target=_write, name='s31-latency-receipts', daemon=True)
            _worker.start()
    try:
        _events.put_nowait((connection, turn, at, stage, values))
    except queue.Full:
        logging.getLogger(__name__).warning('S31_LATENCY_RECEIPT_QUEUE_FULL')


def _write():
    root = Path(os.environ['XIAOZHI_S31_VOICE_ROOT']).resolve().parents[1]
    try:
        with sqlite3.connect(root / '.runtime/s31-latency.sqlite3', timeout=2) as db:
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('''CREATE TABLE IF NOT EXISTS receipts(connection TEXT, turn TEXT,
                at_ms INTEGER, stage TEXT, metrics TEXT, PRIMARY KEY(connection,turn,stage))''')
            db.execute('DELETE FROM receipts WHERE at_ms < ?', (int((time.time()-14*86400)*1000),))
            db.commit()
            while True:
                entry = _events.get()
                if entry is None:
                    return
                connection, turn, at, stage, values = entry
                db.execute('INSERT OR REPLACE INTO receipts VALUES(?,?,?,?,?)',
                           (connection, turn, at, stage, json.dumps(values, separators=(',', ':'))))
                db.commit()
    except (OSError, sqlite3.Error):
        logging.getLogger(__name__).exception('S31_LATENCY_RECEIPT_UNAVAILABLE')


@atexit.register
def _close():
    if _worker is not None and _worker.is_alive():
        try:
            _events.put(None, timeout=.3)
            _worker.join(1)
        except queue.Full:
            pass
