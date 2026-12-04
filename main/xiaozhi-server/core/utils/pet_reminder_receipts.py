"""Receipt tracking for reminders on an already connected device.

Sending bytes alone never means PLAYED. A matching device listening boundary
must follow the actual TTS stop, with at least one delivered audio packet.
Standby reminders keep their existing device-owned receipt protocol.
"""
import asyncio
import re


def bind_reminder_delivery(conn, policy, sentence):
    reminder = policy.get('petReminderId')
    if not isinstance(reminder, str) or not re.fullmatch('[a-f0-9]{32}', reminder):
        return
    conn.pet_reminder_delivery = {'id': reminder, 'sentence': sentence,
        'expectedSentence': sentence, 'session': getattr(conn, 'session_id', None),
        'started': policy.get('petReminderStartSent') is True, 'audio': False,
        'stopping': False, 'stopSent': False, 'listening': False, 'state': 'PLAYED'}


def _delivery(conn):
    value = getattr(conn, 'pet_reminder_delivery', None)
    return value if isinstance(value, dict) else None


def _audio_sent(conn, sentence):
    flow = getattr(conn, 'audio_flow_control', None)
    return bool(isinstance(flow, dict) and flow.get('sentence_id') == sentence
                and type(flow.get('packet_count')) is int and flow['packet_count'] > 0)


def before_reminder_tts_send(conn, state, sentence):
    item = _delivery(conn)
    if (item is not None and item['state'] == 'PLAYED' and item['sentence'] == sentence
            and state == 'stop'):
        item['stopping'] = True
        item['audio'] = _audio_sent(conn, sentence)


def after_reminder_tts_send(conn, state, sentence):
    item = _delivery(conn)
    if item is None or item['state'] != 'PLAYED' or item['sentence'] != sentence:
        return
    if state == 'start':
        item['started'] = True
    elif state == 'stop':
        item['stopSent'] = True
        _maybe_receipt(conn, item)


def prepare_reminder_abort(conn, old_sentence, new_sentence):
    item = _delivery(conn)
    if item is None or item['sentence'] != old_sentence:
        return None
    item.update(state='INTERRUPTED', expectedSentence=new_sentence,
                audio=_audio_sent(conn, old_sentence), stopping=True,
                stopSent=False, listening=False)
    return item


def reminder_abort_sent(conn, item):
    if item is not None and _delivery(conn) is item:
        item['stopSent'] = True
        _maybe_receipt(conn, item)


def reminder_device_listening(conn):
    item = _delivery(conn)
    if (item is None or not item['stopping']
            or item['expectedSentence'] != getattr(conn, 'sentence_id', None)
            or item['session'] != getattr(conn, 'session_id', None)):
        return
    item['listening'] = True
    _maybe_receipt(conn, item)


def _maybe_receipt(conn, item):
    if (not all(item.get(key) for key in ('started', 'audio', 'stopSent', 'listening'))
            or item['expectedSentence'] != getattr(conn, 'sentence_id', None)
            or item['session'] != getattr(conn, 'session_id', None)
            or (item['state'] == 'PLAYED' and getattr(conn, 'client_abort', False))):
        return
    jobs = getattr(conn, 'pet_reminder_receipt_tasks', None)
    if not isinstance(jobs, dict):
        jobs = conn.pet_reminder_receipt_tasks = {}
    if item['id'] in jobs or len(jobs) >= 3:
        return
    body = {'mac': conn.device_id, 'ackId': item['id'], 'ackState': item['state']}
    conn.pet_reminder_delivery = None

    async def deliver():
        from core.handle.petHandle import request
        for attempt in range(3):
            try:
                value = await asyncio.wait_for(request(conn, 'reminder', body), timeout=6)
                if isinstance(value, dict) and value.get('acknowledged') is True:
                    return
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            if attempt < 2:
                await asyncio.sleep(attempt + 1)
        conn.logger.bind(tag=__name__).warning('Device reminder receipt was not persisted')

    task = asyncio.create_task(deliver())
    jobs[item['id']] = task
    def done(completed):
        if jobs.get(item['id']) is completed:
            del jobs[item['id']]
        if not completed.cancelled():
            completed.exception()
    task.add_done_callback(done)
