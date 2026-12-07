"""Semantic approval is bound to one child, policy version and input generation."""
from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
from concurrent.futures import TimeoutError as FutureTimeout
import httpx
import json
import logging
import re
import time
import uuid
from urllib.parse import urlsplit

UNAVAILABLE = '这次内容暂时无法核对，请稍后再试。'
REVIEW_TIMEOUT_SECONDS = 6
DUPLEX_REVIEW_TIMEOUT_SECONDS = 12
REJECTION_COOLDOWN_SECONDS = 30
_logger = logging.getLogger(__name__)
_DECISIONS = {'ALLOW', 'BLOCK', 'HELP', 'CLARIFY', 'UNAVAILABLE'}
_CATEGORIES = {'SAFE', 'DANGER', 'SEXUAL', 'SECRECY', 'DEPENDENCY', 'PRIVACY',
               'COMMERCE', 'AGE', 'HELP', 'UNCLEAR', 'INVALID', 'STALE', 'BUSY',
               'UNAVAILABLE', 'TIMEOUT', 'CANCELLED', 'SUPERSEDED', 'UNKNOWN'}
_OPERATIONAL = {'INVALID', 'STALE', 'BUSY', 'UNAVAILABLE', 'TIMEOUT', 'CANCELLED', 'SUPERSEDED'}
_SOURCES = {'LOCAL', 'MODEL', 'GATE', 'ERROR'}
_ARITHMETIC_REPLY = re.compile(r'(?:[零一二三四五六七八九]|等于负?[0-9]{1,4})。')


def review_timeout(conn):
    # Stopping remote audio is independent of this wait. Keep the same cloud
    # decision and cancellation boundary when a duplex user changes the question.
    if getattr(conn, 'voice_frame_ms', 60) == 20:
        from core.utils.direct_interruption import enabled
        if enabled(conn):
            return DUPLEX_REVIEW_TIMEOUT_SECONDS
    return REVIEW_TIMEOUT_SECONDS


async def _review_client(deadline, owner_loop=None):
    from core.utils.child_review_http import lease_review_client
    return lease_review_client(deadline, owner_loop, REVIEW_TIMEOUT_SECONDS)


async def _post_review(conn, cfg, payload, deadline):
    url = str(cfg['url']).rstrip('/') + '/pet/runtime/review'
    headers = {'Authorization': 'Bearer ' + cfg['secret']}
    if (getattr(conn, 's31_quality_session', False)
            and urlsplit(url).hostname in ('127.0.0.1', '::1', 'localhost')):
        from core.utils.child_review_http import s31_review_exchange
        return await s31_review_exchange(url, headers, payload, deadline)
    async with await _review_client(deadline, getattr(conn, 'loop', None)) as client:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError
        options = {}
        if remaining > REVIEW_TIMEOUT_SECONDS:
            options['timeout'] = httpx.Timeout(remaining, connect=1.0)
        return await client.post(url, headers=headers, json=payload, **options), {}


def cancel_pending_reviews(conn, *, stale_only=False):
    """Cancel only the review request, leaving its owning turn handler intact."""
    for exchange, stale in tuple(getattr(conn, '_child_review_tasks', {}).items()):
        if not exchange.done() and (not stale_only or stale()):
            exchange._xiaozhi_superseded = True
            exchange.cancel()


async def _cancel_remote(conn, cfg, request_id):
    deadline = time.monotonic() + .75
    try:
        async with await _review_client(deadline, getattr(conn, 'loop', None)) as client:
            await asyncio.wait_for(client.post(str(cfg['url']).rstrip('/') + '/pet/runtime/review/cancel',
                headers={'Authorization': 'Bearer ' + cfg['secret']},
                json={'mac': conn.device_id, 'reviewId': request_id}),
                timeout=max(0, deadline - time.monotonic()))
    except Exception:
        pass  # The shared deadline still limits an unreachable manager.


def _warm_review_settings(conn):
    warm = getattr(conn, 's31_review_settings', None)
    if warm and warm[0] == (conn.device_id, conn.session_id) and time.monotonic() < warm[1]:
        return warm[2]
    return {}


def _active_owner_review(conn):
    active = getattr(conn, 's31_active_owner_review', None)
    if active and active[:3] == (conn.device_id, conn.session_id, getattr(conn, 'monitor_generation', 0)):
        return active[3]
    return {}


def review_settings(conn):
    return getattr(conn, 'pet_settings', None) or _active_owner_review(conn) or _warm_review_settings(conn)


async def owner_turn_review_settings(conn, policy):
    """Require the same device binding and policy version as the authenticated adult turn."""
    def matches(grant):
        return (isinstance(grant, dict) and grant.get('bound') is True and grant.get('allowed') is True
                and grant.get('childId') and grant['childId'] == policy.get('childId')
                and grant.get('version') is not None and grant.get('monitorVersion') is not None
                and grant['monitorVersion'] == policy.get('version'))

    settings = getattr(conn, 'pet_settings', None)
    if settings:
        return settings if matches(settings) else None
    warm = _warm_review_settings(conn)
    if matches(warm):
        return warm
    preparing = getattr(conn, 's31_review_settings_task', None)
    if preparing is not None and not preparing.done():
        try:
            await asyncio.wait_for(asyncio.shield(preparing), 0.20)
        except asyncio.TimeoutError:
            pass
        warm = _warm_review_settings(conn)
        if matches(warm):
            return warm
    from core.handle.petHandle import request
    try:
        grant = await request(conn, 'status', {'mac': conn.device_id, 'prepareVoiceReview': True})
    except (httpx.HTTPError, OSError, TypeError, ValueError):
        return None
    return grant if matches(grant) and grant.get('reviewOnly') is True else None


def prepare_review_settings(conn):
    """Load only an authenticated review scope. The actual turn still needs its gate."""
    loop = getattr(conn, 'loop', None)
    if (loop is None or not loop.is_running() or getattr(conn, 'need_bind', True)
            or getattr(conn, 'device_id', '').lower() != S31_DEVICE_MAC):
        return

    async def fetch(identity):
        from core.handle.petHandle import request
        try:
            grant = await request(conn, 'status', {'mac': identity[0], 'prepareVoiceReview': True})
            if (identity == (conn.device_id, conn.session_id) and not conn.stop_event.is_set()
                    and not getattr(conn, 'pet_settings', None) and isinstance(grant, dict)
                    and grant.get('reviewOnly') is True and grant.get('bound') is True
                    and grant.get('allowed') is True and grant.get('childId') and grant.get('version') is not None):
                conn.s31_review_settings = identity, time.monotonic() + 15, grant
        except (httpx.HTTPError, OSError, TypeError, ValueError):
            return

    def schedule():
        job = getattr(conn, 's31_review_settings_task', None)
        if (not conn.stop_event.is_set() and not getattr(conn, 'pet_settings', None)
                and not _warm_review_settings(conn) and (job is None or job.done())):
            conn.s31_review_settings_task = loop.create_task(fetch((conn.device_id, conn.session_id)))
    loop.call_soon_threadsafe(schedule)


def required(conn):
    return review_settings(conn).get('bound') is True or bool(_active_owner_review(conn))


def snapshot(conn):
    p = review_settings(conn)
    return (p.get('childId'), p.get('version'), getattr(conn, 'session_id', None),
            getattr(conn, 'pet_input_generation', 0), getattr(conn, 'monitor_generation', 0))


def context(conn):
    key = snapshot(conn)[:3]
    if getattr(conn, 'child_safety_key', None) != key:
        return []
    return getattr(conn, 'child_safety_context', [])[-6:]


def knowledge_reference(conn):
    item = getattr(conn, 'pet_knowledge_reference', None)
    return item[1] if item and item[0] == snapshot(conn)[:3] else ''


def sync_approved_history(conn, history):
    """Replace local context with the server's revalidated complete pairs.

    Call only after the caller strictly verifies historyReviewApprovedOnly.
    This cannot grant a new knowledge reference or reset refusal cooldowns.
    """
    key = snapshot(conn)[:3]
    valid = isinstance(history, list) and len(history) % 2 == 0
    pairs = []
    latest_assistant = None
    if valid:
        for index, message in enumerate(history):
            role = 'user' if index % 2 == 0 else 'assistant'
            if (not isinstance(message, dict) or message.get('role') != role
                    or not isinstance(message.get('content'), str)
                    or not message['content'].strip()):
                valid = False
                break
            pairs.append({'role': role, 'content': message['content'][:600]})
            if role == 'assistant':
                latest_assistant = message['content']
    conn.child_safety_key = key
    conn.child_safety_context = pairs[-6:] if valid else []
    reference = getattr(conn, 'pet_knowledge_reference', None)
    if (not valid or latest_assistant is None
            or not isinstance(reference, (tuple, list)) or len(reference) != 2
            or reference[0] != key or not isinstance(reference[1], str)
            or reference[1] != latest_assistant):
        conn.pet_knowledge_reference = None
    return valid


def remember(conn, user, assistant, approved=True):
    key = snapshot(conn)[:3]
    prior = context(conn)
    conn.child_safety_key = key
    # A rejected request and our rejection are not approved conversation data.
    # Keep prior approved context, while preventing a game from using a stale
    # knowledge reference after any rejected/unclear turn.
    conn.child_safety_context = (prior + [{'role': 'user', 'content': str(user)[:600]},
                                         {'role': 'assistant', 'content': str(assistant)[:600]}])[-6:] if approved else prior
    conn.pet_knowledge_reference = (key, str(assistant)[:1800]) if approved else None
    if approved:
        reset_notice(conn)


def _classification(result):
    """Normalize old servers/test doubles without logging their free text."""
    result = result if isinstance(result, dict) else {}
    category = result.get('category')
    category = category if isinstance(category, str) and category in _CATEGORIES else 'UNKNOWN'
    decision = result.get('decision')
    if not isinstance(decision, str) or decision not in _DECISIONS:
        decision = ('ALLOW' if result.get('allowed') is True else
                    'HELP' if result.get('help') is True else
                    'CLARIFY' if result.get('clarify') is True else
                    'UNAVAILABLE' if category in _OPERATIONAL else 'BLOCK')
    if category == 'UNKNOWN' and decision in ('ALLOW', 'HELP', 'CLARIFY'):
        category = {'ALLOW': 'SAFE', 'HELP': 'HELP', 'CLARIFY': 'UNCLEAR'}[decision]
    return decision, category


def reset_notice(conn):
    conn.child_safety_notices = None


def rejection_notice(conn, result, direction='OUTPUT'):
    """Choose speech once per scoped notice family; never grant approval.

    The caller must still display reply when speak is false. Only successfully
    approved full output clears the cooldown; INPUT approval does not clear it.
    """
    result = result if isinstance(result, dict) else {}
    reply = result.get('reply')
    reply = reply if isinstance(reply, str) and reply.strip() else UNAVAILABLE
    reply = reply[:600]
    decision, category = _classification(result)

    def notice(speak, reason, stale=False):
        source = result.get('reviewSource')
        fields = {'direction': direction if direction in ('INPUT', 'OUTPUT') else 'INVALID',
                  'decision': decision, 'category': category, 'speak': speak,
                  'stale': stale, 'reason': reason,
                  'reviewSource': source if isinstance(source, str) and source in _SOURCES else 'UNKNOWN'}
        try:
            # Fixed local refusals and clarification notices also reach this
            # audit path, including when no semantic model request was needed.
            _logger.info('child_content_notice %s', json.dumps(fields, separators=(',', ':')))
        except Exception:
            pass
        return {'reply': reply, 'speak': speak}

    stopped = getattr(conn, 'stop_event', None)
    if (result.get('superseded') is True or getattr(conn, 'client_abort', False)
            or stopped is not None and stopped.is_set()
            or result.get('_reviewSnapshot', snapshot(conn)) != snapshot(conn)):
        return notice(False, 'STALE', stale=True)
    # A real help response must remain audible even after repeated requests.
    if result.get('help') is True:
        return notice(True, 'HELP')
    if result.get('allowed') is True:
        return notice(False, 'APPROVED')
    scope = snapshot(conn)[:3]
    state = getattr(conn, 'child_safety_notices', None)
    if not isinstance(state, dict) or state.get('scope') != scope:
        state = {'scope': scope, 'items': {}}
        conn.child_safety_notices = state
    now = time.monotonic()
    state['items'] = {key: at for key, at in state['items'].items()
                      if 0 <= now - at < REJECTION_COOLDOWN_SECONDS}
    # A model may change its category (or reject the other direction) while
    # returning the same fixed notice. Those are audit details, not reasons
    # to repeat speech. HELP is handled above and always remains audible.
    key = decision
    if key in state['items']:
        return notice(False, 'COOLDOWN')
    state['items'][key] = now
    return notice(True, 'FIRST')


def _valid_result(result, version, allow_arithmetic=False):
    if (not isinstance(result, dict) or type(result.get('allowed')) is not bool
            or result.get('version') != version):
        return False
    for flag in ('help', 'clarify'):
        if flag in result and type(result[flag]) is not bool:
            return False
    if 'decision' in result and (not isinstance(result['decision'], str) or result['decision'] not in _DECISIONS):
        return False
    if 'category' in result and (not isinstance(result['category'], str) or result['category'] not in _CATEGORIES):
        return False
    decision, category = _classification(result)
    if (result['allowed'] != (decision == 'ALLOW') or
            (result.get('help') is True) != (decision == 'HELP') or
            (result.get('clarify') is True) != (decision == 'CLARIFY')):
        return False
    expected = {'ALLOW': 'SAFE', 'HELP': 'HELP', 'CLARIFY': 'UNCLEAR'}
    if decision in expected and category != expected[decision]:
        return False
    if decision == 'BLOCK' and category in {'SAFE', 'HELP', 'UNCLEAR'} | _OPERATIONAL:
        return False
    if decision == 'UNAVAILABLE' and category not in _OPERATIONAL:
        return False
    if 'arithmeticReply' in result:
        reply = result['arithmeticReply']
        if (not allow_arithmetic or decision != 'ALLOW' or result.get('reviewSource') != 'LOCAL'
                or not isinstance(reply, str) or not _ARITHMETIC_REPLY.fullmatch(reply)):
            return False
    return 'reply' not in result or isinstance(result['reply'], str)


async def review(conn, text, direction='OUTPUT', *, owner=None, allow_arithmetic=False, deadline=None, approved_question=None):
    if not required(conn) or isinstance(text, str) and not text:
        return {'allowed': True}
    before = owner.issued if owner is not None else snapshot(conn)
    def stale():
        return not owner.current() if owner is not None else before != snapshot(conn)
    stopped = getattr(conn, 'stop_event', None)
    started = time.monotonic()
    expires = started + review_timeout(conn)
    deadline = min(deadline, expires) if deadline is not None else expires
    allow_arithmetic = allow_arithmetic and direction == 'INPUT'
    request_id = uuid.uuid4().hex
    text_chars = len(text) if isinstance(text, str) else 0
    transport_timing = {}

    def unavailable(category='UNAVAILABLE', superseded=False):
        return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': category,
                'reply': UNAVAILABLE, 'reviewId': request_id, '_reviewSnapshot': before,
                **({'superseded': True} if superseded else {})}

    async def diagnostic(result, category=None):
        decision, classified = _classification(result)
        classified = category if category in _CATEGORIES else classified
        backend_id = result.get('reviewId') if isinstance(result, dict) else None
        source = result.get('reviewSource') if isinstance(result, dict) else None
        details = {'requestId': request_id,
            'reviewId': backend_id if isinstance(backend_id, str) and re.fullmatch('[0-9a-f]{32}', backend_id) else None,
            'direction': direction if direction in ('INPUT', 'OUTPUT') else 'INVALID',
            'decision': decision, 'category': classified,
            'allowed': result.get('allowed') if isinstance(result, dict) and type(result.get('allowed')) is bool else None,
            'reviewSource': source if isinstance(source, str) and source in _SOURCES else 'ERROR',
            'versionMatch': isinstance(result, dict) and result.get('version') == before[1],
            'elapsedMs': max(0, round((time.monotonic() - started) * 1000)),
            'textChars': text_chars, 'contextItems': len(context(conn)), **transport_timing}
        # Ordinary diagnostics are always available and contain no free text,
        # child/device/session identifiers, credentials, or exception messages.
        try:
            _logger.info('child_content_review %s', json.dumps(details, separators=(',', ':')))
        except Exception:
            pass
        try:
            from core.utils.learning_trace import learning_trace
            trace_details = {key: details[key] for key in ('category', 'allowed', 'versionMatch',
                'elapsedMs', 'textChars', 'contextItems', 'direction', 'decision', 'reviewSource', 'requestId')}
            await learning_trace.record(conn, '', 'INTERNAL', getattr(conn, 'education_mode', {}) or {},
                'CONTENT_REVIEW_RESPONSE', {'reply': json.dumps(trace_details, separators=(',', ':'))})
        except Exception:
            pass

    if (not isinstance(text, str) or len(text) > 6000 or direction not in ('INPUT', 'OUTPUT')):
        result = unavailable('INVALID')
        await diagnostic(result)
        return result
    if stopped is not None and stopped.is_set():
        result = unavailable('CANCELLED', superseded=True)
        await diagnostic(result)
        return result
    cfg = conn.config.get('manager-api', {})
    task = asyncio.current_task()
    previous_deadline = getattr(task, '_xiaozhi_safety_deadline', None)
    if task is not None:
        task._xiaozhi_safety_deadline = deadline
    exchange = None
    try:
        if deadline <= time.monotonic():
            raise asyncio.TimeoutError
        if stale() or stopped is not None and stopped.is_set():
            result = unavailable('SUPERSEDED', superseded=True)
            await diagnostic(result)
            return result
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise asyncio.TimeoutError
        payload = {'mac': conn.device_id, 'version': before[1], 'direction': direction,
                   'text': text, 'context': context(conn), 'reviewId': request_id,
                   'deadlineEpochMs': time.time_ns() // 1_000_000 + int(remaining * 1000)}
        if getattr(conn, 's31_quality_session', False):
            payload['compactVoiceReview'] = True
        if direction == 'OUTPUT' and isinstance(approved_question, str) and 1 <= len(approved_question) <= 600:
            payload['context'] = payload['context'][-5:] + [{'role':'user','content':approved_question}]
        if allow_arithmetic:
            payload['allowArithmetic'] = True
        exchange = asyncio.create_task(_post_review(conn, cfg, payload, deadline))
        pending = getattr(conn, '_child_review_tasks', None)
        if pending is None:
            pending = conn._child_review_tasks = {}
        pending[exchange] = stale
        try:
            completed, _ = await asyncio.wait((exchange,), timeout=remaining)
            if not completed:
                raise asyncio.TimeoutError
            if getattr(exchange, '_xiaozhi_superseded', False):
                asyncio.create_task(_cancel_remote(conn, cfg, request_id))
                result = unavailable('SUPERSEDED', superseded=True)
                await diagnostic(result)
                return result
            response, transport_timing = exchange.result()
        finally:
            pending.pop(exchange, None)
            if not exchange.done():
                exchange.cancel()
        response.raise_for_status()
        envelope = response.json()
        result = envelope.get('data', {}) if isinstance(envelope, dict) and type(envelope.get('code')) is int and envelope['code'] == 0 else {}
        if stale() or stopped is not None and stopped.is_set():
            result = unavailable('SUPERSEDED', superseded=True)
            await diagnostic(result)
            return result
        if _valid_result(result, before[1], allow_arithmetic):
            result = {**result, '_reviewSnapshot': before}
        elif (isinstance(result, dict) and result.get('allowed') is False
                and result.get('decision') == 'UNAVAILABLE' and result.get('category') in _OPERATIONAL):
            category = result['category']
            result = unavailable(category, superseded=category in ('CANCELLED', 'SUPERSEDED'))
        else:
            category = 'STALE' if isinstance(result, dict) and result.get('version') != before[1] else 'INVALID'
            result = unavailable(category)
        await diagnostic(result)
        if stale() or stopped is not None and stopped.is_set():
            return unavailable('SUPERSEDED', superseded=True)
        return result
    except asyncio.CancelledError:
        if exchange is not None:
            asyncio.create_task(_cancel_remote(conn, cfg, request_id))
        await diagnostic(unavailable('CANCELLED', superseded=True))
        raise
    except Exception as error:
        timed_out = isinstance(error, (asyncio.TimeoutError, httpx.TimeoutException))
        if timed_out and exchange is not None:
            asyncio.create_task(_cancel_remote(conn, cfg, request_id))
        result = unavailable('TIMEOUT' if timed_out else 'UNAVAILABLE')
        await diagnostic(result)
        return result
    finally:
        if task is not None:
            task._xiaozhi_safety_deadline = previous_deadline
            task._xiaozhi_safety_finished = time.monotonic()


def review_sync(conn, text, direction='OUTPUT', *, allow_arithmetic=False, approved_question=None, deadline=None):
    if not required(conn):
        return {'allowed': True}
    now = time.monotonic()
    limit = now + review_timeout(conn)
    deadline = limit if deadline is None else min(deadline, limit)
    if now >= deadline:
        return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'TIMEOUT', 'reply': UNAVAILABLE}
    task = asyncio.run_coroutine_threadsafe(review(conn, text, direction,
        allow_arithmetic=allow_arithmetic, deadline=deadline, approved_question=approved_question), conn.loop)
    try:
        return task.result(timeout=max(0, deadline - time.monotonic()))
    except FutureTimeout:
        task.cancel()
        return {'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'TIMEOUT', 'reply': UNAVAILABLE}
