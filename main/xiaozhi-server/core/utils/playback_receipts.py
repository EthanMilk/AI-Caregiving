"""Negotiated, content-free STOP receipts. No receipt proves acoustic silence."""
import asyncio
import re
import time
import uuid

STOP_ACK_SECONDS = .65
_ID = re.compile(r'[0-9a-f]{32}')
_STATES = {'stop_received': 1, 'queues_cleared': 2, 'listening_restored': 3, 'unconfirmed': 4}


def negotiated(conn):
    return getattr(conn, 'features', {}).get('audio_stop_ack') is True


def cancel_receipts(conn):
    item = getattr(conn, 'playback_stop_pending', None)
    if isinstance(item, dict):
        future = item.get('future')
        if future is not None and not future.done():
            future.cancel()
    task = getattr(conn, 'playback_stop_receipt_task', None)
    if task is not None and task is not asyncio.current_task() and not task.done():
        task.cancel()
    conn.playback_stop_pending = None


def register_stop(conn, sentence, was_speaking, resume_listening=True):
    """Register before sending; ACK processing never waits on its own reader."""
    if not negotiated(conn) or not was_speaking or not isinstance(sentence, str) or not _ID.fullmatch(sentence):
        return {}
    cancel_receipts(conn)
    item = {'stop_id': uuid.uuid4().hex, 'sentence_id': sentence,
            'session_id': conn.session_id, 'started': time.monotonic(), 'stage': 0,
            'state': 'pending', 'future': asyncio.get_running_loop().create_future()}
    direct = getattr(conn, 'duplex_speech', None)
    # These devices send an intermediate queues_cleared before the separate
    # final SOFTWARE_STOP_CONFIRMED receipt. Other clients retain their wire contract.
    welcome = getattr(conn, 'welcome_msg', {})
    item['needs_final_stop_receipt'] = welcome.get('features', {}).get('urgent_barge_in') is True
    item['needs_hardware_stop_receipt'] = welcome.get('features', {}).get('playback_pause_v1') is True
    item['wait_for_listening'] = bool(resume_listening and (
        item['needs_final_stop_receipt'] or direct and direct.triggered and direct.sentence == sentence))
    conn.playback_stop_pending = item

    async def watch():
        try:
            await asyncio.wait_for(asyncio.shield(item['future']), STOP_ACK_SECONDS)
        except asyncio.TimeoutError:
            if getattr(conn, 'playback_stop_pending', None) is item:
                item['state'] = 'timeout'
                if not item['future'].done():
                    item['future'].set_result(False)
                conn.logger.bind(tag=__name__).warning('Playback stop acknowledgement: state=TIMEOUT')
        except asyncio.CancelledError:
            raise

    conn.playback_stop_receipt_task = asyncio.create_task(watch())
    return {'stop_id': item['stop_id'], 'sentence_id': sentence,
            'resume_listening': bool(resume_listening)}


def accept_receipt(conn, message):
    item = getattr(conn, 'playback_stop_pending', None)
    if not negotiated(conn) or not isinstance(item, dict) or not isinstance(message, dict):
        return False
    if any(message.get(key) != item[key] for key in ('stop_id', 'sentence_id', 'session_id')):
        return False
    state = message.get('state')
    if state not in _STATES or item['state'] in {'timeout', 'unconfirmed'}:
        return False
    if (type(message.get('playback_generation')) is not int or message['playback_generation'] < 0
            or type(message.get('output_in_flight')) is not bool
            or type(message.get('decode_in_flight')) is not bool
            or type(message.get('queues_cleared')) is not bool
            or type(message.get('listening_restored')) is not bool
            or type(message.get('audio_idle')) is not bool
            or message.get('acoustic_silence_confirmed') is not False):
        return False
    if state in {'queues_cleared', 'listening_restored'} and message['queues_cleared'] is not True:
        return False
    if state == 'listening_restored' and (message['listening_restored'] is not True
            or message['audio_idle'] is not True or message['decode_in_flight']
            or message['output_in_flight']):
        return False
    if _STATES[state] < item['stage']:
        return False
    strict = item['needs_final_stop_receipt']
    drained = message['audio_idle'] and not (message['decode_in_flight'] or message['output_in_flight'])
    hardware = item.get('needs_hardware_stop_receipt', False)
    final_reason = 'TX_DRAINED_STOP_CONFIRMED' if hardware else 'SOFTWARE_STOP_CONFIRMED'
    final_stop = message.get('reason') == final_reason
    generation = message['playback_generation']
    board_us = message.get('board_stop_us' if hardware else 'board_software_stop_us')
    if hardware and final_stop and (message.get('board_tx_drained') is not True or board_us is None):
        return False
    if strict:
        if not 0 <= generation <= 0xffffffff or item.get('playback_generation', generation) != generation:
            return False
        if state == 'listening_restored' and not final_stop:
            return False
        if state == 'queues_cleared' and final_stop and not drained:
            return False
        if board_us is not None and (type(board_us) is not int or not 0 <= board_us <= (1 << 53) - 1
                or not final_stop or not drained or state not in {'queues_cleared', 'listening_restored'}):
            return False
        item['playback_generation'] = generation
        if board_us is not None:
            item['board_stop_us' if hardware else 'board_software_stop_us'] = board_us
    item.update(stage=_STATES[state], state=state,
                output_in_flight=message['output_in_flight'], audio_idle=message['audio_idle'],
                elapsed_ms=round((time.monotonic() - item['started']) * 1000))
    if state == 'listening_restored':
        item.setdefault('restored_at', time.perf_counter())
        wire = getattr(conn, 'capture_wire_position', None)
        if isinstance(wire, tuple) and len(wire) == 2 and type(wire[1]) is int:
            item.setdefault('restored_sample_end', wire[1])
    complete = state in {'listening_restored', 'unconfirmed'} or (
        state == 'queues_cleared' and not item.get('wait_for_listening')
        and (not strict or final_stop and drained))
    if complete and not item['future'].done():
        item['future'].set_result(state != 'unconfirmed')
        if strict and state != 'unconfirmed':
            event = 'playback_tx_drained_stop' if hardware else 'playback_software_stop'
            conn.logger.bind(tag=__name__).info(
                event + ' sessionId={} sentenceId={} stopId={} generation={} '
                'boardMonotonicUs={} serverRoundTripMs={}',
                item['session_id'], item['sentence_id'], item['stop_id'], generation, board_us, item['elapsed_ms'])
    conn.logger.bind(tag=__name__).info('Playback stop acknowledgement: state={}; inFlight={}; idle={}; elapsedMs={}',
        state, item['output_in_flight'], item['audio_idle'], item['elapsed_ms'])
    return True


async def before_new_playback(conn):
    """Only new-capability devices wait; legacy devices retain their protocol."""
    item = getattr(conn, 'playback_stop_pending', None)
    if not negotiated(conn) or not isinstance(item, dict):
        return
    try:
        ready = await asyncio.wait_for(asyncio.shield(item['future']), STOP_ACK_SECONDS)
    except asyncio.TimeoutError:
        ready = False
    if item is not getattr(conn, 'playback_stop_pending', None):
        return await before_new_playback(conn)
    if ready:
        # Keep the metadata for diagnostics; this receipt cannot gate another start.
        conn.playback_stop_pending = None
        return
    conn.client_abort = True
    conn.diagnostic_close_reason = 'DEVICE_COMMAND_FAILED'
    close = getattr(conn, 'close', None)
    if callable(close):
        asyncio.create_task(close())
    raise RuntimeError('PLAYBACK_STOP_NOT_CONFIRMED')

