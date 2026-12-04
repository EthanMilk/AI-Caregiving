"""One utterance deadline, with native slots owned until inference really exits."""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import time
import threading

from core.utils.asr_timing import native_call


class RecognitionBusy(Exception):
    pass


_deadline = ContextVar('recognition_deadline', default=None)
_abandoned = ContextVar('native_recognition_abandoned', default=None)
_acoustic_reads = ContextVar('utterance_acoustic_reads', default=None)
_CACHEABLE_ACOUSTIC_STATUSES = frozenset({'SPEECH', 'UNRESOLVED', 'NO_TRANSCRIPT', 'NO_SPEECH'})


def remaining_budget(maximum):
    deadline = _deadline.get()
    return min(maximum, max(0, deadline - time.monotonic())) if deadline is not None else maximum


def native_work_allowed():
    abandoned, deadline = _abandoned.get(), _deadline.get()
    return (abandoned is None or not abandoned.is_set()) and (deadline is None or time.monotonic() < deadline)


@contextmanager
def recognition_budget(seconds):
    deadline = time.monotonic() + seconds
    parent = _deadline.get()
    token = _deadline.set(min(parent, deadline) if parent is not None else deadline)
    # Native sub-deadlines share the current utterance. Every outer recognition
    # starts with fresh evidence, even when two recordings have identical PCM.
    reads_token = (_acoustic_reads.set({'results': {}, 'hits': 0, 'misses': 0})
                   if parent is None else None)
    try:
        yield
    finally:
        if reads_token is not None:
            _acoustic_reads.reset(reads_token)
        _deadline.reset(token)


def acoustic_read_stats():
    state = _acoustic_reads.get()
    return ({'hits': state['hits'], 'misses': state['misses'], 'entries': len(state['results'])}
            if state is not None else {'hits': 0, 'misses': 0, 'entries': 0})


async def bounded_acoustic_read(operation, *args, slots, timeout):
    """Reuse completed whole-audio evidence only inside this utterance.

    Reader identity separates unprompted/contextual streams sharing weights.
    Pending, timed-out or temporarily unavailable calls are never reused.
    Native execution and capacity ownership still belong to bounded_native.
    """
    if remaining_budget(timeout) <= 0:
        raise asyncio.TimeoutError()
    if not native_work_allowed():
        raise RecognitionBusy()
    state = _acoustic_reads.get()
    eligible = (state is not None and getattr(operation, '__name__', '') == 'read_speech'
                and len(args) == 1 and isinstance(args[0], bytes)
                and 5760 <= len(args[0]) <= 480000 and len(args[0]) % 2 == 0)
    key = None
    if eligible:
        try:
            key = (operation, args[0])
            if key in state['results']:
                state['hits'] += 1
                return deepcopy(state['results'][key])
        except TypeError:
            key = None
        state['misses'] += 1
    result = await bounded_native(operation, *args, slots=slots, timeout=timeout)
    if (key is not None and native_work_allowed() and len(state['results']) < 8
            and isinstance(result, dict) and result.get('status') in _CACHEABLE_ACOUSTIC_STATUSES):
        state['results'][key] = deepcopy(result)
    return result


async def bounded_native(operation, *args, slots, timeout):
    remaining = remaining_budget(timeout)
    if remaining <= 0:
        raise asyncio.TimeoutError()
    abandoned = threading.Event()
    timing = native_call(operation, args)

    def work():
        token = timing.begin() if timing is not None else None
        try:
            if not native_work_allowed():
                raise RecognitionBusy()
            return operation(*args)
        finally:
            slots.release()
            if timing is not None:
                timing.finish(token, not native_work_allowed())

    if not slots.acquire(blocking=False):
        if timing is not None:
            timing.log('NATIVE_NOT_QUEUED', reason='NO_SLOT')
        raise RecognitionBusy()
    if timing is not None:
        timing.submitted()
    # Cancelling a waiter cannot cancel a native decoder or release its slot.
    # The job's own deadline also applies if the executor starts it much later.
    try:
        with recognition_budget(remaining):
            token = _abandoned.set(abandoned)
            try:
                coroutine = asyncio.to_thread(work)
                try:
                    task = asyncio.create_task(coroutine)
                except BaseException:
                    coroutine.close()
                    raise
            finally:
                _abandoned.reset(token)
    except BaseException:
        slots.release()
        raise
    try:
        task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        return await asyncio.wait_for(asyncio.shield(task), timeout=remaining)
    except BaseException:
        abandoned.set()
        if timing is not None:
            timing.waiter_expired()
        raise
