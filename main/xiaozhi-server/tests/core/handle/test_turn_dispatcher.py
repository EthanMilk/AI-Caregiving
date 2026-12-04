from concurrent.futures import ThreadPoolExecutor
import threading
from types import SimpleNamespace

from core.utils.turn_dispatcher import TurnDispatcher


def test_blocked_model_threads_keep_only_latest_pending_turn():
    with ThreadPoolExecutor(max_workers=5) as executor:
        conn = SimpleNamespace(executor=executor, stop_event=threading.Event(), monitor_generation=0)
        dispatcher = TurnDispatcher(conn)
        release = threading.Event()
        entered = [threading.Event() for _ in range(5)]
        def blocking(index):
            entered[index].set()
            assert release.wait(5)
        active = []
        try:
            for index in range(5):
                active.append(dispatcher.submit(blocking, 0, index))
                assert entered[index].wait(1)
            executed = []
            pending = []
            for generation in range(1, 1001):
                conn.monitor_generation = generation
                pending.append(dispatcher.submit(executed.append, generation, generation))
            assert len(dispatcher.workers) == 5
            assert executor._work_queue.qsize() == 0
            assert all(future.cancelled() for future in pending[:-1])
            release.set()
            assert pending[-1].result(2) is None
            assert executed == [1000]
            for future in active:
                future.result(2)
        finally:
            dispatcher.close()
            release.set()


def test_close_drops_pending_turn_without_executing_hardware_callback():
    with ThreadPoolExecutor(max_workers=1) as executor:
        conn = SimpleNamespace(executor=executor, stop_event=threading.Event(), monitor_generation=1)
        dispatcher = TurnDispatcher(conn, workers=1)
        release, entered = threading.Event(), threading.Event()
        def running():
            entered.set()
            assert release.wait(5)
        active = dispatcher.submit(running, 1)
        try:
            assert entered.wait(1)
            executed = []
            pending = dispatcher.submit(executed.append, 1, 'old write')
            dispatcher.close()
            release.set()
            active.result(2)
            assert pending.cancelled() and not executed
            assert dispatcher.submit(executed.append, 1, 'closed write').cancelled()
        finally:
            dispatcher.close()
            release.set()


def test_cancelled_latest_turn_is_not_executed():
    with ThreadPoolExecutor(max_workers=1) as executor:
        conn = SimpleNamespace(executor=executor, stop_event=threading.Event(), monitor_generation=1)
        dispatcher = TurnDispatcher(conn, workers=1)
        entered, release = threading.Event(), threading.Event()
        def running():
            entered.set()
            release.wait(5)
        active = dispatcher.submit(running, 1)
        try:
            assert entered.wait(1)
            executed = []
            pending = dispatcher.submit(executed.append, 1, 'cancelled')
            assert pending.cancel()
            release.set()
            active.result(2)
            dispatcher.close()
            assert not executed
        finally:
            dispatcher.close()
            release.set()


def test_generation_and_disconnect_checks_apply_when_a_queued_worker_starts():
    for stop in (False, True):
        with ThreadPoolExecutor(max_workers=1) as executor:
            entered, release = threading.Event(), threading.Event()
            def occupied():
                entered.set()
                release.wait(5)
            occupied_future = executor.submit(occupied)
            assert entered.wait(1)
            conn = SimpleNamespace(executor=executor, stop_event=threading.Event(), monitor_generation=1)
            dispatcher = TurnDispatcher(conn)
            executed = []
            future = dispatcher.submit(executed.append, 1, 'stale')
            if stop:
                conn.stop_event.set()
            else:
                conn.monitor_generation = 2
            release.set()
            occupied_future.result(2)
            try:
                future.result(2)
            except Exception:
                pass
            assert future.cancelled() and not executed
            dispatcher.close()


def test_callback_failure_does_not_strand_subsequent_turns():
    with ThreadPoolExecutor(max_workers=2) as executor:
        conn = SimpleNamespace(executor=executor, stop_event=threading.Event(), monitor_generation=1)
        dispatcher = TurnDispatcher(conn)
        def failing():
            raise ValueError('isolated provider failure')
        future = dispatcher.submit(failing, 1)
        assert isinstance(future.exception(2), ValueError)
        for _ in range(200):
            assert dispatcher.submit(lambda: 'new turn', 1).result(2) == 'new turn'
        dispatcher.close()


def test_external_executor_shutdown_does_not_resubmit_from_a_cancel_callback():
    executor = ThreadPoolExecutor(max_workers=1)
    release, entered = threading.Event(), threading.Event()
    def occupied():
        entered.set()
        release.wait(5)
    executor.submit(occupied)
    assert entered.wait(1)
    conn = SimpleNamespace(executor=executor, stop_event=threading.Event(), monitor_generation=1)
    dispatcher = TurnDispatcher(conn)
    pending = dispatcher.submit(lambda: None, 1)
    stopped = threading.Event()
    def shutdown():
        executor.shutdown(wait=False, cancel_futures=True)
        stopped.set()
    thread = threading.Thread(target=shutdown, daemon=True)
    thread.start()
    try:
        assert stopped.wait(1), 'shutdown callback tried to submit to the locked executor'
        assert pending.cancelled() and dispatcher.closed
    finally:
        release.set()
        dispatcher.close()
        thread.join(1)
        executor.shutdown(wait=True, cancel_futures=True)
