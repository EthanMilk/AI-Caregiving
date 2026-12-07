import json
import uuid
import asyncio
import time
from core.utils.device_diagnostics import diagnostic
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler
TAG = __name__
ABORT_SEND_TIMEOUT = 2.0


def _track_cancel_task(conn, coroutine):
    pending = getattr(conn, 'response_cancel_tasks', None)
    if pending is None:
        pending = conn.response_cancel_tasks = set()
    task = asyncio.create_task(coroutine)
    pending.add(task)
    def finished(done):
        pending.discard(done)
        if not done.cancelled():
            done.exception()
    task.add_done_callback(finished)
    return task


async def handleAbortMessage(conn: "ConnectionHandler", *, preserve_input=False, probe_fault=None,
                             first_answer_timeout=None):
    phase = getattr(conn, 'dialogue_input_phase', None)
    if phase == 'idle':
        return  # A stale output stop cannot restore listening after device standby.
    if phase == 'closing':
        # Aborting the farewell completes the already accepted end of chat.
        # A late playback abort may never reset the terminal close flag.
        await conn.close()
        return
    from core.handle.petHandle import cancel_game
    notice = None
    if first_answer_timeout is not None:
        if (conn.sentence_id != first_answer_timeout or conn.client_abort
                or diagnostic(conn, 'pending_first_audio_deadline', first_answer_timeout) is None):
            return
        from core.handle.sendAudioHandle import display_message
        from core.utils.s31_question_cue import cancel as cancel_question_cue

        cancel_question_cue(conn, first_answer_timeout)
        notice = display_message(conn, '首答准备超时，请重新提问。', first_answer_timeout)
    cancel_game(conn)
    routing = getattr(conn, 'recognized_turn_dispatcher', None)
    if routing is not None and not preserve_input:
        routing.discard(external=True)
    diagnostic(conn, "finish", "FIRST_ANSWER_TIMEOUT" if notice else "INTERRUPTED",
               getattr(conn, "sentence_id", None))
    conn.logger.bind(tag=TAG).info("Abort message received")
    # 设置成打断状态，会自动打断llm、tts任务
    conn.close_after_chat = False
    conn.client_abort = True
    if probe_fault is None and not notice:
        conn.monitor_interruption_pending = True
    elif probe_fault is not None:
        conn.logger.bind(tag=TAG).info('Playback probe fault: {} oldSentence={}', probe_fault, conn.sentence_id)
    # Invalidate in-flight generators permanently, even after the next turn
    # clears client_abort. Old TTS workers must never resume into that turn.
    conn.monitor_generation = getattr(conn, "monitor_generation", 0) + 1
    conn.education_generation = getattr(conn, "education_generation", 0) + 1
    from core.utils.child_safety import cancel_pending_reviews
    cancel_pending_reviews(conn, stale_only=preserve_input)
    conn.reading_delivery = None
    if getattr(conn, "education_mode", None):
        conn.education_interrupted = True
    old_sentence_id = getattr(conn, "sentence_id", None)
    was_speaking = bool(getattr(conn, 'client_is_speaking', False))
    from core.utils.monitor_delivery import monitor_interrupted
    monitor_interrupted(conn, old_sentence_id)
    conn.sentence_id = uuid.uuid4().hex
    from core.utils.playback_pause import invalidate
    invalidate(conn, old_sentence_id)
    aborted_sentence_id = conn.sentence_id
    from core.utils.pet_reminder_receipts import prepare_reminder_abort, reminder_abort_sent
    reminder_delivery = prepare_reminder_abort(conn, old_sentence_id, aborted_sentence_id)
    # A final ASR result can arrive after its speculative stop has already
    # changed sentence_id. Associate only that exact old reply with this
    # abort, rather than trusting a global client_abort flag from any turn.
    conn.playback_abort_boundary = (old_sentence_id, aborted_sentence_id)
    aborted_generation = conn.monitor_generation
    detach = getattr(getattr(conn, "llm", None), "detach_response", None)
    old_stream = detach(conn.session_id) if callable(detach) else None
    detach_tts = getattr(getattr(conn, "tts", None), "detach_response", None)
    old_synthesis = detach_tts(old_sentence_id) if callable(detach_tts) else None
    conn.clear_queues()
    if old_stream is not None:
        async def cancel_model():
            try:
                await asyncio.to_thread(old_stream.close)
            except Exception:
                pass  # Interruption is expected; the old epoch is already invalid.
        conn.model_cancel_task = _track_cancel_task(conn, cancel_model())
    if old_synthesis is not None:
        async def cancel_synthesis():
            started = time.perf_counter()
            try:
                await asyncio.to_thread(old_synthesis.close)
                conn.logger.bind(tag=TAG).info(f"旧语音合成连接已关闭: {(time.perf_counter() - started) * 1000:.0f}ms")
            except Exception:
                pass
        conn.tts_cancel_task = _track_cancel_task(conn, cancel_synthesis())
    # 打断客户端说话状态
    from core.utils.playback_receipts import register_stop
    receipt = register_stop(conn, old_sentence_id, was_speaking)

    async def stop_playback():
        if notice is not None:
            await conn.websocket.send(json.dumps(notice))
        await conn.websocket.send(json.dumps(
            {"type": "tts", "state": "stop", "reason": "interrupted", "session_id": conn.session_id, **receipt}))

    try:
        await asyncio.wait_for(stop_playback(), timeout=ABORT_SEND_TIMEOUT)
    except Exception:
        # A half-open socket can block STOP itself, not just subsequent RPCs.
        # Do not accept more commands on a transport that cannot stop playback.
        conn.diagnostic_close_reason = 'CONNECTION_LOST'
        close = getattr(conn, 'close', None)
        if callable(close):
            try:
                await close()
            except Exception as error:
                conn.logger.bind(tag=TAG).warning('Abort cleanup failed: {}', type(error).__name__)
        raise
    if (conn.sentence_id == aborted_sentence_id and conn.monitor_generation == aborted_generation
            and conn.client_abort):
        conn.clearSpeakStatus()
        conn.playback_stopped_at = time.monotonic()
    reminder_abort_sent(conn, reminder_delivery)
    conn.logger.bind(tag=TAG).info("Abort message received-end")
    # Operator-armed evidence distinguishes a sent interrupt from natural TTS
    # completion. This contains no transcript and cannot trigger an action.
    from core.utils.learning_trace import learning_trace
    await learning_trace.record(conn, '', 'SYSTEM', getattr(conn, 'education_mode', {}),
                                'PLAYBACK_ABORT_SENT', {'interruptedSentenceId': old_sentence_id})
