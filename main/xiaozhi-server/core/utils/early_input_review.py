"""An in-flight INPUT review may follow only its exact recognized audio turn."""
import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
import re
import time

from core.utils import child_safety
from core.utils.speech_intents import complete_arithmetic


def owner_question(result, playback, language):
    from core.utils.incremental_asr import complete_question
    from core.utils.speech_decision import decide_input
    from core.utils.speech_intents import text_content
    if complete_question(result, playback, language, review_quantity=True):
        return True
    text = text_content(result)
    return (isinstance(text, str) and 4 <= len(text) <= 600
            and decide_input(result, playback, language).action == 'ACCEPT'
            and (text.endswith(('？', '?')) or re.match(
                r'^(?:请|能不能|可不可以)?(?:讲[个一]|解释|介绍|告诉我|说说|聊聊|给我讲|帮我解释)', text) is not None))


def scope(conn):
    pet = child_safety.review_settings(conn)
    return (getattr(conn, 'audio_input_generation', 0), getattr(conn, 'device_id', None),
            pet.get('allowed'), pet.get('standalone'), pet.get('monitorVersion'),
            tuple((item['role'], item['content']) for item in child_safety.context(conn)))


class InputReview:
    def __init__(self, conn, text, *, allow_arithmetic=False, deadline=None):
        self.conn = conn
        self.text = text
        self.allow_arithmetic = allow_arithmetic and complete_arithmetic(text)
        self.issued = self.expected = child_safety.snapshot(conn)
        self.scope = scope(conn)
        self.capture_generation = (getattr(conn, 'asr_utterance_generation', 0)
                                   if getattr(conn, 's31_quality_session', False) else None)
        self.retained_endpoint = False
        self.routing_task = None
        self.sentence_id = None
        limit = time.monotonic() + child_safety.review_timeout(conn)
        self.expires = limit if deadline is None else min(limit, deadline)
        self.task = None

    def _capture_current(self):
        if self.routing_task is not None:
            return not self.routing_task.done()
        return (self.capture_generation is None
                or self.capture_generation == getattr(self.conn, 'asr_utterance_generation', 0))

    def current(self):
        if (getattr(self.conn, 'early_child_input', None) is not self
                or self.expected != child_safety.snapshot(self.conn)
                or self.scope != scope(self.conn)):
            return False
        if self.sentence_id is not None:
            return self.sentence_id == self.conn.sentence_id and not self.conn.client_abort
        return self._capture_current()

    def matches(self, text, *, allow_arithmetic=False):
        return (self.text == text and self.current()
                and self.allow_arithmetic == (allow_arithmetic and complete_arithmetic(text)))

    def retain_at_endpoint(self):
        # The next audio reset is the normal detachment of this very utterance.
        if (self.retained_endpoint or self.capture_generation is None or self.routing_task is not None
                or self.sentence_id is not None or not self.current()):
            return False
        self.capture_generation += 1
        self.retained_endpoint = True
        return True

    def discard(self):
        if getattr(self.conn, 'early_child_input', None) is self and self.sentence_id is None:
            self.conn.early_child_input = None
            if not self.task.done():
                self.task.cancel()

    def retain_for_routing(self, text, *, allow_arithmetic=False):
        if (self.capture_generation is None or self.routing_task is not None or self.sentence_id is not None
                or not self.matches(text, allow_arithmetic=allow_arithmetic)):
            return
        self.routing_task = asyncio.current_task()
        self.routing_task.add_done_callback(self._release_unrouted)

    def _release_unrouted(self, routing_task):
        if self.routing_task is not routing_task:
            return
        self.routing_task = None
        if getattr(self.conn, 'early_child_input', None) is self:
            self.conn.early_child_input = None
        if not self.task.done():
            self.task.cancel()

    def advance(self, text, index, *, sentence_id=None, allow_arithmetic=False):
        # Only the owner coroutine calls this immediately after its own increment.
        expected = list(self.expected)
        expected[index] += 1
        if (self.text != text or tuple(expected) != child_safety.snapshot(self.conn)
                or self.allow_arithmetic != (allow_arithmetic and complete_arithmetic(text))
                or self.scope != scope(self.conn) or self.conn.early_child_input is not self
                or self.sentence_id is not None or not self._capture_current()
                or (self.routing_task is not None and self.routing_task is not asyncio.current_task())):
            return False
        self.expected = tuple(expected)
        # Later VAD endpoints may contain nothing but noise. The accepted reply
        # continues to own this exact review until its sentence is superseded.
        if self.capture_generation is not None and sentence_id is not None:
            self.sentence_id = sentence_id
            self.routing_task = None
        return True

    async def consume(self, text):
        if self.text != text or not self.current():
            return None
        try:
            result = await asyncio.shield(self.task)
        except asyncio.CancelledError:
            if not self.task.cancelled():
                raise
            return None
        # A definitive rejection for this exact request also owns its audit.
        if not self.current() or result.get('superseded') or result.get('_reviewSnapshot') != self.issued:
            return None
        return {**result, '_reviewSnapshot': self.expected}


def start(conn, text, *, allow_arithmetic=False, deadline=None):
    pet = child_safety.review_settings(conn)
    if (not child_safety.required(conn) or pet.get('allowed') is not True
            or not pet.get('childId') or pet.get('version') is None
            or not isinstance(text, str) or not 1 <= len(text) <= 600):
        return None
    previous = getattr(conn, 'early_child_input', None)
    if (previous is not None and not previous.retained_endpoint
            and previous.sentence_id is None and previous.routing_task is None
            and previous.task is not None and not previous.task.cancelled()
            and time.monotonic() < previous.expires and previous.matches(text, allow_arithmetic=allow_arithmetic)):
        return previous
    committed = getattr(conn, 'ordered_output', None)
    if (previous is not None and previous.current()
            and (previous.routing_task is not None
                 or (committed is not None and committed.sentence == getattr(conn, 'sentence_id', None)
                     and not committed.finished.is_set()))):
        # A preview for the next capture must not supersede the current reply's review.
        return None
    if previous is not None and not previous.task.done():
        previous.task.cancel()
    ticket = conn.early_child_input = InputReview(conn, text, allow_arithmetic=allow_arithmetic, deadline=deadline)
    ticket.task = asyncio.create_task(child_safety.review(conn, text, 'INPUT', owner=ticket,
        allow_arithmetic=ticket.allow_arithmetic, deadline=ticket.expires))
    return ticket


def approved_or_review(conn, ticket, text, *, allow_arithmetic=False, deadline=None):
    if isinstance(ticket, InputReview) and ticket.matches(text, allow_arithmetic=allow_arithmetic):
        pending = asyncio.run_coroutine_threadsafe(ticket.consume(text), conn.loop)
        limit = ticket.expires if deadline is None else min(ticket.expires, deadline)
        try:
            result = pending.result(timeout=max(0, limit - time.monotonic()))
        except FutureTimeout:
            pending.cancel()
            conn.loop.call_soon_threadsafe(ticket.task.cancel)
            if ticket.scope[0] != getattr(conn, 'audio_input_generation', 0) or not ticket.current():
                return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'SUPERSEDED', 'superseded': True}
            return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'TIMEOUT',
                    'reply': child_safety.UNAVAILABLE}
        else:
            if result is not None and ticket.current():
                return result
    if isinstance(ticket, InputReview) and ticket.sentence_id is not None:
        if not ticket.current():
            return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'SUPERSEDED', 'superseded': True}
        return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'UNAVAILABLE',
                'reply': child_safety.UNAVAILABLE}
    if isinstance(ticket, InputReview) and (
            ticket.scope[0] != getattr(conn, 'audio_input_generation', 0)
            or ticket.issued[:3] != child_safety.snapshot(conn)[:3]):
        return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'SUPERSEDED', 'superseded': True}
    return child_safety.review_sync(conn, text, 'INPUT', allow_arithmetic=allow_arithmetic, deadline=deadline)
