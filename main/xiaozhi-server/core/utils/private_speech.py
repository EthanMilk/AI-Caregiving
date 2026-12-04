"""One private local synthesis. No text or audio may leave before its exact approval."""
import threading
import time

from core.utils.child_safety import review_timeout, snapshot

slots = threading.BoundedSemaphore(2)


class PrivateSpeech:
    def __init__(self, conn, sentence, text):
        self.conn, self.sentence, self.text = conn, sentence, text
        self.scope = snapshot(conn)
        self.until = time.monotonic() + review_timeout(conn) + 1
        self.changed = threading.Event()
        self.approved = False
        self.lock = threading.Lock()
        self.cancel_request = None

    def current(self):
        return (self.sentence == self.conn.sentence_id and not self.conn.client_abort
                and not self.conn.stop_event.is_set() and self.scope == snapshot(self.conn))

    def approve(self, text):
        if text != self.text or not self.current() or self.changed.is_set() or time.monotonic() >= self.until:
            self.discard()
            return False
        with self.lock:
            if self.changed.is_set() or not self.current():
                return False
            self.conn.formal_audio_fence = (self.sentence, self.scope)
            self.approved = True
            self.changed.set()
            return True

    def discard(self):
        with self.lock:
            if self.changed.is_set():
                return
            self.changed.set()
            cancel = self.cancel_request
        if cancel is not None:
            threading.Thread(target=cancel, daemon=True).start()

    def attach(self, cancel):
        with self.lock:
            if self.changed.is_set() and not self.approved:
                return False
            self.cancel_request = cancel
            return True

    def wait_for_approval(self):
        while not self.changed.wait(.05):
            if time.monotonic() >= self.until or not self.current():
                self.discard()
                break
        return self.approved and self.current()
