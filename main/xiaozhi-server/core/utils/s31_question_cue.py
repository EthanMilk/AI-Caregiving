"""Schedule a local acknowledgement independently of reviewed answer audio."""

import asyncio
import json
import re
import time

LINES = ('好，我来说。', '我给你讲讲。', '咱们一起看看。', '嗯，我来解释。', '那我说说这个。')
EXTENDED_LINES = (
    '好，我来说，咱们先从最容易懂的地方讲起。',
    '我给你讲讲，咱们先把最要紧的地方说清楚。',
    '咱们一起看看，先弄懂这里面最关键的一点。',
    '嗯，我来解释，咱们先从最简单的地方说起。',
    '那我说说这个，咱们先看一看这里面的关键。',
)
_TEXT = tuple(re.sub(r'[^\u3400-\u9fff]', '', line) for line in LINES)
_EXTENDED_TEXT = tuple(re.sub(r'[^\u3400-\u9fff]', '', line) for line in EXTENDED_LINES)
# The shortest embedded clip is 780 ms. Leave room for the board's
# a short DAC handoff margin. A plan sent earlier can be revised until play.
_MINIMUM_WINDOW_MS = 815
_MAX_TURN_SECONDS = 6
_PROGRESS = frozenset(('llm_first', 'formal_unit_ready', 'first_unit_allowed',
                       'tts_task_sent', 'cloud_pcm_start', 'first_audio'))


def supported(conn):
    return (getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_question_cue_v2') is True


def timed_supported(conn):
    return (getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_question_cue_v3') is True


def revision_supported(conn):
    return (getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_question_cue_v4') is True


def question_end_supported(conn):
    features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
    return (features.get('s31_question_cue_v5') is True
            and features.get('s31_single_question_cue_v1') is True)


def _receipt(conn, turn, stage, values):
    connection = getattr(getattr(conn, 'diagnostics', None), 'connection_id', None)
    if connection:
        from core.utils.s31_latency_receipts import record as record_latency
        record_latency(connection, turn, int(time.time() * 1000), stage, values)


class _PendingCue:
    def __init__(self, conn, sentence, origin, current, review_snapshot):
        self.conn = conn
        self.sentence = sentence
        self.sample, self.captured, self.turn, self.segment = origin
        self.current = current
        self.scope = review_snapshot
        self.generation = getattr(conn, 'audio_input_generation', 0)
        self.session = conn.session_id
        self.changed = asyncio.Event()
        self.cancelled = False
        self.plan = None
        self.transport = 'PENDING'
        self.stage = 'WAIT_MODEL'
        self.short_window = False

    def eligible(self):
        from core.utils.child_safety import snapshot
        c = self.conn
        return (not self.cancelled and self.current() and self.session == c.session_id
                and not c.client_abort and not c.client_is_speaking
                and getattr(c, 'audio_input_generation', 0) == self.generation
                and getattr(c, 's31_cancelled_question_cue', None) != self.sentence
                and snapshot(c) == self.scope)

    async def publish(self, deadline=None, remaining=None, *, fit_ms=None):
        conn = self.conn
        previous = self.plan
        if previous and ('elapsed_ms' in previous or 'skipped' in previous or
                         deadline is None or 'deadline' not in previous or
                         abs(deadline - previous['deadline']) < 45):
            return
        # A revised deadline can shorten a pending clip or withdraw it.
        # The board ignores revisions after any local PCM has started.
        plan = dict(session=self.session, sentence=self.sentence, sample=self.sample,
                    generation=self.generation, turn=self.turn, segment=self.segment)
        message = dict(type='s31_question_cue', session_id=self.session, sentence_id=self.sentence,
                       speech_end=self.sample)
        if type(fit_ms) is int and 0 < fit_ms <= 6000:
            message['fit_audio_ms'] = fit_ms
        revision = None
        if deadline is not None:
            revision = previous['revision'] + 1 if previous else 1
            plan.update(deadline=deadline, revision=revision)
            message.update(expected_audio_ms=deadline, cue_revision=revision)
        self.plan = conn.s31_last_question_cue = plan
        try:
            await conn.websocket.send(json.dumps(message))
        except Exception as exc:
            if conn.s31_last_question_cue is plan:
                conn.s31_last_question_cue = previous
            self.plan = previous
            self.cancelled = True
            conn.logger.bind(tag=__name__).debug('S31 question cue unavailable: {}', type(exc).__name__)
            return
        _receipt(conn, self.turn, 'cue_plan', dict(
            phase=self.stage, transport=self.transport, expectedMs=deadline,
            remainingMs=remaining, revision=revision,
            issuedMs=max(0, round((time.monotonic() - self.captured) * 1000))))
        conn.logger.bind(tag=__name__).info(
            'S31_QUESTION_CUE_PLAN sentence={} stage={} transport={} remainingMs={} revision={}',
            self.sentence, self.stage, self.transport, remaining, revision)

    async def run(self):
        from core.utils.device_diagnostics import diagnostic
        conn = self.conn
        reason = 'SUPERSEDED'
        try:
            features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
            if question_end_supported(conn):
                if not self.eligible():
                    return
                if not 0 <= time.monotonic() - self.captured < _MAX_TURN_SECONDS:
                    reason = 'EXPIRED'
                    return
                key = (self.session, self.generation, self.sample)
                if getattr(conn, 's31_question_cue_endpoint', None) == key:
                    reason = 'DUPLICATE_ENDPOINT'
                    return
                conn.s31_question_cue_endpoint = key
                self.stage = 'QUESTION_END'
                await self.publish()
                return
            if features.get('s31_question_cue_v5') is True:
                if not self.eligible():
                    return
                if not 0 <= time.monotonic() - self.captured < _MAX_TURN_SECONDS:
                    reason = 'EXPIRED'
                    return
                forecast = diagnostic(conn, 'question_cue_forecast', self.sentence, self.transport)
                if forecast and forecast[0] in ('ANSWER_READY', 'FINISHED'):
                    reason = forecast[0]
                    return
                # A length hint affects the clip choice only. The approved
                # question starts one local cue immediately, independently of TTS.
                self.stage = 'INPUT_APPROVED'
                remaining = forecast[1] if forecast else None
                fit = min(6000, remaining) if (type(remaining) is int
                      and features.get('s31_single_question_cue_v1') is True) else None
                await self.publish(remaining=remaining, fit_ms=fit)
                return
            while self.eligible():
                self.changed.clear()
                age = time.monotonic() - self.captured
                if age < 0 or age >= _MAX_TURN_SECONDS:
                    reason = 'EXPIRED'
                    break
                forecast = diagnostic(conn, 'question_cue_forecast', self.sentence, self.transport)
                if not forecast:
                    reason = 'NO_FORECAST'
                    break
                self.stage, remaining = forecast
                if self.stage in ('ANSWER_READY', 'FINISHED'):
                    reason = 'SHORT_WINDOW' if self.short_window else self.stage
                    break
                # A model can pause after its first token. Use that estimate
                # to stay armed, and commit the board schedule on a real unit.
                if (self.stage not in ('WAIT_MODEL', 'MODEL')
                        and remaining is not None and remaining >= _MINIMUM_WINDOW_MS):
                    deadline = min(7600, round(age * 1000) + remaining)
                    if deadline >= 1700:
                        await self.publish(deadline, remaining)
                elif not self.plan and remaining is not None:
                    self.short_window = True
                try:
                    await asyncio.wait_for(self.changed.wait(), _MAX_TURN_SECONDS - age)
                except asyncio.TimeoutError:
                    reason = 'EXPIRED'
                    break
        finally:
            if self.plan is None:
                if self.cancelled or getattr(conn, 's31_cancelled_question_cue', None) == self.sentence:
                    reason = 'CANCELLED'
                _receipt(conn, self.turn, 'cue_plan', dict(
                    phase=self.stage, transport=self.transport, reason=reason))
            if getattr(conn, 's31_pending_question_cue', None) is self:
                conn.s31_pending_question_cue = None


def arm(conn, sentence, current, review_snapshot):
    if not revision_supported(conn) or review_snapshot is None:
        return
    from core.utils.device_diagnostics import diagnostic
    origin = diagnostic(conn, 'question_cue_origin', sentence)
    loop = getattr(conn, 'loop', None)
    if (origin is None or (question_end_supported(conn) and not origin[3])
            or not loop or not loop.is_running()):
        return
    pending = _PendingCue(conn, sentence, origin, current, review_snapshot)

    def start():
        if not pending.eligible():
            return
        previous = getattr(conn, 's31_pending_question_cue', None)
        if previous:
            if previous.sentence == sentence:
                return
            previous.cancelled = True
            previous.changed.set()
        state = getattr(conn.tts, 'question_cue_transport_state', None)
        if callable(state):
            pending.transport = state()
        conn.s31_pending_question_cue = pending
        loop.create_task(pending.run())

    try:
        loop.call_soon_threadsafe(start)
    except RuntimeError:
        return


def progress(conn, stage, sentence=None):
    pending = getattr(conn, 's31_pending_question_cue', None)
    if pending is None or stage not in _PROGRESS or sentence not in (None, pending.sentence):
        return
    try:
        conn.loop.call_soon_threadsafe(pending.changed.set)
    except RuntimeError:
        return


def transport_changed(conn, state):
    pending = getattr(conn, 's31_pending_question_cue', None)
    if pending is None:
        return

    def update():
        if getattr(conn, 's31_pending_question_cue', None) is pending and pending.transport != state:
            pending.transport = state
            pending.changed.set()

    try:
        conn.loop.call_soon_threadsafe(update)
    except RuntimeError:
        return


def schedule(conn, sentence, current, review_snapshot):
    if not timed_supported(conn) or revision_supported(conn):
        return
    from core.utils.device_diagnostics import diagnostic
    origin = diagnostic(conn, 'question_cue_origin', sentence)
    loop = getattr(conn, 'loop', None)
    if origin is None or loop is None or not loop.is_running():
        return
    sample, captured, turn, segment = origin
    generation = getattr(conn, 'audio_input_generation', 0)
    session = conn.session_id

    async def send():
        from core.utils.child_safety import snapshot
        age_ms = round((time.monotonic() - captured) * 1000)
        if (not current() or session != conn.session_id or conn.client_abort or conn.client_is_speaking
                or getattr(conn, 'audio_input_generation', 0) != generation
                or snapshot(conn) != review_snapshot or not 0 <= age_ms <= 6000
                or getattr(conn, 's31_cancelled_question_cue', None) == sentence):
            return
        prepared = getattr(conn.tts, 'ready_for_reviewed_audio', None)
        if not callable(prepared) or not prepared(sentence):
            return
        remaining = diagnostic(conn, 'question_cue_remaining')
        if remaining is None or age_ms + remaining < 1700:
            return
        previous = getattr(conn, 's31_last_question_cue', None)
        if previous and previous.get('sentence') == sentence:
            return
        cue = dict(sentence=sentence, sample=sample, segment=segment, turn=turn,
                   generation=generation, session=session)
        conn.s31_last_question_cue = cue
        try:
            await conn.websocket.send(json.dumps(dict(type='s31_question_cue', session_id=session,
                                                     sentence_id=sentence, speech_end=sample,
                                                     expected_audio_ms=age_ms + remaining)))
            conn.logger.bind(tag=__name__).info('S31_QUESTION_CUE_AT_REVIEW elapsedMs={} remainingMs={}',
                                               age_ms, remaining)
        except Exception as exc:
            if conn.s31_last_question_cue is cue:
                conn.s31_last_question_cue = previous
            conn.logger.bind(tag=__name__).debug('S31 question cue unavailable: {}', type(exc).__name__)

    try:
        loop.call_soon_threadsafe(lambda: loop.create_task(send()))
    except RuntimeError:
        return


def cancel(conn, sentence):
    if not timed_supported(conn):
        return
    conn.s31_cancelled_question_cue = sentence
    cue = getattr(conn, 's31_last_question_cue', None)
    loop = getattr(conn, 'loop', None)
    pending = getattr(conn, 's31_pending_question_cue', None)
    if pending and pending.sentence == sentence and loop is not None:
        pending.cancelled = True
        try:
            loop.call_soon_threadsafe(pending.changed.set)
        except RuntimeError:
            pass
    if not cue or cue.get('sentence') != sentence or loop is None or not loop.is_running():
        return

    async def send():
        if cue.get('session') != conn.session_id:
            return
        try:
            await conn.websocket.send(json.dumps(dict(type='s31_question_cue_cancel',
                                                     session_id=conn.session_id, sentence_id=sentence)))
        except Exception:
            return

    try:
        loop.call_soon_threadsafe(lambda: loop.create_task(send()))
    except RuntimeError:
        return


def record(conn, message):
    cue = getattr(conn, 's31_last_question_cue', None)
    clip, elapsed, sample = message.get('clip'), message.get('elapsed_ms'), message.get('speech_end')
    if (not cue or cue.get('session') != conn.session_id or cue.get('sentence') != message.get('sentence_id')
            or type(sample) is not int or cue['sample'] != sample or 'elapsed_ms' in cue
            or 'skipped' in cue or not _matches_revision(cue, message)
            or type(clip) is not int or not 0 <= clip < len(LINES)
            or type(elapsed) is not int or not 0 <= elapsed <= 8000):
        return
    cue.update(elapsed_ms=elapsed, clip=clip)
    from core.utils.device_diagnostics import diagnostic
    diagnostic(conn, 'owner_stage', cue['segment'], 'CUE', 'WRITTEN', {'cueMs': elapsed})
    _receipt(conn, cue['turn'], 'cue', {'cueMs': elapsed, 'clip': clip})
    conn.logger.bind(tag=__name__).info('S31_QUESTION_CUE_WRITTEN sentence={} clip={} elapsedMs={}',
                                       cue['sentence'], clip, elapsed)


def _matches_revision(cue, message):
    revision = message.get('cue_revision')
    return (revision is None if 'revision' not in cue else
            type(revision) is int and 1 <= revision <= cue['revision'])


def record_end(conn, message):
    cue = getattr(conn, 's31_last_question_cue', None)
    last, reason, sample = message.get('elapsed_ms'), message.get('reason'), message.get('speech_end')
    if (not cue or cue.get('session') != conn.session_id or cue.get('sentence') != message.get('sentence_id')
            or type(sample) is not int or cue['sample'] != sample or 'end_ms' in cue or 'skipped' in cue
            or not _matches_revision(cue, message) or type(last) is not int or not 0 <= last <= 8000
            or reason not in ('COMPLETE', 'YIELD', 'CANCELLED', 'FAILED', 'SHORT_WINDOW', 'ANSWER_READY', 'EXPIRED')):
        return
    ready = message.get('answer_ready_ms')
    metrics = {'reason': reason}
    if type(ready) is int and 0 <= ready <= 8000:
        metrics['answerReadyMs'] = ready
    if 'elapsed_ms' not in cue and message.get('clip') == -1 and 'revision' in cue:
        cue['skipped'] = reason
        _receipt(conn, cue['turn'], 'cue_skip', {**metrics, 'decisionMs': last})
        return
    if ('elapsed_ms' not in cue or cue.get('clip') != message.get('clip') or last < cue['elapsed_ms']):
        return
    cue['end_ms'] = last
    _receipt(conn, cue['turn'], 'cue_end', {**metrics, 'cueEndMs': last, 'clip': cue['clip']})
    conn.logger.bind(tag=__name__).info('S31_QUESTION_CUE_END sentence={} clip={} elapsedMs={} reason={}',
                                       cue['sentence'], cue['clip'], last, reason)


def matches_playback_echo(conn, timing, result):
    cue = getattr(conn, 's31_last_question_cue', None)
    if (not cue or 'clip' not in cue or cue.get('session') != conn.session_id
            or not isinstance(timing, dict)):
        return False
    first, last = timing.get('vad_first_window_end'), timing.get('vad_end_sample')
    if type(first) is not int or type(last) is not int:
        return False
    start = cue['elapsed_ms'] * 16
    first_offset = (first - cue['sample']) & 0xffffffff
    last_offset = (last - cue['sample']) & 0xffffffff
    finish = cue.get('end_ms', cue['elapsed_ms'] + 3200) * 16
    if not max(0, start - 1280) <= first_offset <= last_offset <= finish + 4000:
        return False
    text = result.get('content', '') if isinstance(result, dict) else result
    if not isinstance(text, str):
        return False
    words = re.sub(r'[^\u3400-\u9fff]', '', text)
    return words == _TEXT[cue['clip']] or (len(words) >= 4 and words in _EXTENDED_TEXT[cue['clip']])
