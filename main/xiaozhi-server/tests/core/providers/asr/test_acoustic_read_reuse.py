import asyncio
import threading

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.utils.recognition_budget import recognition_budget, acoustic_read_stats

PCM = b'\x10\x01' * 32000


async def pause(seconds):
    # Other suite fixtures shorten asyncio.sleep; cancellation checks need
    # real loop time while waiting for native capacity to be released.
    loop = asyncio.get_running_loop()
    done = loop.create_future()
    timer = loop.call_later(seconds, done.set_result, None)
    try:
        await done
    finally:
        timer.cancel()


class Reader:
    def __init__(self, text='听拼读', status='SPEECH'):
        self.calls = 0
        self.text, self.status = text, status

    def read_speech(self, pcm):
        assert pcm == PCM or isinstance(pcm, bytes)
        self.calls += 1
        return {'status': self.status, 'text': self.text, 'evidence': {'complete': [True]}}


def provider():
    return object.__new__(ASRProvider)


@pytest.mark.asyncio
async def test_repeated_whole_audio_review_uses_one_completed_read_and_defensive_copies():
    item, reader = provider(), Reader()
    with recognition_budget(2):
        first = await item._optional_native(reader.read_speech, PCM)
        first['text'] = 'modified by caller'
        first['evidence']['complete'].append(False)
        second = await item._optional_native(reader.read_speech, bytes(bytearray(PCM)))
        assert second['text'] == '听拼读' and second['evidence']['complete'] == [True]
        assert reader.calls == 1 and acoustic_read_stats() == {'hits': 1, 'misses': 1, 'entries': 1}
    assert acoustic_read_stats() == {'hits': 0, 'misses': 0, 'entries': 0}


@pytest.mark.asyncio
async def test_new_recording_budget_always_rereads_even_identical_pcm():
    item, reader = provider(), Reader()
    for _ in range(2):
        with recognition_budget(2):
            await item._optional_native(reader.read_speech, PCM)
            assert acoustic_read_stats()['hits'] == 0
    assert reader.calls == 2


@pytest.mark.asyncio
async def test_contextual_and_unprompted_readers_sharing_weights_are_distinct():
    item, contextual, unprompted = provider(), Reader('听拼读'), Reader('听听读')
    with recognition_budget(2):
        assert (await item._optional_native(contextual.read_speech, PCM))['text'] == '听拼读'
        assert (await item._optional_native(unprompted.read_speech, PCM))['text'] == '听听读'
        assert contextual.calls == unprompted.calls == 1 and acoustic_read_stats()['entries'] == 2


@pytest.mark.asyncio
async def test_different_complete_recording_in_one_scope_is_not_replaced():
    item, reader = provider(), Reader()
    with recognition_budget(2):
        await item._optional_native(reader.read_speech, PCM)
        await item._optional_native(reader.read_speech, b'\x20\x01' * 32000)
    assert reader.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('status', ['BUSY', 'TIMEOUT', 'UNAVAILABLE', 'INVALID_AUDIO'])
async def test_temporary_failure_can_recover_during_same_utterance(status):
    item, reader = provider(), Reader(status=status)
    with recognition_budget(2):
        assert (await item._optional_native(reader.read_speech, PCM))['status'] == status
        reader.status = 'SPEECH'
        assert (await item._optional_native(reader.read_speech, PCM))['status'] == 'SPEECH'
    assert reader.calls == 2


@pytest.mark.asyncio
@pytest.mark.parametrize('status', ['SPEECH', 'UNRESOLVED', 'NO_TRANSCRIPT', 'NO_SPEECH'])
async def test_completed_positive_and_nonpositive_evidence_are_equally_reused(status):
    item, reader = provider(), Reader(status=status)
    with recognition_budget(2):
        first = await item._optional_native(reader.read_speech, PCM)
        second = await item._optional_native(reader.read_speech, PCM)
        assert first == second
    assert reader.calls == 1


@pytest.mark.asyncio
async def test_expired_nested_budget_cannot_read_cached_evidence():
    item, reader = provider(), Reader()
    with recognition_budget(2):
        await item._optional_native(reader.read_speech, PCM)
        with recognition_budget(0):
            with pytest.raises(asyncio.TimeoutError):
                await item._optional_native(reader.read_speech, PCM)
        assert (await item._optional_native(reader.read_speech, PCM))['text'] == '听拼读'
    assert reader.calls == 1


@pytest.mark.asyncio
async def test_parallel_utterances_do_not_share_a_completed_transcript():
    item, reader = provider(), Reader()
    async def turn():
        with recognition_budget(2):
            return await item._optional_native(reader.read_speech, PCM)
    results = await asyncio.gather(turn(), turn())
    assert all(result['text'] == '听拼读' for result in results) and reader.calls == 2


@pytest.mark.asyncio
async def test_late_native_completion_after_timeout_never_becomes_cached_evidence():
    item = provider()
    item._auxiliary_slots = threading.BoundedSemaphore(1)
    entered, release = threading.Event(), threading.Event()
    class DelayedReader:
        calls = 0
        def read_speech(self, pcm):
            self.calls += 1
            if self.calls == 1:
                entered.set()
                release.wait(2)
                return {'status': 'SPEECH', 'text': 'late'}
            return {'status': 'SPEECH', 'text': 'fresh'}
    reader = DelayedReader()
    try:
        with recognition_budget(2):
            with pytest.raises(asyncio.TimeoutError):
                await item._optional_native(reader.read_speech, PCM, timeout=.03)
            assert entered.is_set() and acoustic_read_stats()['entries'] == 0
            release.set()
            for _ in range(100):
                if item._auxiliary_slots.acquire(blocking=False):
                    item._auxiliary_slots.release()
                    break
                await pause(.01)
            result = await item._optional_native(reader.read_speech, PCM)
            assert result['text'] == 'fresh' and reader.calls == 2
    finally:
        release.set()


@pytest.mark.asyncio
async def test_reuse_requires_explicit_utterance_scope_and_is_bounded_in_size():
    item, reader = provider(), Reader()
    await item._optional_native(reader.read_speech, PCM)
    await item._optional_native(reader.read_speech, PCM)
    assert reader.calls == 2
    readers = [Reader(str(i)) for i in range(9)]
    with recognition_budget(2):
        for current in readers:
            await item._optional_native(current.read_speech, PCM)
        assert acoustic_read_stats()['entries'] == 8
        await item._optional_native(readers[-1].read_speech, PCM)
        assert readers[-1].calls == 2
