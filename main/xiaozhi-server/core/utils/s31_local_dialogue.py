"""Low-latency generation for admitted S31 dialogue on the local GPU."""
import atexit
from functools import lru_cache
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import threading
import time

import httpx
import psutil


PORT = 18841
MODEL = 'xiaoying-dialogue'
URL = f'http://127.0.0.1:{PORT}'
_ready = threading.Event()
_capacity = threading.BoundedSemaphore(1)
_preparing = threading.Lock()
_cached_prefix = None
_cached_system = None
_system_token_bound = None
_last_compute = 0.
_warming_slot = threading.Event()


def _root():
    return Path(os.environ['XIAOZHI_S31_VOICE_ROOT']).resolve().parents[1] / '.runtime/s31-local-inference'


def _uses_ark(conn):
    selected = getattr(conn, 'config', {}).get('selected_module', {})
    return selected.get('LLM') == 'LLM_DoubaoLLM'


def prefill_for_wake(conn=None, approved_history=(), *, admitted_rules=None):
    from core.utils.s31_owner_voiceprint import TARGET_DEVICE
    if conn is not None and (getattr(conn, 'device_id', '').lower() != TARGET_DEVICE or _uses_ark(conn)):
        return
    wake = conn is not None and not approved_history
    if not _ready.is_set() or wake and time.monotonic() - _last_compute < 10:
        return

    from core.utils import child_safety
    scope = child_safety.snapshot(conn) if conn is not None else None
    if wake:
        prior = getattr(conn, 's31_approved_prefix_history', None)
        if prior and prior[0] == scope:
            approved_history = prior[1]
    elif approved_history:
        conn.s31_approved_prefix_history = (scope, approved_history)
    if not _preparing.acquire(blocking=False):
        return

    def still_current():
        return not approved_history or scope == child_safety.snapshot(conn) and not conn.stop_event.is_set()

    def prepare():
        global _cached_prefix, _cached_system, _system_token_bound, _last_compute
        from loguru import logger
        log = logger.bind(tag=__name__)
        owns_slot = False
        try:
            _provider().prewarm_http()
            from config.config_loader import read_config
            from core.handle.monitorHandle import voice_prefix_rules
            config = (conn.config if conn is not None else
                      read_config(str(Path(os.environ['XIAOZHI_S31_VOICE_ROOT']) / 'data/.config.yaml')))
            manager = config['manager-api']
            name = getattr(conn, 'monitor_assistant_name', None) or '小影'
            with httpx.Client(trust_env=False, timeout=httpx.Timeout(4, connect=1)) as client:
                response = client.post(manager['url'].rstrip('/') + '/pet/runtime/status',
                    headers={'Authorization': 'Bearer ' + manager['secret']},
                    json={'mac': TARGET_DEVICE, 'prepareVoicePrefix': True, 'assistantName': name})
                response.raise_for_status()
                envelope = response.json()
            snapshot = envelope.get('data') if envelope.get('code') == 0 else None
            if not isinstance(snapshot, dict) or snapshot.get('allowed') is not True:
                return
            # This device's adult route uses the monitor rules and no child-personalized prompt.
            # In independent-companion mode only a real admitted turn supplies that exact prefix.
            rules = admitted_rules or (snapshot.get('prefix') if 'petRules' in snapshot else None)
            if not isinstance(rules, str) or not rules or len(rules) > 8000:
                return
            # This is the same trusted system-message prefix as a real local turn.
            # It contains no question or invented conversation. The actual turn
            # still builds its complete prompt from fresh gate and review results.
            short_first = conn is None or bool(getattr(conn, 'welcome_msg', {}).get('features', {}).get('s31_question_cue_v1'))
            parts = voice_prefix_rules(rules, None, verified=True, quality=True,
                                       natural=True, short_first=short_first)
            system = '\n\n'.join(parts)
            prefix = '<|im_start|>system\n' + system + '<|im_end|>\n'
            system_digest = sha256(prefix.encode()).digest()
            # A short wake prefix would evict the longer KV prefix in the only
            # GPU slot. Real inference always sends the freshly authorized history;
            # llama reuses only its exact matching tokens, including role boundaries.
            if (not still_current() or not approved_history and system_digest == _cached_system
                    or not _capacity.acquire(blocking=False)):
                return
            owns_slot = True
            _warming_slot.set()
            headers = {'Authorization': 'Bearer ' + (_root() / 'local.key').read_text('ascii').strip()}
            began = time.monotonic()
            with httpx.Client(base_url=URL, headers=headers, trust_env=False, timeout=24) as client:
                if approved_history:
                    messages = [{'role':'system','content':system},
                                *({'role':role, 'content':content} for role,content in approved_history)]
                    # Render the history in exactly the role position it has on a
                    # real follow-up. Only the preceding, authorized text is cached.
                    from uuid import uuid4
                    boundary_word = uuid4().hex
                    messages.append({'role': 'user', 'content': boundary_word})
                    rendered = client.post('/apply-template', json={'messages':messages,
                        'chat_template_kwargs':{'enable_thinking':False}, 'add_generation_prompt':True})
                    rendered.raise_for_status()
                    text = rendered.json()['prompt']
                    user_header = '<|im_start|>user\n'
                    history, marker, assistant = text.rpartition(user_header + boundary_word + '<|im_end|>\n')
                    if not (marker and history.startswith(prefix) and history.endswith('<|im_end|>\n')
                            and assistant.startswith('<|im_start|>assistant\n')):
                        return
                    prefix = history + user_header
                digest = sha256(prefix.encode()).digest()
                if digest == _cached_prefix or not still_current():
                    return
                response = client.post('/tokenize', json={'content':prefix, 'add_special':False, 'parse_special':True})
                response.raise_for_status()
                tokens = response.json()['tokens']
                if not 1 <= len(tokens) < 3300:
                    return
                response = client.post('/completion', json={'prompt':tokens, 'n_predict':1, 'grammar':'root ::= ""',
                                                            'temperature':0, 'cache_prompt':True})
                response.raise_for_status()
                warm = response.json()
            if warm.get('stop_type') == 'eos' and warm.get('content') == '':
                _cached_prefix, _cached_system = digest, system_digest
                _last_compute = time.monotonic()
                if not approved_history:
                    _system_token_bound = sha256(system.encode()).digest(), len(tokens)
                log.info('S31_MODEL_PREFIX_READY source={} tokens={} evaluated={} elapsedMs={}',
                         'wake' if wake else 'approved-history' if approved_history else 'service', len(tokens), warm.get('timings', {}).get('prompt_n'),
                         round((time.monotonic() - began) * 1000))
        except (OSError, KeyError, TypeError, ValueError, httpx.HTTPError) as error:
            log.warning('S31 model prefix unavailable: {}',type(error).__name__)
        finally:
            if owns_slot:
                _warming_slot.clear()
                _capacity.release()
            _preparing.release()
    threading.Thread(target=prepare, name='s31-model-prefix', daemon=True).start()


def _existing(engine, model):
    for entry in psutil.net_connections(kind='tcp4'):
        if entry.status != psutil.CONN_LISTEN or entry.laddr.port != PORT:
            continue
        process = psutil.Process(entry.pid)
        args = process.cmdline()
        if (entry.laddr.ip != '127.0.0.1' or Path(process.exe()).resolve() != engine
                or str(model) not in args or MODEL not in args):
            raise RuntimeError('Local inference port already belongs to another application')
        return process
    return None


def start():
    def supervise():
        global _cached_prefix, _cached_system
        root = _root()
        engine = (root / 'b8751/llama-server.exe').resolve()
        model = root / 'Qwen3-4B-Q4_K_M.gguf'
        owned = None

        def close_owned():
            if owned is not None and owned.poll() is None:
                owned.terminate()
        atexit.register(close_owned)
        with httpx.Client(base_url=URL, trust_env=False, timeout=2,
                          headers={'Authorization': 'Bearer ' + (root / 'local.key').read_text('ascii').strip()}) as client:
            while True:
                try:
                    if not engine.is_file() or not model.is_file():
                        raise FileNotFoundError('Local dialogue dependencies are unavailable')
                    process = _existing(engine, model)
                    if process is None:
                        with (root / 'inference.log').open('ab') as log:
                            owned = subprocess.Popen([str(engine), '--model', str(model), '--alias', MODEL,
                                '--host', '127.0.0.1', '--port', str(PORT), '--no-webui', '--ctx-size', '4096',
                                '--api-key-file', str(root / 'local.key'), '--parallel', '1',
                                '--n-gpu-layers', '99', '--flash-attn', 'on',
                                '--cache-type-k', 'q8_0', '--cache-type-v', 'q8_0',
                                '--batch-size', '256', '--ubatch-size', '128', '--threads', '4',
                                '--jinja', '--reasoning', 'off', '--chat-template-kwargs', '{"enable_thinking":false}'],
                                cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW)
                        process = psutil.Process(owned.pid)
                    deadline = time.monotonic() + 90
                    while process.is_running():
                        try:
                            response = client.get('/v1/models')
                            if response.is_success and any(m.get('id') == MODEL for m in response.json().get('data', [])):
                                _ready.set()
                                prefill_for_wake()
                                process.wait()
                                break
                        except (httpx.HTTPError, ValueError):
                            pass
                        if time.monotonic() > deadline:
                            close_owned()
                            break
                        time.sleep(1)
                except (OSError, psutil.Error, RuntimeError) as error:
                    print('S31_LOCAL_DIALOGUE', type(error).__name__, flush=True)
                finally:
                    _ready.clear()
                    _cached_prefix = _cached_system = None
                    time.sleep(4)
    threading.Thread(target=supervise, name='s31-local-dialogue', daemon=True).start()


@lru_cache(maxsize=1)
def _provider():
    from core.providers.llm.openai.openai import LLMProvider
    return LLMProvider({'base_url': URL + '/v1', 'api_key': (_root() / 'local.key').read_text('ascii').strip(),
                        'model_name': MODEL,
                        'http_warmup': True, 'http_keepalive_expiry': 60,
                        'max_retries': 0, 'timeout': {'connect': .5, 'read': 9, 'write': 2, 'pool': .5},
                        'extra_body': {'chat_template_kwargs': {'enable_thinking': False}}, 'log_latency': True})


def _fits(messages, output_limit):
    # Byte count is a conservative fast bound for this tokenizer. Near the
    # context limit measure the real chat template, preserving the full history.
    if sum(len(m['content'].encode('utf-8')) + 36 for m in messages) + output_limit + 48 <= 4096:
        return True
    bound = _system_token_bound
    if (bound is not None and messages and messages[0]['role'] == 'system'
            and sha256(messages[0]['content'].encode()).digest() == bound[0]
            and bound[1] + sum(len(m['content'].encode()) + 36 for m in messages[1:])
            + output_limit + 48 <= 4096):
        return True
    if sum(len(m['content']) for m in messages) > 13000:
        return False
    try:
        headers = {'Authorization':'Bearer ' + (_root() / 'local.key').read_text('ascii').strip()}
        with httpx.Client(base_url=URL, headers=headers, trust_env=False, timeout=1) as client:
            template = client.post('/apply-template', json={'messages':messages,
                                   'chat_template_kwargs':{'enable_thinking':False}, 'add_generation_prompt':True})
            template.raise_for_status()
            counted = client.post('/tokenize', json={'content':template.json()['prompt'],
                                                     'add_special':True, 'parse_special':True})
            counted.raise_for_status()
            return len(counted.json()['tokens']) + output_limit + 4 <= 4096
    except (OSError, httpx.HTTPError, KeyError, TypeError, ValueError):
        return False


def response(conn, messages, current, options):
    global _last_compute
    # The caller has a current INPUT approval. Keep the complete prompt and
    # history, and let the regular manager validate every generated unit.
    available = False
    if not _uses_ark(conn) and _ready.is_set() and _fits(messages, options['max_tokens']):
        available = _capacity.acquire(blocking=False)
        # A warm request populates this exact GPU slot. Let a real question
        # inherit it as soon as it finishes, while still honoring interruption.
        until = time.monotonic() + 1.5
        while not available and _warming_slot.is_set() and current() and time.monotonic() < until:
            available = _capacity.acquire(timeout=.04)
    if available:
        emitted = False
        try:
            if not current():
                return
            from core.utils.device_diagnostics import diagnostic
            diagnostic(conn, 'mark', 'local_model_route', getattr(conn, 'sentence_id', None))
            conn.logger.bind(tag=__name__).info('S31_MODEL_ROUTE local')
            stream = _provider().buffered_response(conn.session_id, messages, is_current=current, **options)
            try:
                for item in stream:
                    if not current():
                        return
                    if item:
                        emitted = True
                        yield item
            finally:
                stream.close()
            if emitted or not current():
                return
        except Exception as error:
            if emitted:
                raise
            conn.logger.bind(tag=__name__).warning('S31 local generation unavailable: {}', type(error).__name__)
        finally:
            _last_compute = time.monotonic()
            _capacity.release()
    if current():
        from core.utils.device_diagnostics import diagnostic
        diagnostic(conn, 'mark', 'configured_model_route', getattr(conn, 'sentence_id', None))
        conn.logger.bind(tag=__name__).info('S31_MODEL_ROUTE configured')
        yield from conn.llm.buffered_response(conn.session_id, messages, is_current=current, **options)
