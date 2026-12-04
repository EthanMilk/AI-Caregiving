"""Bound obsolete monitor work even when every model thread is waiting on I/O."""
from concurrent.futures import Future
import threading


class TurnDispatcher:
    """At most five workers and one latest pending turn per connection.

    Merely cancelling an executor Future leaves its work item in SimpleQueue
    until a worker becomes available. Coalesce before executor submission instead.
    Running calls retain their existing epoch checks and transport cancellation.
    """

    def __init__(self, conn, workers=5):
        self.conn = conn
        self.executor = conn.executor
        self.limit = workers
        self.lock = threading.RLock()
        self.workers = set()
        self.pending = None
        self.closed = False

    def submit(self, callback, generation, *args):
        result = Future()
        with self.lock:
            if self.closed or self.conn.stop_event.is_set():
                result.cancel()
                return result
            previous = self.pending
            self.pending = (result, callback, generation, args)
            if previous is not None:
                previous[0].cancel()
            self._start_worker()
        return result

    def _start_worker(self):
        # Called with lock held. A worker cannot take its first job until it
        # has been added, including an immediately finishing/cancelled worker.
        if self.closed or self.pending is None or len(self.workers) >= self.limit:
            return
        try:
            worker = self.executor.submit(self._run)
        except RuntimeError:
            self.pending[0].cancel()
            self.pending = None
            return
        self.workers.add(worker)
        worker.add_done_callback(self._finished)

    def _finished(self, worker):
        with self.lock:
            self.workers.discard(worker)
            if worker.cancelled():
                # Executor.shutdown(cancel_futures=True) runs callbacks while
                # holding its own lock. Never submit a replacement from that
                # callback: doing so deadlocks shutdown on the same lock.
                self.close()
                return
            # A submit can race with the last worker returning after finding
            # an empty slot; make sure the newly pending turn is not stranded.
            self._start_worker()

    def _run(self):
        while True:
            with self.lock:
                job, self.pending = self.pending, None
                if job is None:
                    return
                future, callback, generation, args = job
                if (self.closed or self.conn.stop_event.is_set()
                        or generation != getattr(self.conn, 'monitor_generation', 0)):
                    future.cancel()
                    continue
                if not future.set_running_or_notify_cancel():
                    continue
            try:
                value = callback(*args)
            except BaseException as error:
                future.set_exception(error)
            else:
                future.set_result(value)

    def close(self):
        with self.lock:
            self.closed = True
            if self.pending is not None:
                self.pending[0].cancel()
                self.pending = None
            for worker in list(self.workers):
                worker.cancel()


def submit_monitor_turn(conn, callback, policy, generation):
    dispatcher = getattr(conn, 'monitor_turn_dispatcher', None)
    if dispatcher is None:
        dispatcher = conn.monitor_turn_dispatcher = TurnDispatcher(conn)
    return dispatcher.submit(callback, generation, conn, policy, generation)
