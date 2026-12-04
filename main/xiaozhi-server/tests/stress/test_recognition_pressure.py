"""No device, model, network, or audio retention: exercise bounded ownership."""
import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.utils.audio_input import AudioInputUtterance, begin_capture
from core.utils.recognition_dispatcher import RecognitionDispatcher, current_recognition
from core.utils.recognized_turns import RecognizedTurnDispatcher


@pytest.mark.asyncio
async def test_sixteen_devices_cannot_accumulate_business_tasks_under_ten_thousand_requests():
    release = asyncio.Event()
    connections, workers = [], []
    entered = set()
    all_entered = asyncio.Event()
    async def router(c, text):
        entered.add(c.index)
        if len(entered) == 16:
            all_entered.set()
        await release.wait()
    for index in range(16):
        conn = SimpleNamespace(index=index, stop_event=threading.Event(), logger=MagicMock())
        worker = RecognizedTurnDispatcher(conn)
        worker.submit('first', router)
        connections.append(conn)
        workers.append(worker)
    await asyncio.wait_for(all_entered.wait(), 3)
    assert len(entered) == 16
    tasks = [worker.task for worker in workers]
    for index in range(10000):
        worker = workers[index % 16]
        worker.submit('ordinary complete sentence', router)
        assert len(worker.pending) <= 4
    assert [worker.task for worker in workers] == tasks
    assert sum(c.audio_input_stats['routingQueueRejected'] for c in connections) == 10000 - 64
    release.set()
    await asyncio.gather(*(worker.task for worker in workers))
    assert all(not worker.pending and worker.active is None for worker in workers)


@pytest.mark.asyncio
async def test_one_thousand_capture_resets_never_spawn_another_blocked_native_recognizer():
    conn = SimpleNamespace(stop_event=threading.Event(), logger=MagicMock(), reset_audio_states=MagicMock())
    entered, release = asyncio.Event(), asyncio.Event()
    started = 0
    delivered = []
    async def recognize(c, utterance):
        nonlocal started
        started += 1
        entered.set()
        await release.wait()
        if current_recognition(c, utterance): delivered.append(utterance[0])
    worker = conn.recognition_dispatcher = RecognitionDispatcher(conn, recognize)
    worker.submit(AudioInputUtterance([b'old']))
    await entered.wait()
    original_task = worker.task
    for _ in range(1000):
        worker.submit(AudioInputUtterance([b'old pending']))
        begin_capture(conn)
        assert worker.task is original_task and not worker.pending and worker.pending_bytes == 0
    worker.submit(AudioInputUtterance([b'new complete command']))
    release.set()
    await worker.task
    assert started == 2 and delivered == [b'new complete command']


@pytest.mark.asyncio
async def test_expired_queue_never_executes_delayed_hardware_work():
    conn = SimpleNamespace(stop_event=threading.Event(), logger=MagicMock())
    entered, release = asyncio.Event(), asyncio.Event()
    executed = []
    async def router(c, text):
        if text == 'first':
            entered.set()
            await release.wait()
        executed.append(text)
    now = [0.0]
    worker = RecognizedTurnDispatcher(conn, max_wait=8, clock=lambda: now[0])
    worker.submit('first', router)
    await entered.wait()
    worker.submit('打开摄像头', router)
    now[0] = 9.0
    release.set()
    await worker.task
    assert executed == ['first']
    assert conn.audio_input_stats['routingQueueExpired'] == 1 and conn.audio_input_retry_notice
