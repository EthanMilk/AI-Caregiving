import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.recognition_budget import bounded_native, recognition_budget, RecognitionBusy, native_work_allowed


async def pause(seconds):
    # The legacy suite shortens asyncio.sleep globally; these deadline tests
    # require actual loop time and an opportunity for native workers to exit.
    loop = asyncio.get_running_loop()
    done = loop.create_future()
    timer = loop.call_later(seconds, done.set_result, None)
    try:
        await done
    finally:
        timer.cancel()


@pytest.mark.asyncio
async def test_expired_parent_budget_never_starts_another_native_decoder():
    operation = MagicMock()
    with recognition_budget(0):
        with recognition_budget(60):
            with pytest.raises(asyncio.TimeoutError):
                await bounded_native(operation, slots=threading.BoundedSemaphore(1), timeout=60)
    operation.assert_not_called()


@pytest.mark.asyncio
async def test_timed_out_thread_pool_queue_never_runs_stale_audio_when_capacity_returns():
    loop = asyncio.get_running_loop()
    executor = ThreadPoolExecutor(max_workers=1)
    loop.set_default_executor(executor)
    release, entered = threading.Event(), threading.Event()
    def blocker():
        entered.set()
        release.wait(3)
    blocking = loop.run_in_executor(None, blocker)
    slots, operation = threading.BoundedSemaphore(1), MagicMock()
    try:
        while not entered.is_set():
            await pause(.01)
        with pytest.raises(asyncio.TimeoutError):
            await bounded_native(operation, slots=slots, timeout=.03)
        release.set()
        await blocking
        # Drain the same executor after the queued worker had its turn.
        await loop.run_in_executor(None, lambda: None)
        assert operation.call_count == 0
        assert slots.acquire(blocking=False)
        slots.release()
    finally:
        release.set()
        await blocking


@pytest.mark.asyncio
async def test_cancelled_primary_waiting_on_model_lock_cannot_run_after_the_lock_is_released():
    value, entered = provider(), threading.Event()
    lock = threading.Lock()
    class SignallingLock:
        def acquire(self, blocking=True, timeout=-1):
            if blocking:
                entered.set()
            return lock.acquire(blocking, timeout)
        def release(self):
            lock.release()
    lock.acquire()
    value._inference_lock = SignallingLock()
    value._inference_slots = threading.BoundedSemaphore(1)
    task = asyncio.create_task(value._bounded_generate(b'\0'*32000, False, False))
    try:
        while not entered.is_set():
            await pause(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        lock.release()
        for _ in range(100):
            if value._inference_slots.acquire(blocking=False):
                value._inference_slots.release()
                break
            await pause(.01)
        else:
            pytest.fail('Cancelled model-lock waiter did not retire')
        assert value.model.generate.call_count == 0
    finally:
        if lock.locked():
            lock.release()


@pytest.mark.asyncio
async def test_task_factory_failure_closes_the_coroutine_and_returns_native_capacity(monkeypatch):
    slots, operation = threading.BoundedSemaphore(1), MagicMock()
    def failed_factory(*_, **__):
        raise RuntimeError('synthetic task factory failure')
    with monkeypatch.context() as patch:
        patch.setattr(asyncio, 'create_task', failed_factory)
        with pytest.raises(RuntimeError, match='synthetic task factory'):
            await bounded_native(operation, slots=slots, timeout=1)
    assert slots.acquire(blocking=False)
    slots.release()
    assert native_work_allowed()
    assert operation.call_count == 0


@pytest.mark.asyncio
async def test_abandoned_vocabulary_decode_cannot_start_another_bilingual_model():
    from core.utils.english_lookup import EnglishLookupRecognizer
    value = object.__new__(EnglishLookupRecognizer)
    release, entered = threading.Event(), threading.Event()
    def accept(_):
        entered.set()
        release.wait(3)
    decoder = SimpleNamespace(SetWords=lambda _: None, AcceptWaveform=accept, FinalResult=MagicMock())
    value.model, value.decoder = object(), lambda *_: decoder
    value.verifier = SimpleNamespace(read_word=MagicMock())
    slots = threading.BoundedSemaphore(1)
    task = asyncio.create_task(bounded_native(value.analyze, b'\0'*32000, '看', slots=slots, timeout=.06))
    try:
        while not entered.is_set():
            await pause(.01)
        with pytest.raises(asyncio.TimeoutError):
            await task
        release.set()
        for _ in range(100):
            if slots.acquire(blocking=False):
                slots.release()
                break
            await pause(.01)
        else:
            pytest.fail('Abandoned vocabulary decoder did not retire')
        assert decoder.FinalResult.call_count == 0
        assert value.verifier.read_word.call_count == 0
    finally:
        release.set()


@pytest.mark.asyncio
@pytest.mark.parametrize('blocked_stage', ['verifier', 'constructor'])
async def test_abandoned_english_setup_cannot_start_a_following_vocabulary_decode(blocked_stage):
    from core.utils.english_lookup import EnglishLookupRecognizer
    value = object.__new__(EnglishLookupRecognizer)
    release, entered = threading.Event(), threading.Event()
    decoder = SimpleNamespace(SetWords=lambda _: None, AcceptWaveform=MagicMock(),
                              FinalResult=lambda: '{"result": []}')
    def block(result):
        entered.set()
        release.wait(3)
        return result
    value.model = object()
    value.verifier = SimpleNamespace(read_word=lambda *_: block({'status': 'UNAVAILABLE'}))
    value.decoder = lambda *_: block(decoder) if blocked_stage == 'constructor' else decoder
    slots = threading.BoundedSemaphore(1)
    # An English token outside the short teaching list verifies bilingually
    # first; a Chinese
    # homophone enters vocabulary setup directly.
    primary = 'banana' if blocked_stage == 'verifier' else '看'
    task = asyncio.create_task(bounded_native(value.analyze, b'\0'*32000, primary, slots=slots, timeout=2))
    try:
        while not entered.is_set():
            if task.done():
                pytest.fail('Expected setup stage was not entered')
            await pause(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        release.set()
        for _ in range(100):
            if slots.acquire(blocking=False):
                slots.release()
                break
            await pause(.01)
        else:
            pytest.fail('Cancelled vocabulary setup did not retire')
        assert decoder.AcceptWaveform.call_count == 0
    finally:
        release.set()


@pytest.mark.asyncio
async def test_repeated_cancellations_cannot_release_running_slots_or_accumulate_native_jobs():
    release, slots, calls = threading.Event(), threading.BoundedSemaphore(2), []
    def native():
        calls.append(1)
        release.wait(3)
    try:
        for number in range(2):
            task=asyncio.create_task(bounded_native(native, slots=slots, timeout=2))
            while len(calls)<=number:
                if task.done():
                    pytest.fail('Native worker did not enter before cancellation')
                await pause(.01)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        for _ in range(10):
            with pytest.raises(RecognitionBusy):
                await bounded_native(native, slots=slots, timeout=.03)
        assert len(calls) == 2
        assert not slots.acquire(blocking=False)
    finally:
        release.set()
        for _ in range(100):
            first=slots.acquire(blocking=False)
            second=first and slots.acquire(blocking=False)
            if first:slots.release()
            if second:
                slots.release()
                break
            await pause(.01)
        else:
            pytest.fail('Native slot did not return after decoder completion')


def provider():
    value = object.__new__(ASRProvider)
    value.language, value.fast_stop = 'zh', False
    value._inference_lock = threading.Lock()
    value.model = SimpleNamespace(generate=MagicMock(return_value=[{'text':'<|en|><|Speech|>Internationalization.'}]))
    return value


@pytest.mark.asyncio
async def test_regular_hardware_question_never_needs_an_english_slot_even_when_saturated():
    value = provider()
    value._auxiliary_slots = threading.BoundedSemaphore(0)
    value._english_lookup = SimpleNamespace(analyze=MagicMock())
    primary = {'content':'现在的音量是多少？'}
    assert await value.enrich_lookup(b'\0'*32000, primary) == primary
    value._english_lookup.analyze.assert_not_called()


@pytest.mark.asyncio
async def test_slow_lookup_keeps_primary_text_and_cannot_apply_late_candidate():
    value, release = provider(), threading.Event()
    def slow(*_):
        release.wait(3)
        return {'word':'cat','confidence':1}, {'status':'CANDIDATE'}
    value._english_lookup = SimpleNamespace(analyze=slow)
    try:
        with recognition_budget(.06):
            # The subject is an optional decoder timing out after primary
            # recognition. Do not spend this tiny budget scheduling a separate
            # primary worker on a busy test host.
            result = await value.enrich_lookup(b'\0'*32000, {'content':'Internationalization.'})
        assert result['content'] == 'Internationalization.'
        assert result['englishUncertain'] is True
        assert result['_englishLookupDiagnostic']['status'] == 'TIMEOUT'
        release.set()
        await pause(.03)
        assert 'englishCandidate' not in result
    finally:
        release.set()


@pytest.mark.asyncio
async def test_slow_control_decoder_cannot_hold_or_rewrite_general_recognition():
    value, release = provider(), threading.Event()
    value.fast_stop = True
    value.model.generate.return_value = [{'text':'<|zh|><|Speech|>不要待机。'}]
    def slow(*_):
        release.wait(3)
        return {'content':'待机','source':'LOCAL_STANDBY'}
    value._stop_recognizer = SimpleNamespace(recognize_control=slow)
    try:
        with recognition_budget(.06):
            result = await value._recognize_text(b'\0'*32000)
        assert result['content'] == '不要待机。'
        assert 'source' not in result
    finally:
        release.set()
