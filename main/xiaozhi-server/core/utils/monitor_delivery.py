"""Evidence of transport boundaries, never evidence that a child heard or agreed."""
import asyncio
import re


def bind_monitor_delivery(conn, policy, sentence):
    event = policy.get('eventId')
    if policy.get('record') and isinstance(event, str) and re.fullmatch('[a-f0-9]{32}', event):
        conn.monitor_delivery = {'eventId': event, 'sentenceId': sentence,
            'sessionId': conn.session_id, 'version': policy['version'], 'stopped': False}
    else:
        conn.monitor_delivery = None


def _submit(conn, item, state):
    jobs = getattr(conn, 'monitor_delivery_tasks', None)
    if jobs is None:
        jobs = conn.monitor_delivery_tasks = set()
    if len(jobs) >= 8:
        return
    payload = {k: item[k] for k in ('eventId', 'sentenceId', 'sessionId', 'version')}
    payload.update(mac=conn.device_id, state=state)

    async def persist():
        from core.handle.monitorHandle import _settings
        import httpx
        base, secret = _settings(conn)
        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=3, trust_env=False) as client:
                    response = await client.post(base + '/monitor/runtime/delivery', json=payload,
                        headers={'Authorization': 'Bearer ' + secret})
                    response.raise_for_status()
                    envelope = response.json()
                    if envelope.get('code') == 0 and envelope.get('data', {}).get('acknowledged'):
                        return
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
            if attempt < 2:
                await asyncio.sleep(attempt + 1)
        conn.logger.bind(tag=__name__).warning('Accompaniment delivery receipt not persisted')

    task = asyncio.create_task(persist())
    jobs.add(task)
    def done(completed):
        jobs.discard(completed)
        if not completed.cancelled():
            completed.exception()
    task.add_done_callback(done)


def monitor_tts_sent(conn, state, sentence):
    item = getattr(conn, 'monitor_delivery', None)
    if not item or item['sentenceId'] != sentence or item['sessionId'] != conn.session_id:
        return
    flow = getattr(conn, 'audio_flow_control', {})
    if (state == 'stop' and not getattr(conn, 'client_abort', False)
            and flow.get('sentence_id') == sentence and flow.get('packet_count', 0) > 0):
        item['stopped'] = True
        _submit(conn, item, 'TRANSPORT_COMPLETED')


def monitor_device_listening(conn):
    item = getattr(conn, 'monitor_delivery', None)
    if (item and item['stopped'] and item['sentenceId'] == getattr(conn, 'sentence_id', None)
            and item['sessionId'] == conn.session_id and not getattr(conn, 'client_abort', False)):
        _submit(conn, item, 'DEVICE_READY')
        conn.monitor_delivery = None


def monitor_interrupted(conn, sentence):
    item = getattr(conn, 'monitor_delivery', None)
    if item and item['sentenceId'] == sentence and item['sessionId'] == conn.session_id:
        _submit(conn, item, 'INTERRUPTED')
        conn.monitor_delivery = None
