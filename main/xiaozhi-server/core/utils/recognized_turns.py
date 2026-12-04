"""Keep acoustic decoding independent of bounded, cancellable business I/O."""
import asyncio
import json
import math
import re
import time
from collections import deque

from core.utils.recognition_dispatcher import recognition_pressure
from core.utils.device_diagnostics import diagnostic
from core.utils.audio_input import dialogue_input_current


def priority_control(text):
    # Queue admission runs inside the event loop, including its first use.
    # Parse the shared rules directly: importing a device/abort handler here
    # can initialize MCP logging/configuration with a nested asyncio.run().
    from core.utils.speech_intents import pause_command, standby_command
    try:
        value = json.loads(text) if text.lstrip().startswith('{') else text
        value = value.get('content', '') if isinstance(value, dict) else value
    except (ValueError, AttributeError):
        return False
    if not isinstance(value, str):
        return False
    first_clause = re.split(r'[，,。！？!?]', value, maxsplit=1)[0]
    return (pause_command(value, early=True) or standby_command(value)
            or pause_command(first_clause, early=True))


PRIOR_OUTPUT_WAIT_SECONDS = 30


def route_exit(conn, timing, reason):
    if isinstance(timing, dict):
        diagnostic(conn, 'owner_stage', timing.get('asr_segment'), 'EXIT', reason)


class RecognizedTurnDispatcher:
    def __init__(self, conn, max_pending=4, max_wait=8, timeout=15, clock=None, review_timeout=35):
        self.conn = conn
        self.pending = deque()
        self.max_pending, self.max_wait, self.timeout = max_pending, max_wait, timeout
        self.clock = clock or time.monotonic
        self.review_timeout = max(timeout, min(35, review_timeout))
        self.epoch = 0
        self.task = self.active = None

    def clear_pending(self):
        for *_, timing in self.pending:
            route_exit(self.conn, timing, 'SUPERSEDED')
        self.pending.clear()

    def discard(self, external=False, protected=None):
        # startToChat itself stops the old playback. That must not cancel its
        # own newly accepted request or discard other complete user sentences.
        if external and self.active is asyncio.current_task():
            return
        self.epoch += 1
        self.clear_pending()
        if self.active is not None and self.active not in (asyncio.current_task(), protected):
            self.active.cancel()

    def submit(self, text, router, policy=None, timing=None, *, input_generation=None):
        generation = getattr(self.conn, 'audio_input_generation', 0) if input_generation is None else input_generation
        if not dialogue_input_current(self.conn, generation) or not isinstance(text, str) or len(text) > 8192:
            return False
        if priority_control(text):
            self.discard()
        if len(self.pending) >= self.max_pending:
            route_exit(self.conn, timing, 'QUEUE_FULL')
            recognition_pressure(self.conn, 'routingQueueRejected')
            return False
        self.pending.append((text, router, policy, self.epoch, generation, self.clock(), timing))
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self._run())
        return True

    async def _await_route(self):
        task = self.active
        started = time.monotonic()
        try:
            done, _ = await asyncio.wait({task}, timeout=self.timeout)
            if not done:
                deadline = getattr(task, '_xiaozhi_safety_deadline', None)
                finished = getattr(task, '_xiaozhi_safety_finished', None)
                if (type(deadline) in (int, float) and math.isfinite(deadline)
                        and deadline > time.monotonic()):
                    # Only an actual in-flight semantic review may extend the usual route budget.
                    # Keep a whole-route ceiling and time for its confirmed LCD update.
                    overall = min(self.review_timeout, deadline - started + 2)
                    remaining = max(0, overall - (time.monotonic() - started))
                    done, _ = await asyncio.wait({task}, timeout=remaining)
                elif type(finished) in (int, float) and math.isfinite(finished) and finished >= started:
                    overall = min(self.review_timeout, max(self.timeout, finished - started + 2))
                    remaining = max(0, overall - (time.monotonic() - started))
                    done, _ = await asyncio.wait({task}, timeout=remaining)
            if not done:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                raise asyncio.TimeoutError()
            await task
        except BaseException:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            raise

    async def _run(self):
        try:
            while self.pending and not self.conn.stop_event.is_set():
                text, router, policy, epoch, generation, queued_at, timing = self.pending.popleft()
                if epoch != self.epoch or not dialogue_input_current(self.conn, generation):
                    route_exit(self.conn, timing, 'SUPERSEDED')
                    continue
                if self.clock() - queued_at > self.max_wait:
                    route_exit(self.conn, timing, 'QUEUE_EXPIRED')
                    recognition_pressure(self.conn, 'routingQueueExpired')
                    continue
                if timing is not None and not priority_control(text):
                    from core.utils.playback_pause import let_prior_output_finish
                    self.active = asyncio.create_task(let_prior_output_finish(self.conn, timing))
                    try:
                        if not await asyncio.wait_for(self.active, PRIOR_OUTPUT_WAIT_SECONDS):
                            route_exit(self.conn, timing, 'PRIOR_OUTPUT')
                            continue
                    except asyncio.TimeoutError:
                        route_exit(self.conn, timing, 'PRIOR_OUTPUT')
                        recognition_pressure(self.conn, 'routingTimeouts')
                        continue
                    except asyncio.CancelledError:
                        route_exit(self.conn, timing, 'SUPERSEDED')
                        if epoch == self.epoch:
                            raise
                        continue
                    finally:
                        self.active = None

                async def route():
                    if epoch != self.epoch or not dialogue_input_current(self.conn, generation):
                        route_exit(self.conn, timing, "SUPERSEDED")
                        return
                    if timing is not None:
                        diagnostic(self.conn, 'accept_asr', timing)
                    await router(self.conn, text, **({'monitor_policy': policy} if policy is not None else {}))
                self.active = asyncio.create_task(route())
                try:
                    await self._await_route()
                except asyncio.CancelledError:
                    route_exit(self.conn, timing, 'SUPERSEDED')
                    if epoch == self.epoch:
                        raise
                    # An explicit stop/capture boundary cancelled only the old
                    # business request. Keep the worker for the next valid turn.
                except asyncio.TimeoutError:
                    route_exit(self.conn, timing, 'ROUTE_ERROR')
                    recognition_pressure(self.conn, 'routingTimeouts')
                except Exception as error:
                    route_exit(self.conn, timing, 'ROUTE_ERROR')
                    self.conn.logger.bind(tag=__name__).warning('Speech routing failed: {}', type(error).__name__)
                finally:
                    self.active = None
        finally:
            self.clear_pending()


async def submit_recognized_turn(conn, text, router, policy=None, timing=None, *, input_generation=None):
    if not dialogue_input_current(conn, input_generation):
        return False
    if not hasattr(conn, 'recognized_turn_dispatcher'):
        if timing is not None:
            diagnostic(conn, 'accept_asr', timing)
        await router(conn, text, **({'monitor_policy': policy} if policy is not None else {}))
        return True
    if conn.recognized_turn_dispatcher is None:
        conn.recognized_turn_dispatcher = RecognizedTurnDispatcher(conn)
    return conn.recognized_turn_dispatcher.submit(text, router, policy, timing, input_generation=input_generation)
