"""One cleanup owner per connection, including timer-initiated disconnects."""
import asyncio
import inspect

from core.utils.device_diagnostics import diagnostic


async def close_connection(conn, ws=None):
    task = getattr(conn, '_connection_close_task', None)
    if task is None:
        try:
            from core.utils.lesson_reconnect import lesson_reconnect
            lesson_reconnect.remember(conn)
        except Exception as error:
            conn.logger.bind(tag=__name__).warning('Lesson position hint unavailable; type={}',type(error).__name__)
        # Publish cancellation before the first await. A replacement connection
        # owns its own state; late work on this one must immediately stop.
        conn.client_abort = True
        conn.stop_event.set()
        from core.utils.playback_pause import invalidate, supported
        if supported(conn):
            invalidate(conn, conn.sentence_id)
            controller = getattr(conn, 'audio_rate_controller', None)
            if controller is not None:
                controller.reset()
        conn.monitor_generation = getattr(conn, 'monitor_generation', 0) + 1
        conn.education_generation = getattr(conn, 'education_generation', 0) + 1
        conn.audio_input_generation = getattr(conn, 'audio_input_generation', 0) + 1
        task = asyncio.create_task(_release(conn, ws, asyncio.current_task()))
        conn._connection_close_task = task
    if task is not asyncio.current_task():
        # Canceling a caller must not cancel cleanup, and concurrent callers
        # must not close providers or unregister the device a second time.
        await asyncio.shield(task)


async def _release(conn, ws, initiator):
    async def safely(callback, label):
        try:
            value = callback()
            if inspect.isawaitable(value):
                await asyncio.wait_for(value, timeout=3)
            return True
        except Exception as error:
            conn.logger.bind(tag=__name__).warning('Connection cleanup: {}; type={}', label, type(error).__name__)
            return False

    async def cancel(task):
        if task is None or task in (initiator, asyncio.current_task()) or task.done():
            return
        task.cancel()
        done, _ = await asyncio.wait({task}, timeout=1)
        for finished in done:
            try:
                finished.result()
            except (asyncio.CancelledError, Exception):
                pass

    try:
        from core.utils.playback_receipts import cancel_receipts
        cancel_receipts(conn)
        dispatcher = getattr(conn, 'monitor_turn_dispatcher', None)
        if dispatcher is not None:
            dispatcher.close()
        recognition = getattr(conn, 'recognition_dispatcher', None)
        if recognition is not None:
            recognition.discard(protected=initiator)
            # A recognition child may itself close a broken transport. Its
            # parent awaits it; canceling that parent cancels the initiator too.
            if recognition.active is not initiator:
                await cancel(recognition.task)
        routing = getattr(conn, 'recognized_turn_dispatcher', None)
        if routing is not None:
            routing.discard(protected=initiator)
            await cancel(routing.active)
            if routing.active is not initiator:
                await cancel(routing.task)
        server = getattr(conn, 'server', None)
        control = getattr(server, 'device_control', None)
        if control:
            await safely(lambda: control.unregister(conn), 'device registry')
        if (getattr(server, 'shutting_down', False)
                and getattr(conn, 'diagnostic_close_reason', None) in (None, 'CLIENT_CLOSED', 'NORMAL_CLOSE')):
            conn.diagnostic_close_reason = 'SERVER_SHUTDOWN'
        diagnostic(conn, 'disconnect', getattr(conn, 'diagnostic_close_reason', 'NORMAL_CLOSE'))

        # Disconnect wakes pending MCP calls immediately instead of leaving
        # them waiting for their old 8/12/30-second response timeout.
        client = getattr(conn, 'mcp_client', None)
        if getattr(conn, 'camera_preview_task', None) is not None:
            from core.handle.deviceVoiceHandle import stop_camera_preview
            await safely(lambda: stop_camera_preview(conn), 'camera preview')
        if client is not None and callable(getattr(client, 'close', None)):
            await safely(client.close, 'MCP')

        for name in ('diagnostic_probe_task', 'initialization_task', 'role_config_task', 'timeout_task',
                     '_aec_cache_cleanup_task', 'vad_resume_task', 'learning_trace_spoken_task',
                     'audio_processing_task', 'pet_policy_task', 'pet_feed_task', 'pet_knowledge_task', 'pet_game_task', 'reading_access_task',
                     'standby_reminder_task', 'standby_close_task', 'recognition_hint_task', 'monitor_wake_task',
                     'wake_audio_probe_task', 'wake_trace_task',
                     's31_listen_window_task', 's31_repeat_notice_task'):
            await cancel(getattr(conn, name, None))
        for name in ('short_stop_probe', 'asr_preview', 'incremental_control'):
            await cancel(getattr(getattr(conn, name, None), 'task', None))
        preparation = getattr(conn, 'asr_preparation', None)
        await cancel(getattr(getattr(preparation, 'span', None), 'task', None))
        pending_closures = {task for task in getattr(conn, 'response_cancel_tasks', ()) if not task.done()}
        if pending_closures:
            # Already detached streams still need their socket/GPU cancellation
            # even when STOP could not be delivered on the broken transport.
            await asyncio.wait(pending_closures, timeout=1)
        receipts = {task for task in getattr(conn, 'monitor_delivery_tasks', ()) if not task.done()}
        if receipts:
            _, remaining = await asyncio.wait(receipts, timeout=1)
            for task in remaining:
                await cancel(task)

        # Only detach this session's streams; shared model instances continue
        # serving other devices. Socket closure runs outside the event loop.
        for provider, key in ((getattr(conn, 'llm', None), getattr(conn, 'session_id', None)),
                              (getattr(conn, 'tts', None), getattr(conn, 'sentence_id', None))):
            detach = getattr(provider, 'detach_response', None)
            if callable(detach):
                try:
                    stream = detach(key)
                    if stream is not None:
                        await safely(lambda stream=stream: asyncio.to_thread(stream.close), 'active stream')
                except Exception as error:
                    conn.logger.bind(tag=__name__).warning('Stream detach failed: {}', type(error).__name__)

        vad = getattr(conn, 'vad', None)
        if callable(getattr(vad, 'release_conn_resources', None)):
            await safely(lambda: vad.release_conn_resources(conn), 'VAD')
        if hasattr(conn, '_connection_opus_decoder'):
            del conn._connection_opus_decoder
        for name in ('audio_buffer', 'asr_audio', 'client_audio_buffer', 'aec_audio_cache', 'aec_audio_cache_time'):
            value = getattr(conn, name, None)
            if value is not None:
                value.clear()
        handler = getattr(conn, 'func_handler', None)
        if callable(getattr(handler, 'cleanup', None)):
            await safely(handler.cleanup, 'tools')
        await safely(conn.clear_queues, 'queues')
        reports = getattr(conn, 'report_queue', None)
        if reports is not None:
            from queue import Empty
            while True:
                try:
                    reports.get_nowait()
                except Empty:
                    break
                reports.task_done()
        queued = getattr(conn, 'asr_audio_queue', None)
        if queued is not None:
            from queue import Empty
            while True:
                try:
                    queued.get_nowait()
                except Empty:
                    break
        transport = ws if ws is not None else getattr(conn, 'websocket', None)
        if transport is not None and not await safely(transport.close, 'WebSocket'):
            # A peer that fails its close handshake must not keep the stopped
            # session's TCP socket alive after provider and routing cleanup.
            abort = getattr(getattr(transport, 'transport', None), 'abort', None)
            if callable(abort):
                await safely(abort, 'WebSocket abort')
        for name in ('tts', 'asr'):
            provider = getattr(conn, name, None)
            if callable(getattr(provider, 'close', None)):
                await safely(provider.close, name)
    finally:
        executor = getattr(conn, 'executor', None)
        if executor is not None:
            try:
                executor.shutdown(wait=False, cancel_futures=True)
            except Exception as error:
                conn.logger.bind(tag=__name__).warning('Executor cleanup failed: {}', type(error).__name__)
            conn.executor = None
        conn.stop_event.set()
        conn.logger.bind(tag=__name__).info('连接资源已释放')
