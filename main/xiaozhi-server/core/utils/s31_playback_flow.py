"""Pace reviewed S31 audio against bounded board and in-flight queues."""
import asyncio
from collections import deque
import time


REPORT_MAX_AGE = .75
MAX_LEAD_MS = 280
BASE_LEAD_MS = 150
TRACE_GAP_MS = 70
STOCK_REPORT_MAX_AGE = .30
# Rebuild reserve after the first audible packet. The initial packet still
# bypasses all steady-state pacing and feedback.
RESERVE_BASE_MS = 650
RESERVE_MAX_MS = 1160
REFILL_MARGIN_MS = 85
RESERVE_DECAY_MS_PER_SECOND = 12
EXTRA_FLIGHT_MS = 110
MAX_IN_FLIGHT_MS = 850
# The sixty-packet Opus queue and the bounded PCM/DMA queues are separate.
MAX_DECODER_PENDING_MS = 1200
TRANSPORT_RECOVERY_SECONDS = 5.0
BURST_MS = 60
REFILL_RATE = 1.6
DRAIN_RATE = .90
CATCHUP_MS = 20
# Keep the host uptime scale for correlation with the WSS relay logs.
CLOCK_OFFSET = time.monotonic() - time.perf_counter()


def playback_clock():
    return time.perf_counter() + CLOCK_OFFSET


def eligible(conn):
    features = getattr(conn, "welcome_msg", {}).get("features", {})
    return (getattr(conn, "voice_frame_ms", 60) == 20
            and features.get("s31_named_wake_cut_v1") is True)


def current(conn, sentence):
    flow = getattr(conn, "s31_playback_flow", None)
    return flow if flow is not None and flow.sentence == sentence else None


def create(conn, sentence):
    features = conn.welcome_msg.get("features", {})
    if features.get("s31_playback_flow_v2") is True and len(sentence) == 32:
        try:
            wire = bytes.fromhex(sentence)
        except ValueError:
            wire = b""
        if wire.hex() == sentence:
            previous = getattr(conn, "s31_playback_flow", None)
            reserve = 0.0
            if isinstance(previous, S31DualWatermark) and previous.last_report is not None:
                age = max(0.0, playback_clock() - previous.last_report)
                reserve = max(0.0, previous.extra_stock_ms - RESERVE_DECAY_MS_PER_SECOND * age)
            return S31DualWatermark(sentence, conn.logger, wire, reserve)
    return S31PlaybackFlow(sentence, conn.logger)


class S31PlaybackFlow:
    indexed = False

    def __init__(self, sentence, logger):
        self.sentence = sentence
        self.logger = logger
        self.sent_ms = 0
        self.sent_frames = 0
        self.received_frames = 0
        self.board_generation = None
        self.depth_ms = 0.0
        self.depth_at = playback_clock()
        self.last_write = None
        self.jitter_ms = 0.0
        self.last_report = None
        self.batch = deque(maxlen=3)
        self.schedule = (0, 0, 0)
        self.trace = deque(maxlen=12)
        self.last_fault = None

    def target_ms(self, now):
        if self.last_report is not None and now - self.last_report > REPORT_MAX_AGE:
            return BASE_LEAD_MS
        return min(MAX_LEAD_MS, BASE_LEAD_MS + self.jitter_ms)

    def lead_ms(self, now):
        return max(0.0, self.depth_ms - (now - self.depth_at) * 1000)

    async def wait(self, duration, queued_at, queued_items):
        started = playback_clock()
        planned = started
        while self.sent_frames:
            now = playback_clock()
            spare_ms = max(0.0, self.lead_ms(now) + duration - self.target_ms(now))
            burst_delay = max(0.0, self.batch[0] + .010 - now) if len(self.batch) == 3 else 0.0
            delay = max(spare_ms / 1000, burst_delay)
            if delay < .001:
                break
            planned = now + delay
            await asyncio.sleep(delay)
        ready = playback_clock()
        self.schedule = (round(max(0, ready - queued_at) * 1000),
                         round(max(0, ready - planned) * 1000), queued_items)

    def sent(self, duration, entered, started, done):
        previous = self.last_write
        self.last_write = started
        self.sent_frames += 1
        self.sent_ms += duration
        self.depth_ms = self.lead_ms(done) + duration
        self.depth_at = done
        self.batch.append(done)
        queued, late, queued_items = self.schedule
        self.schedule = (0, 0, 0)
        gap = 0 if previous is None else round((started - previous) * 1000)
        gate = round((started - entered) * 1000)
        send = round((done - started) * 1000)
        self.trace.append((self.sent_frames, gap, gate, send, queued, late, queued_items))
        if gap >= TRACE_GAP_MS or gate >= 35 or send >= 35 or late >= 35:
            self.logger.bind(tag=__name__).info(
                "S31_SEND_GAP sentence={} frame={} gapMs={} gateMs={} wsMs={} "
                "queueAgeMs={} scheduleLateMs={} queued={} leadMs={} targetMs={} tickMs={}",
                self.sentence, self.sent_frames, gap, gate, send, queued, late, queued_items,
                round(self.depth_ms), round(self.target_ms(done)), round(started * 1000))

    def feedback(self, message, *, log_report=True):
        keys = ("generation", "rx_frames", "rx_ms", "queued_ms", "rx_gap_ms", "rx_gap_frame",
                "write_gap_ms", "write_gap_frame", "dropped", "write_failed", "echo_votes", "headroom")
        values = [message.get(key) for key in keys]
        if any(type(value) is not int or not 0 <= value <= 0xffffffff for value in values):
            return False
        (generation, frames, rx_ms, queued, rx_gap, rx_gap_frame, write_gap, write_gap_frame,
         dropped, write_failed, echo_votes, headroom) = values
        if (not self.sent_frames or not self.received_frames <= frames <= self.sent_frames
                or not 5 * frames <= rx_ms <= min(self.sent_ms, 120 * frames)
                or queued > min(rx_ms, 1800) or max(rx_gap_frame, write_gap_frame) > frames
                or (self.board_generation is not None and generation != self.board_generation)):
            return False
        now = playback_clock()
        self.board_generation = generation
        self.received_frames = frames
        self.last_report = now
        self.depth_ms = queued + max(0, self.sent_ms - rx_ms)
        self.depth_at = now
        observed = min(MAX_LEAD_MS - BASE_LEAD_MS, max(0, rx_gap - 40))
        if write_gap >= TRACE_GAP_MS and not queued:
            observed = max(observed, 60)
        self.jitter_ms = max(observed, self.jitter_ms * .90)
        fault = (dropped, write_failed)
        final = message.get("finished") is True
        if log_report and (final or rx_gap >= TRACE_GAP_MS or write_gap >= TRACE_GAP_MS
                           or (any(fault) and fault != self.last_fault)):
            self.logger.bind(tag=__name__).info(
                "S31_BOARD_FLOW sentence={} gen={} rx={} queuedMs={} rxGapMs={} rxGapFrame={} "
                "writeGapMs={} writeGapFrame={} dropped={} writeFailed={} rawNear={} headroom={} "
                "finished={} targetMs={} sender={}",
                self.sentence, generation, frames, queued, rx_gap, rx_gap_frame, write_gap,
                write_gap_frame, dropped, write_failed, echo_votes, headroom, final,
                round(self.target_ms(now)),
                [row for row in self.trace if row[0] in (rx_gap_frame, write_gap_frame)])
        if final and echo_votes:
            echo_fields = ("echo_sample", "echo_match_q10", "echo_mic_power",
                           "echo_ref_power", "echo_residual_power")
            echo = [message.get(key) for key in echo_fields]
            if all(type(value) is int and 0 <= value <= 0xffffffff for value in echo):
                self.logger.bind(tag=__name__).info(
                    "S31_ECHO_EVIDENCE sentence={} sample={} matchQ10={} micPower={} refPower={} residualPower={}",
                    self.sentence, *echo)
        self.last_fault = fault
        return True


class S31DualWatermark(S31PlaybackFlow):
    indexed = True

    def __init__(self, sentence, logger, wire, reserve):
        super().__init__(sentence, logger)
        self.wake_capture = []
        self.wire = wire
        self.changed = asyncio.Event()
        self.submitted = deque(maxlen=256)
        self.pending_duration = 0
        self.pending_report = None
        self.report_id = 0
        self.board_tick = None
        self.board_elapsed = 0
        self.board_origin = None
        self.stock_at = None
        self.next_packet_at = self.depth_at
        self.received_ms = 0
        self.playable_ms = 0.0
        self.decode_ms = 0
        self.extra_stock_ms = reserve
        self.refilling = True
        self.tokens = float(BURST_MS)
        self.token_at = self.depth_at
        self.rate = REFILL_RATE

    @property
    def in_flight_ms(self):
        return self.sent_ms - self.received_ms

    @property
    def decoder_pending_ms(self):
        return self.decode_ms + self.in_flight_ms

    @property
    def high_ms(self):
        return min(RESERVE_MAX_MS, RESERVE_BASE_MS + self.extra_stock_ms)

    def target_ms(self, now):
        return self.high_ms

    def envelope(self, duration, payload):
        self.pending_duration = duration
        index = (self.sent_frames + 1).to_bytes(4, "big")
        return b"XQ" + bytes([duration]) + self.wire + index + payload

    def _accrue(self, now):
        self.tokens = min(BURST_MS, self.tokens + (now - self.token_at) * self.rate * 1000)
        self.token_at = now

    def _delay(self, now, duration):
        self._accrue(now)
        age = None if self.stock_at is None else max(0.0, now - self.stock_at)
        high = self.high_ms
        fresh = age is not None and age < STOCK_REPORT_MAX_AGE
        stock = max(0.0, self.playable_ms + self.decode_ms - (age or 0.0) * 1000)
        ahead = stock + self.in_flight_ms
        if fresh:
            if stock <= high - REFILL_MARGIN_MS:
                self.refilling = True
            elif stock >= high:
                self.refilling = False

        # Build the initial reserve after the first packet. A stale report
        # cannot authorize accelerated refill after that reserve was sent.
        can_refill = fresh or (age is None and self.sent_ms < RESERVE_BASE_MS)
        self.rate = 1.0
        if can_refill and self.refilling and ahead < high + EXTRA_FLIGHT_MS:
            self.rate = REFILL_RATE
        elif fresh and stock >= high:
            self.rate = DRAIN_RATE
        token_wait = max(0.0, min(duration, BURST_MS) - self.tokens) / (self.rate * 1000)
        return max(self.next_packet_at - now, token_wait)

    async def wait(self, duration, queued_at, queued_items):
        planned = playback_clock()
        credit_began = None
        credit_deadline = None
        received_at_block = self.received_frames
        pending_at_block = self.decoder_pending_ms
        while self.sent_frames:
            now = playback_clock()
            # A socket write confirms submission. Only a board receipt
            # releases the conservative Opus credit. PCM never occupies it.
            pending = self.decoder_pending_ms
            if self.in_flight_ms + duration > MAX_IN_FLIGHT_MS or pending + duration > MAX_DECODER_PENDING_MS:
                if credit_began is None:
                    credit_began = now
                if (credit_deadline is None or received_at_block != self.received_frames
                        or pending < pending_at_block):
                    credit_deadline = now + TRANSPORT_RECOVERY_SECONDS
                    received_at_block = self.received_frames
                    pending_at_block = pending
                delay = credit_deadline - now
                if delay <= 0:
                    raise TimeoutError("S31 audio receive receipts stopped advancing")
            else:
                credit_deadline = None
                delay = self._delay(now, duration)
                if delay < .001:
                    break
            self.changed.clear()
            planned = now + delay
            try:
                await asyncio.wait_for(self.changed.wait(), delay)
            except asyncio.TimeoutError:
                pass
        ready = playback_clock()
        if credit_began is not None and ready - credit_began >= TRACE_GAP_MS / 1000:
            self.logger.bind(tag=__name__).info(
                "S31_SEND_CREDIT sentence={} frame={} waitMs={} ack={} pendingMs={} inFlightMs={}",
                self.sentence, self.sent_frames + 1, round((ready - credit_began) * 1000),
                self.received_frames, self.decoder_pending_ms, self.in_flight_ms)
        self.schedule = (round(max(0, ready - queued_at) * 1000),
                         round(max(0, ready - planned) * 1000), queued_items)

    def sent(self, duration, entered, started, done):
        self._accrue(done)
        self.tokens -= duration
        # A late wakeup shifts this schedule by at most one catch-up frame.
        # Refill can rebuild the reserve without dumping a long overdue burst.
        interval = duration / (self.rate * 1000)
        earliest = started if not self.sent_frames else started - CATCHUP_MS / 1000
        self.next_packet_at = max(self.next_packet_at, earliest) + interval
        super().sent(duration, entered, started, done)
        self.submitted.append(self.sent_ms)
        self.pending_duration = 0
        pending, self.pending_report = self.pending_report, None
        if pending is not None:
            self.feedback(pending)

    def feedback(self, message):
        keys = ("report_id", "board_ms", "rx_frames", "rx_ms", "pcm_samples", "dma_samples", "decode_ms")
        values = [message.get(key) for key in keys]
        if any(type(value) is not int or not 0 <= value <= 0xffffffff for value in values):
            return
        report, tick, frames, rx_ms, pcm, dma, decode = values
        if (report <= self.report_id or not self.received_frames <= frames or not frames
                or decode > min(1320, rx_ms) or pcm > 5760 or dma > 1200
                or pcm + dma > (rx_ms - decode + 20) * 16):
            return
        delta = 0 if self.board_tick is None else (tick - self.board_tick) & 0xffffffff
        if self.board_tick is not None and not 0 < delta < 0x80000000:
            return
        if frames > self.sent_frames:
            # The board can receive the one write before websocket.send
            # returns. Credit it only when that send has completed.
            if (frames == self.sent_frames + 1 and self.pending_duration
                    and rx_ms == self.sent_ms + self.pending_duration
                    and (self.pending_report is None or report > self.pending_report["report_id"])):
                self.pending_report = message
            return
        offset = self.sent_frames - frames
        if offset >= len(self.submitted) or rx_ms != self.submitted[-1 - offset]:
            return

        previous_arrival = self.last_report
        previous_fault = self.last_fault
        if not super().feedback(message, log_report=False):
            return
        now = self.last_report
        first = self.report_id == 0
        self.report_id, self.board_tick = report, tick
        self.board_elapsed += delta
        board_seconds = self.board_elapsed / 1000
        offset = now - board_seconds
        self.board_origin = offset if first else min(self.board_origin, offset)
        self.stock_at = self.board_origin + board_seconds
        self.record_wake_capture(message, now)
        self.received_ms = rx_ms
        self.playable_ms = (pcm + dma) / 16
        self.decode_ms = decode
        stock = self.playable_ms + decode
        report_age = round(max(0.0, now - self.stock_at) * 1000)
        board_send = message.get('board_send_ms')
        report_queue = ((board_send - tick) & 0xffffffff) if type(board_send) is int else None
        if report_queue is not None and report_queue > 2000:
            report_queue = None
        final = message.get("finished") is True
        if not final:
            if previous_arrival is not None:
                elapsed = now - previous_arrival
                self.extra_stock_ms = max(0.0, self.extra_stock_ms - RESERVE_DECAY_MS_PER_SECOND * elapsed)
            # An old stock snapshot cannot grant refill credit. Its measured
            # receive/write gaps still warn that the current reserve is small.
            stalled = (message["write_gap_ms"] >= TRACE_GAP_MS and message["rx_gap_ms"] >= TRACE_GAP_MS)
            if stock <= self.high_ms - REFILL_MARGIN_MS or stalled:
                pressure = max(0, message["rx_gap_ms"] - 55)
                if message["write_gap_ms"] >= TRACE_GAP_MS and self.playable_ms <= 20 and decode < 60:
                    pressure = max(60, pressure)
                self.extra_stock_ms = min(RESERVE_MAX_MS - RESERVE_BASE_MS, max(self.extra_stock_ms, pressure))
            if report_age > 250:
                guard = min(RESERVE_MAX_MS, report_age + REFILL_MARGIN_MS)
                self.extra_stock_ms = max(self.extra_stock_ms, guard - RESERVE_BASE_MS)
        rx_gap, write_gap = message["rx_gap_ms"], message["write_gap_ms"]
        if (report <= 3 or final or rx_gap >= 125 or write_gap >= TRACE_GAP_MS or report_age >= 600
                or (any(self.last_fault) and self.last_fault != previous_fault)):
            self.logger.bind(tag=__name__).info(
                "S31_DUAL_FLOW sentence={} gen={} report={} rx={} pcmMs={} dmaMs={} playableMs={} "
                "decodeMs={} inFlightMs={} lowMs={} highMs={} reportAgeMs={} rxGapMs={} "
                "rxGapFrame={} writeGapMs={} writeGapFrame={} dropped={} writeFailed={} headroom={} "
                "finished={} decoderPendingMs={} boardQueueMs={} receiptTickMs={}",
                self.sentence, self.board_generation, report, frames, round(pcm / 16, 1),
                round(dma / 16, 1), round(self.playable_ms, 1), decode, self.in_flight_ms,
                round(self.high_ms - REFILL_MARGIN_MS), round(self.high_ms),
                report_age, rx_gap, message["rx_gap_frame"],
                write_gap, message["write_gap_frame"], *self.last_fault, message["headroom"], final,
                self.decoder_pending_ms, report_queue, round(now * 1000))
        self.changed.set()

    def record_wake_capture(self, message, received):
        evidence = message.get('wake_capture')
        if not isinstance(evidence, dict):
            return
        numbers = {}
        for key in ('mic', 'afe', 'kws_feed'):
            values = evidence.get(key)
            if (isinstance(values, list) and len(values) == 3
                    and all(type(value) is int and 0 <= value <= 0xffffffff for value in values)
                    and values[2] <= 32768 and ((values[1] - values[0]) & 0xffffffff) <= 2000):
                numbers[key] = values
        for key in ('sample_end', 'decision_ms', 'decision_sample', 'kws_samples', 'kws_gap_ms', 'kws_resets'):
            value = evidence.get(key)
            if type(value) is int and 0 <= value <= 0xffffffff:
                numbers[key] = value
        enabled = evidence.get('detector_running')
        if type(enabled) is bool:
            numbers['detector_running'] = enabled
        decision = evidence.get('decision')
        if decision in ('LOCAL_MATCH', 'LOCAL_ACCEPTED', 'LOCAL_NO_PLAYBACK',
                        'PEER_ACCEPTED', 'PEER_INACTIVE', 'PEER_EXPIRED', 'PEER_SCOPE',
                        'PEER_DUPLICATE', 'PEER_NO_PLAYBACK'):
            numbers['decision'] = decision
        if numbers:
            numbers.update(board_ms=message['board_ms'], receive_mono_ms=round(received * 1000))
            self.wake_capture.append(numbers)
        if self.wake_capture and (len(self.wake_capture) >= 8 or 'decision' in numbers
                                  or message.get('finished') is True):
            self.logger.bind(tag=__name__).info(
                'S31_WAKE_CAPTURE sentence={} generation={} windows={}',
                self.sentence, self.board_generation, self.wake_capture)
            self.wake_capture.clear()
