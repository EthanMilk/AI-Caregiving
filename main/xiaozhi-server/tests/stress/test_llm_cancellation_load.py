"""Exercise actual provider ownership under repeated multidevice handoffs."""
from concurrent.futures import ThreadPoolExecutor
import gc
import json
import threading
import time
import tracemalloc
from types import SimpleNamespace
from unittest.mock import Mock

from core.providers.llm.failover import FailoverLLM
from core.providers.llm.openai.openai import LLMProvider


def test_multidevice_late_fallback_and_repeated_interruptions_release_every_stream(record_property):
    devices, rounds = 16, 50
    counts = {'created': 0, 'closed': 0, 'live': 0, 'old_requests_sent': 0}
    lock = threading.Lock()
    gates = {}

    class Stream:
        def __init__(self, identity):
            self.identity = identity
            self.closed = False
            with lock:
                counts['created'] += 1
                counts['live'] += 1

        def __iter__(self):
            for part in ('head:', 'tail:'):
                assert not self.closed
                yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(
                    content=part + self.identity, tool_calls=None))])

        def close(self):
            assert not self.closed, 'A newer stream was detached or one socket was closed twice'
            self.closed = True
            with lock:
                counts['closed'] += 1
                counts['live'] -= 1

    def create(**params):
        data = json.loads(params['messages'][0]['content'])
        if data['role'] == 'old':
            with lock:
                counts['old_requests_sent'] += 1
        assert '_cancel_event' not in params
        return Stream(data['identity'])

    backup = LLMProvider.__new__(LLMProvider)
    backup.model_name, backup.fallback_model_name = 'fixture', None
    backup.base_url = 'https://model.invalid/v1/'
    backup.max_tokens, backup.temperature, backup.top_p, backup.frequency_penalty = 100, .7, None, None
    backup._active_streams, backup._active_streams_lock = {}, threading.Lock()
    backup.client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    primary = Mock()
    primary.detach_response.return_value = None
    service = FailoverLLM(primary, backup)
    service.retry_at = time.monotonic() + 300
    original = backup.response

    def delayed(session_id, dialogue, **kwargs):
        data = json.loads(dialogue[0]['content'])
        if data['role'] == 'old':
            entered, release = gates[session_id]
            entered.set()
            assert release.wait(10)
        return original(session_id, dialogue, **kwargs)

    backup.response = delayed

    def messages(role, identity):
        return [{'role': 'user', 'content': json.dumps({'role': role, 'identity': identity})}]

    def device(index):
        session_id = f'device-{index}'
        for cycle in range(rounds):
            entered, release = threading.Event(), threading.Event()
            gates[session_id] = entered, release
            result, errors = [], []
            identity = f'{session_id}-{cycle}'

            def old_request():
                try:
                    result.extend(service.response(session_id, messages('old', identity)))
                except Exception as error:
                    errors.append(error)

            worker = threading.Thread(target=old_request)
            worker.start()
            current = None
            try:
                assert entered.wait(5)
                current = service.response(session_id, messages('current', identity))
                assert next(current) == 'head:' + identity
                release.set()
                worker.join(5)
                assert not worker.is_alive() and result == [] and errors == []
                if cycle % 5 == 0:
                    captured = service.detach_response(session_id)
                    assert captured is not None
                    captured.close()
                    assert list(current) == []
                    next_identity = identity + '-after-interruption'
                    assert list(service.response(session_id, messages('next', next_identity))) == [
                        'head:' + next_identity, 'tail:' + next_identity]
                else:
                    assert list(current) == ['tail:' + identity]
            finally:
                release.set()
                worker.join(10)
                if current is not None:
                    current.close()
            with service.lock:
                assert session_id not in service.requests
            with backup._active_streams_lock:
                assert session_id not in backup._active_streams
        gates.pop(session_id)

    tracemalloc.start()
    try:
        baseline = tracemalloc.get_traced_memory()[0]
        with ThreadPoolExecutor(max_workers=devices) as pool:
            workers = [pool.submit(device, index) for index in range(devices)]
            for worker in workers:
                worker.result(timeout=60)
        workers.clear()
        gc.collect()
        retained, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert service.requests == {} and backup._active_streams == {} and gates == {}
    assert counts == {'created': 960, 'closed': 960, 'live': 0, 'old_requests_sent': 0}
    record_property('devices', devices)
    record_property('late_fallback_handoffs', devices * rounds)
    record_property('interruptions_followed_by_new_turn', 160)
    record_property('streams_created_and_closed', counts['created'])
    record_property('live_streams_after', counts['live'])
    record_property('tracked_retained_bytes', max(0, retained - baseline))
    record_property('tracked_peak_bytes', peak)
