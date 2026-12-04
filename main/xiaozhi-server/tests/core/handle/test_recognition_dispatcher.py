import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, AsyncMock, patch

import pytest

from core.utils.audio_input import AudioInputUtterance, begin_capture
from core.utils.recognition_dispatcher import RecognitionDispatcher, current_recognition


@pytest.mark.asyncio
async def test_slow_model_preserves_admitted_turn_order_and_rejects_excess_without_task_growth():
    conn=SimpleNamespace(stop_event=threading.Event(),logger=MagicMock())
    entered,release=asyncio.Event(),asyncio.Event()
    calls=[];delivered=[]
    async def recognize(connection, utterance):
        calls.append(utterance[0])
        if len(calls)==1:
            entered.set();await release.wait()
        if current_recognition(connection,utterance):delivered.append(utterance[0])
    dispatcher=RecognitionDispatcher(conn,recognize)
    dispatcher.submit(AudioInputUtterance([b'old turn']))
    await entered.wait();worker=dispatcher.task
    for i in range(10000):
        dispatcher.submit(AudioInputUtterance([str(i).encode()]))
        assert dispatcher.task is worker
    assert len(dispatcher.pending)==3
    assert conn.audio_input_stats['recognitionQueueRejected']==9997
    release.set();await worker
    assert calls==[b'old turn',b'0',b'1',b'2'] and delivered==calls
    assert not dispatcher.pending and dispatcher.pending_bytes==0


@pytest.mark.asyncio
async def test_new_capture_and_disconnect_invalidate_running_and_pending_recognition():
    conn=SimpleNamespace(stop_event=threading.Event(),logger=MagicMock(),reset_audio_states=MagicMock())
    entered,release=asyncio.Event(),asyncio.Event();committed=[]
    async def recognize(connection,utterance):
        entered.set();await release.wait()
        if current_recognition(connection,utterance):committed.append(utterance)
    conn.recognition_dispatcher=RecognitionDispatcher(conn,recognize)
    conn.recognition_dispatcher.submit(AudioInputUtterance([b'old command']))
    await entered.wait()
    conn.recognition_dispatcher.submit(AudioInputUtterance([b'pending command']))
    begin_capture(conn);release.set();await conn.recognition_dispatcher.task
    assert not committed and not conn.recognition_dispatcher.pending
    conn.stop_event.set()
    conn.recognition_dispatcher.submit(AudioInputUtterance([b'after disconnect']))
    assert not conn.recognition_dispatcher.pending


@pytest.mark.asyncio
async def test_capture_resync_retires_active_waiter_before_the_next_complete_command():
    conn=SimpleNamespace(stop_event=threading.Event(),logger=MagicMock(),reset_audio_states=MagicMock())
    entered,release,next_command,retired=(asyncio.Event() for _ in range(4))
    delivered=[]
    async def recognize(connection,utterance):
        if utterance[0]==b'old capture':
            entered.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                retired.set()
                raise
        if current_recognition(connection,utterance):
            delivered.append(utterance[0])
            next_command.set()
    dispatcher=conn.recognition_dispatcher=RecognitionDispatcher(conn,recognize)
    dispatcher.submit(AudioInputUtterance([b'old capture']))
    await entered.wait()
    try:
        begin_capture(conn)
        dispatcher.submit(AudioInputUtterance([b'new hardware question']))
        # This is a deadlock watchdog, not an acoustic latency assertion.
        await asyncio.wait_for(next_command.wait(),.3)
        assert retired.is_set()
        assert delivered==[b'new hardware question']
    finally:
        release.set()
        await asyncio.wait_for(dispatcher.task,1)
    assert not dispatcher.pending and dispatcher.pending_bytes==0


@pytest.mark.asyncio
async def test_resync_cancellation_reaches_a_native_recognition_waiting_for_the_model():
    from core.providers.asr.fun_local import ASRProvider
    conn=SimpleNamespace(stop_event=threading.Event(),logger=MagicMock(),reset_audio_states=MagicMock())
    provider=object.__new__(ASRProvider)
    lock,entered=threading.Lock(),threading.Event()
    class ModelLock:
        def acquire(self,blocking=True,timeout=-1):
            entered.set()
            return lock.acquire(blocking,timeout)
        def release(self):lock.release()
    provider._inference_lock=ModelLock()
    provider._inference_slots=threading.BoundedSemaphore(2)
    provider.language='zh'
    provider.model=SimpleNamespace(generate=MagicMock(return_value=[]))
    retired=asyncio.Event()
    async def recognize(connection,utterance):
        try:await provider._bounded_generate(utterance[0],False,False)
        except asyncio.CancelledError:
            retired.set()
            raise
    dispatcher=conn.recognition_dispatcher=RecognitionDispatcher(conn,recognize)
    lock.acquire()
    dispatcher.submit(AudioInputUtterance([b'old audio']))
    try:
        assert await asyncio.to_thread(entered.wait,2)
        begin_capture(conn)
        dispatcher.submit(AudioInputUtterance([b'new audio']))
        await asyncio.wait_for(retired.wait(),.3)
    finally:
        lock.release()
        await asyncio.wait_for(dispatcher.task,2)
    assert provider.model.generate.call_count==1
    assert provider.model.generate.call_args.kwargs['input']==b'new audio'


@pytest.mark.asyncio
async def test_repeated_capture_boundaries_keep_one_worker_and_only_the_latest_capture():
    conn=SimpleNamespace(stop_event=threading.Event(),logger=MagicMock(),reset_audio_states=MagicMock())
    entered,release=asyncio.Event(),asyncio.Event()
    delivered=[]
    async def recognize(connection,utterance):
        if utterance[0]==b'old':
            entered.set()
            await release.wait()
        delivered.append(utterance[0])
    dispatcher=conn.recognition_dispatcher=RecognitionDispatcher(conn,recognize)
    dispatcher.submit(AudioInputUtterance([b'old']))
    await entered.wait()
    worker=dispatcher.task
    try:
        for index in range(1000):
            begin_capture(conn)
            dispatcher.submit(AudioInputUtterance([str(index).encode()]))
            assert dispatcher.task is worker
            assert len(dispatcher.pending)==1
        await asyncio.wait_for(worker,1)
        assert delivered==[b'999']
        assert not dispatcher.pending and dispatcher.active is None
    finally:
        release.set()
        await asyncio.wait_for(worker,1)
