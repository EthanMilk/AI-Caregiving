"""Family-bound pet policy and acknowledged virtual feeding, never model-owned rewards."""
import asyncio
import json
import re
import time
import uuid
import unicodedata
import httpx
from core.utils.learning_trace import learning_trace


_GAME_FAILURE_REASONS = {
    '知识游戏准备中，请稍后再试': 'GAME_BUSY',
    '游戏请求标识无效': 'INVALID_GAME_REQUEST',
    '当前设置暂停了知识游戏，可以直接学习': 'GAME_NOT_ALLOWED',
    '知识上下文已变化，请重新开始': 'KNOWLEDGE_CONTEXT_CHANGED',
    '孩子的设备绑定已变化，请刷新后重试': 'BINDING_CHANGED',
    '请家长先开启学习与模型处理授权': 'LEARNING_CONSENT_REQUIRED',
    '本次知识互动已取消或切换': 'GAME_TURN_CHANGED',
    '年级设置已变化，请重新选择知识点开始互动': 'GRADE_CHANGED',
    '互动题目暂不可用': 'CHALLENGE_UNAVAILABLE',
    '知识来源需要有效的设置版本': 'KNOWLEDGE_VERSION_REQUIRED',
    '知识内容过长，请选一个小知识点': 'KNOWLEDGE_REFERENCE_TOO_LONG',
    '这个内容不适合当前知识互动': 'KNOWLEDGE_REFERENCE_REJECTED',
    '这次知识题暂时无法核对，可以直接学习或稍后重试': 'KNOWLEDGE_PLANNING_UNAVAILABLE',
    '这次没有完整的知识题，可以直接继续学习': 'KNOWLEDGE_STEPS_INCOMPLETE',
    '知识步骤已变化，请重新选择': 'KNOWLEDGE_STEP_CHANGED',
    '这个小挑战不适合当前设置，可以换个知识点': 'CHALLENGE_CONTENT_REJECTED',
    '这次题目暂时无法核对，请稍后重试': 'CHALLENGE_REVIEW_UNAVAILABLE',
    '设置已变化，请重新开始知识互动': 'GAME_SETTINGS_CHANGED',
    '这份知识课程不属于当前孩子与年龄段': 'KNOWLEDGE_SCOPE_MISMATCH',
}


def _diagnostic_number(value):
    if type(value) is str and re.fullmatch(r'-?[0-9]{1,10}', value):
        value = int(value)
    return value if type(value) is int and -(2**31) <= value < 2**31 else None


def _game_failure_details(error, response=None, result=None):
    # Export only fixed categories and bounded numbers. Never retain an error
    # message, request/reference, response body, URL or authentication material.
    if response is None and isinstance(error, httpx.HTTPStatusError):
        response = error.response
    status = _diagnostic_number(getattr(response, 'status_code', None))
    status = status if status is not None and 100 <= status <= 599 else None
    if result is None and isinstance(error, httpx.HTTPStatusError):
        try:
            if len(response.content) <= 16384:
                result = response.json()
        except Exception:
            pass
    payload = result if type(result) is dict else {}
    message = payload.get('msg')
    reason = _GAME_FAILURE_REASONS.get(message, 'UNKNOWN') if type(message) is str else 'UNKNOWN'
    kind = ('HTTP' if isinstance(error, httpx.HTTPStatusError) else
            'TRANSPORT' if isinstance(error, httpx.TransportError) else
            'MANAGER' if type(result) is dict and result.get('code') != 0 else 'LOCAL')
    name = type(error).__name__
    return {'endpoint': 'game', 'failureType': kind,
            'exceptionType': name if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}', name) else 'Exception',
            'httpStatus': status, 'managerCode': _diagnostic_number(payload.get('code')),
            'reason': reason}


async def request(conn, endpoint, body):
    config = conn.config.get('manager-api', {})
    base, secret = str(config.get('url', '')).rstrip('/'), config.get('secret')
    if not base or not secret:
        raise ValueError('PET_CONFIGURATION_UNAVAILABLE')
    response = result = None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(85 if endpoint == 'game' else 5, connect=1), trust_env=False) as client:
            response = await client.post(base + '/pet/runtime/' + endpoint, json=body,
                                        headers={'Authorization': 'Bearer ' + secret})
            response.raise_for_status()
            result = response.json()
            if result.get('code') != 0:
                raise ValueError('PET_REQUEST_FAILED')
            return result.get('data', {})
    except Exception as error:
        if endpoint == 'game':
            try:
                error._pet_game_failure = _game_failure_details(error, response, result)
            except Exception:
                pass  # Diagnostic extraction must not replace the original failure.
        raise


def current(conn, generation):
    stopped = getattr(conn, 'stop_event', None)
    return (generation == getattr(conn, 'pet_input_generation', 0)
            and not (stopped is not None and stopped.is_set()))


async def _request_game(conn, body, action, generation):
    try:
        return await request(conn, 'game', body)
    except Exception as error:
        if current(conn, generation):
            try:
                details = dict(getattr(error, '_pet_game_failure', None) or _game_failure_details(error))
                details['action'] = action if action in {'START_GAME', 'FEED_KNOWLEDGE'} else 'UNKNOWN'
                await learning_trace.record(conn, '', 'INTERNAL', {}, 'PET_GAME_REQUEST_FAILED',
                                            {'reply': json.dumps(details, ensure_ascii=True)})
            except Exception:
                pass  # Trace failures must preserve the existing safe reply path.
        raise


def text_allowed(conn, text):
    settings = getattr(conn, 'pet_settings', {})
    patterns = [settings.get('corePattern', '')]
    patterns += [settings.get('topicPatterns', {}).get(k, '') for k in settings.get('blockedTopics', [])]
    try:
        normalized = re.sub(r'[\s，,、\u200b-\u200f\ufeff]', '', unicodedata.normalize('NFKC', text))
        return not any(p and (re.search(p, text) or re.search(p, normalized)) for p in patterns)
    except (TypeError, re.error):
        return False


def reply_policy(text):
    # Fixed pet replies also bypass the model's first-segment filter. Remove
    # conversational acknowledgements here, without rewriting book passages.
    text = re.sub(r'^(?:(?:好的?|好呀|好啊|好嘞|没问题|当然可以|可以的?|收到|我愿意|愿意)(?:[，,。.!！\s]+|$))+', '', text.lstrip())
    policy = {'protected': True, 'record': False, 'petReply': True, 'forcedReply': text}
    if not text:
        policy['silent'] = True
    return policy


def rejection_policy(approval, direction='OUTPUT'):
    """Keep review decisions for the common notice path; never carry a card."""
    approval = dict(approval) if isinstance(approval, dict) else {'allowed': False}
    notice = approval.get('reply')
    if not isinstance(notice, str) or not notice.strip():
        notice = '这次内容暂时无法核对，请稍后再试。'
    approval['reply'] = notice
    return {**reply_policy(notice), 'reviewRejection': approval, 'reviewDirection': direction}


def clear_session_context(conn, *, drop_learning=False):
    # Clear only this connection's transient context. Persisted, approved
    # growth memories and learning/observation records are untouched.
    conn.monitor_history = []
    conn.monitor_replay = None
    conn.child_safety_context = []
    conn.child_safety_key = None
    conn.pet_knowledge_reference = None
    if drop_learning:
        try:
            from core.utils.lesson_reconnect import lesson_reconnect
            lesson_reconnect.discard(conn)
        except Exception:
            # Optional position hints must never block fixed safety guidance.
            # A bundle without this helper has no cross-socket hints to erase.
            pass
        conn.education_generation = getattr(conn, 'education_generation', 0) + 1
        conn.education_mode = {}
        conn.last_education_card = None
        conn.pet_saved_mode = {}
        conn.pet_saved_card = None
        conn.pet_saved_policy_version = None
        conn.pet_visible_challenge = ''
        conn.pet_card_active = False


def valid_pet_name(name):
    if not isinstance(name, str) or not name.strip():
        return False
    try:
        return (len(name) <= 16 and len(name.encode('utf8')) <= 48
                and not any(ord(c) < 32 or ord(c) == 127 for c in name))
    except UnicodeError:
        return False


async def start_reminder_playback(conn):
    """Enter output mode without inventing a child's STT utterance."""
    from core.handle.sendAudioHandle import send_tts_message
    from core.handle.educationHandle import _rpc
    fields = ('monitor_generation', 'audio_input_generation', 'pet_input_generation',
              'last_voice_activity_time')
    before = tuple(getattr(conn, field, 0) for field in fields)
    def current():
        return (not conn.stop_event.is_set() and not conn.client_abort
                and before == tuple(getattr(conn, field, 0) for field in fields)
                and not getattr(conn, 'client_have_voice', False))
    # A learning card can survive standby/reconnection and cover normal TTS
    # text. Release its LCD overlay before the authorized system reminder.
    # Keep the learning context so a later explicit resume can reopen it.
    if not current():
        return False
    await _rpc(conn, 'self.education.clear_card', {})
    if not current():
        return False
    await asyncio.wait_for(send_tts_message(conn, 'start'), timeout=1)
    if not current():
        return False
    conn.client_is_speaking = True
    return True


async def rpc(conn, name, arguments):
    client = getattr(conn, 'mcp_client', None)
    if client is None or not await client.is_ready():
        return {'status': 'NOT_STARTED'}
    request_id = await client.get_next_id()
    future = asyncio.get_running_loop().create_future()
    await client.register_call_result_future(request_id, future)
    try:
        await conn.websocket.send(json.dumps({'type': 'mcp', 'payload': {'jsonrpc': '2.0',
            'id': request_id, 'method': 'tools/call', 'params': {'name': name, 'arguments': arguments}}}))
        result = await asyncio.wait_for(future, 4)
        if isinstance(result, dict) and result.get('isError'):
            return {'status': 'NOT_STARTED'}
        if not isinstance(result, dict):
            return {'status': 'UNKNOWN'}
        for item in result.get('content', []):
            if item.get('type') == 'text':
                value = json.loads(item.get('text', '{}'))
                if isinstance(value, dict):
                    return value
        return {'status': 'UNKNOWN'}
    except asyncio.CancelledError:
        raise
    except Exception:
        return {'status': 'UNKNOWN'}
    finally:
        await client.cleanup_call_result(request_id)


async def display_name_capable(conn):
    """Discover an optional user-only capability outside the model tool cache."""
    client = getattr(conn, 'mcp_client', None)
    tools = getattr(client, 'tools', {})
    if not isinstance(tools, dict):
        return False
    if any(t.get('name') == 'self.pet.set_name' for t in tools.values() if isinstance(t, dict)):
        return True
    cached = getattr(conn, 'pet_name_capable', None)
    if cached is not None:
        return cached
    if not callable(getattr(client, 'is_ready', None)) or not await client.is_ready():
        return False
    cursor = None
    try:
        async def discover():
            nonlocal cursor
            for _ in range(16):
                request_id = await client.get_next_id()
                future = asyncio.get_running_loop().create_future()
                await client.register_call_result_future(request_id, future)
                try:
                    params = {'withUserTools': True}
                    if cursor:
                        params['cursor'] = cursor
                    await conn.websocket.send(json.dumps({'type': 'mcp', 'payload': {
                        'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/list', 'params': params}}))
                    page = await future
                finally:
                    await client.cleanup_call_result(request_id)
                if not isinstance(page, dict) or not isinstance(page.get('tools'), list):
                    return None
                if any(isinstance(t, dict) and t.get('name') == 'self.pet.set_name' for t in page['tools']):
                    return True
                cursor = page.get('nextCursor')
                if not cursor:
                    return False
            return None
        found = await asyncio.wait_for(discover(), .8)
        if found is not None:
            conn.pet_name_capable = found
        return bool(found)
    except Exception:
        return False


async def sync_pet_display_name(conn, settings, generation):
    """An optional display capability; never speaks or changes parent settings."""
    if not current(conn, generation):
        return
    name = (settings.get('petName') if settings.get('bound') is True
            and settings.get('allowed') is True and settings.get('petFeaturesAllowed') is not False else '学习伙伴')
    if (not valid_pet_name(name)
            or getattr(conn, 'pet_display_name', None) == name):
        return
    try:
        if not await display_name_capable(conn) or not current(conn, generation):
            return
        result = await asyncio.wait_for(rpc(conn, 'self.pet.set_name', {'name': name}), .8)
        if current(conn, generation) and result.get('petName') == name:
            conn.pet_display_name = name
    except Exception:
        # A display update must not prevent a child's request or a revocation.
        return


async def feed(conn, item, generation):
    feed_id = item['id']
    body = {'mac': conn.device_id, 'feedId': feed_id}
    # Unknown delivery is queried, never replayed. A duplicate reservation has
    # the same id on both sides, including after a network reconnect.
    if item.get('status') in {'STARTED', 'UNKNOWN'}:
        response = await rpc(conn, 'self.pet.status', {'feed_id': feed_id})
    else:
        response = await rpc(conn, 'self.pet.feed', {'feed_id': feed_id, 'food': item['foodId']})
    state = response.get('status', 'UNKNOWN')
    conn.logger.bind(tag=__name__).info('Pet animation acknowledgement: status={}', state)
    if state == 'STARTED':
        accepted = await request(conn, 'receipt', {**body, 'status': 'STARTED'})
        if accepted.get('status') in {'NOT_STARTED', 'INTERRUPTED'}:
            await rpc(conn, 'self.pet.cancel', {'feed_id': feed_id})
            return {'superseded': True}
        for _ in range(30):
            if not current(conn, generation):
                response = await rpc(conn, 'self.pet.cancel', {'feed_id': feed_id})
                state = response.get('status', 'UNKNOWN')
                break
            await asyncio.sleep(.2)
            response = await rpc(conn, 'self.pet.status', {'feed_id': feed_id})
            state = response.get('status', 'UNKNOWN')
            if state != 'STARTED':
                break
        else:
            state = 'UNKNOWN'
    if state not in {'COMPLETED', 'NOT_STARTED', 'INTERRUPTED'}:
        state = 'UNKNOWN'
    result = await request(conn, 'receipt', {**body, 'status': state})
    conn.logger.bind(tag=__name__).info('Pet animation receipt: status={}; current={}', state, current(conn, generation))
    if not current(conn, generation):
        return {'superseded': True}
    if state == 'UNKNOWN' and item.get('status') in {'STARTED', 'UNKNOWN'}:
        return {'superseded': True}  # Background reconciliation is silent.
    if state == 'COMPLETED':
        return {'feedCompleted': True, 'feedReceipt': result}
    return reply_policy({'NOT_STARTED': '这次投喂没有开始，食物已保留。',
        'INTERRUPTED': '投喂已停止，可以继续聊天或学习。',
        'UNKNOWN': '这次投喂结果还需要核对，先保留待确认状态，不重复投喂。'}[state])


def _knowledge_state(conn, owner, state, reason, retryable=False, attempt=0):
    if getattr(conn, 'pet_knowledge_operation', None) is owner:
        conn.pet_knowledge_state = {'state': state, 'reason': reason, 'retryable': bool(retryable),
            'attempt': attempt, 'feedId': owner['feedId']}


async def prepare_feed_knowledge(conn, item, result, generation, owner=None):
    owner = owner or {'feedId': item['id']}
    if getattr(conn, 'pet_knowledge_operation', None) is None:
        conn.pet_knowledge_operation = owner
    _knowledge_state(conn, owner, 'PREPARING', 'PREPARING')
    if not result.get('challengeId') and result.get('learningAvailable') is not True:
        _knowledge_state(conn, owner, 'FAILED', 'AUTHORIZATION_REQUIRED')
        return reply_policy(result.get('reply') or '投喂已完成。知识互动尚未启用，可以继续使用已授权的聊天或学习。')
    if not result.get('challengeId'):
        body = {'mac': conn.device_id, 'feedId': item['id'], 'eventId': item['id']}
        if item.get('petVersion') is not None:
            body['version'] = item['petVersion']
        if item.get('gameToken'):
            body['gameToken'] = item['gameToken']
        # Feeding starts from reviewed static material, not a new model game
        # invented from the preceding conversation. The manager still reviews it.
        for attempt in range(2):
            try:
                result = await _request_game(conn, body, 'FEED_KNOWLEDGE', generation)
            except Exception as error:
                details = getattr(error, '_pet_game_failure', {})
                reason = details.get('reason', 'TRANSPORT_UNCONFIRMED')
                _knowledge_state(conn, owner, 'UNCONFIRMED', reason, False, attempt + 1)
                return reply_policy('知识准备的服务结果尚未确认，可以说查看知识准备；投喂不会重放，也不会再次扣除食物。')
            state = result.get('knowledgeState', 'READY' if result.get('challengeId') else 'FAILED')
            _knowledge_state(conn, owner, state, result.get('knowledgeReason', state),
                             result.get('knowledgeRetryable') is True, result.get('knowledgeAttempt', attempt + 1))
            if (state == 'FAILED' and result.get('knowledgeRetryable') is True and attempt == 0
                    and current(conn, generation) and getattr(conn, 'pet_knowledge_operation', None) is owner):
                await asyncio.sleep(.25)
                continue
            break
    if not current(conn, generation) or getattr(conn, 'pet_knowledge_operation', None) is not owner:
        return {'superseded': True}
    if not result.get('challengeId'):
        return reply_policy(result.get('reply') or '知识准备尚未完成，可以说查看知识准备。')
    from core.utils.child_safety import review as review_content
    approval = await review_content(conn, result.get('text', '') + result.get('reply', ''))
    if not current(conn, generation) or approval.get('superseded'):
        return {'superseded': True}
    if approval.get('allowed') is not True:
        _knowledge_state(conn, owner, 'FAILED', 'SAFETY_REJECTED')
        return rejection_policy(approval)
    if not await show_challenge(conn, result, generation):
        if not current(conn, generation):
            return {'superseded': True}
        _knowledge_state(conn, owner, 'FAILED', 'DISPLAY_UNCONFIRMED', True)
        return reply_policy('题目已准备，但设备未确认显示。可以说查看知识准备；投喂不会重复。')
    _knowledge_state(conn, owner, 'READY', 'READY')
    return reply_policy(result.get('text') or result.get('reply') or '题目已显示，可以作答、请求提示或退出游戏。')


def cancel_feed_knowledge(conn):
    task = getattr(conn, 'pet_knowledge_task', None)
    if task is not None and task is not asyncio.current_task() and not task.done():
        task.cancel()


def start_feed_knowledge(conn, item, result, generation):
    cancel_feed_knowledge(conn)
    owner = {'feedId': item['id']}
    conn.pet_knowledge_operation = owner
    async def run():
        try:
            policy = await prepare_feed_knowledge(conn, item, result, generation, owner)
            if current(conn, generation) and not policy.get('superseded') and getattr(conn, 'pet_knowledge_operation', None) is owner:
                from core.handle.receiveAudioHandle import startToChat
                await startToChat(conn, '', monitor_policy=policy)
        except asyncio.CancelledError:
            _knowledge_state(conn, owner, 'CANCELLED', 'CANCELLED')
            try:
                await asyncio.wait_for(request(conn, 'status', {'mac': conn.device_id, 'active': False,
                    'cancelGameEventId': item['id'], 'gameToken': item.get('gameToken')}), 2)
            except Exception:
                pass
            raise
        except Exception:
            _knowledge_state(conn, owner, 'FAILED', 'PREPARATION_UNAVAILABLE', True)
            if current(conn, generation) and getattr(conn, 'pet_knowledge_operation', None) is owner:
                from core.handle.receiveAudioHandle import startToChat
                await startToChat(conn, '', monitor_policy=reply_policy('知识准备未完成，可以说查看知识准备。投喂记录已保留。'))
    conn.pet_knowledge_task = asyncio.create_task(run())


async def release_display_for_feed(conn, generation):
    from core.handle.educationHandle import stop_reading_access, _rpc
    from core.handle.deviceVoiceHandle import release_camera_for_handoff
    if not current(conn, generation):
        return False
    try:
        camera_released = await asyncio.wait_for(release_camera_for_handoff(conn, timeout=2.0), 2.5)
    except asyncio.CancelledError:
        raise
    except Exception:
        camera_released = False
    if not current(conn, generation):
        return False
    if camera_released is not True:
        conn.pet_feed_failure = 'CAMERA_UNCONFIRMED'
        return False
    # Preserve the saved lesson, but detach its display and delivery watcher.
    # Resuming is an explicit later action, never an automatic cached replay.
    if not getattr(conn, 'pet_card_active', False) and not getattr(conn, 'pet_display_handoff_pending', False):
        conn.pet_saved_card = getattr(conn, 'last_education_card', None)
        conn.pet_saved_mode = getattr(conn, 'education_mode', {})
        conn.pet_saved_policy_version = getattr(conn, 'pet_settings', {}).get('version')
    conn.pet_display_handoff_pending = True
    conn.pet_saved_requires_explicit = True
    conn.education_suspended_mode = (getattr(conn, 'education_mode', {})
                                     or getattr(conn, 'education_suspended_mode', {}))
    stop_reading_access(conn)
    conn.reading_delivery = None
    conn.book_confirmation_delivery = None
    conn.education_mode = {}
    conn.pet_card_active = False
    conn.pet_visible_challenge = ''
    try:
        cleared = await asyncio.wait_for(_rpc(conn, 'self.education.clear_card', {}), 2)
    except asyncio.CancelledError:
        raise
    except Exception:
        cleared = False
    if not current(conn, generation):
        return False
    if cleared is True:
        conn.last_education_card = None
        return True
    conn.pet_feed_failure = 'DISPLAY_UNCONFIRMED'
    return False


def start_feed(conn, item, generation):
    previous = getattr(conn, 'pet_feed_task', None)
    previous_owner = getattr(conn, 'pet_feed_operation', None)
    if (previous is not None and not previous.done() and previous_owner
            and previous_owner.get('feedId') == item['id'] and previous_owner.get('generation') == generation):
        return previous
    if previous_owner and previous_owner.get('feedId') == item['id'] and previous_owner.get('dispatched'):
        item = {**item, 'status': 'UNKNOWN'}
    owner = {'feedId': item['id'], 'generation': generation, 'dispatched': item.get('status') in {'STARTED', 'UNKNOWN'}}
    conn.pet_feed_operation = owner
    conn.pet_feed_active = True
    conn.pet_feed_failure = None
    async def run():
        try:
            if previous is not None and not previous.done():
                previous.cancel()
                try:
                    # gather converts the old task's cancellation into a result;
                    # cancellation of this new owner still propagates normally.
                    await asyncio.wait_for(asyncio.shield(asyncio.gather(previous, return_exceptions=True)), 2.5)
                except asyncio.TimeoutError:
                    conn.pet_feed_failure = 'PREVIOUS_FEED_UNCONFIRMED'
                    raise RuntimeError('PREVIOUS_FEED_UNCONFIRMED')
                if previous_owner:
                    await request(conn, 'receipt', {'mac': conn.device_id, 'feedId': previous_owner['feedId'],
                        'status': 'UNKNOWN' if previous_owner.get('dispatched') else 'NOT_STARTED'})
            if not current(conn, generation):
                raise asyncio.CancelledError()
            if not await release_display_for_feed(conn, generation):
                raise RuntimeError(conn.pet_feed_failure or 'DISPLAY_UNCONFIRMED')
            owner['dispatched'] = True
            policy = await feed(conn, item, generation)
            if policy.get('feedCompleted') and current(conn, generation):
                # The animation lease ends here; a slow model cannot occupy it.
                if getattr(conn, 'pet_feed_operation', None) is owner:
                    conn.pet_feed_active = False
                start_feed_knowledge(conn, item, policy['feedReceipt'], generation)
                return
            if current(conn, generation) and not policy.get('superseded'):
                from core.handle.receiveAudioHandle import startToChat
                await startToChat(conn, '', monitor_policy=policy)
        except asyncio.CancelledError:
            # The animation may already have started. Never refund an
            # uncertain result or queue the same food again on reconnection.
            try:
                if owner['dispatched']:
                    await asyncio.wait_for(rpc(conn, 'self.pet.cancel', {'feed_id': item['id']}), 1)
                await asyncio.wait_for(request(conn, 'receipt', {'mac': conn.device_id,
                    'feedId': item['id'], 'status': 'UNKNOWN' if owner['dispatched'] else 'NOT_STARTED'}), 1)
            except Exception:
                pass
            raise
        except Exception:
            conn.logger.bind(tag=__name__).warning('Pet feeding awaits reconciliation; no automatic replay')
            try:
                await request(conn, 'receipt', {'mac': conn.device_id, 'feedId': item['id'],
                    'status': 'UNKNOWN' if owner['dispatched'] else 'NOT_STARTED'})
            except Exception:
                pass
            if current(conn, generation) and getattr(conn, 'pet_feed_operation', None) is owner:
                from core.handle.receiveAudioHandle import startToChat
                await startToChat(conn, '', monitor_policy=reply_policy('设备尚未确认交出画面，这次没有宣称投喂成功。食物及投喂状态已保留供核对。'))
        finally:
            if getattr(conn, 'pet_feed_operation', None) is owner:
                conn.pet_feed_active = False
    conn.pet_feed_task = asyncio.create_task(run())
    return conn.pet_feed_task


def cancel_game(conn):
    task = getattr(conn, 'pet_game_task', None)
    if task is not None and task is not asyncio.current_task() and not task.done():
        task.cancel()


def start_game(conn, body, settings, generation, input_text):
    owner = {'feedId': body.get('feedId', ''), 'eventId': body['eventId']}
    conn.pet_knowledge_operation = owner
    _knowledge_state(conn, owner, 'PREPARING', 'PREPARING')
    async def run():
        try:
            for attempt in range(2):
                result = {**settings, **await _request_game(conn, body, 'START_GAME', generation)}
                _knowledge_state(conn, owner, result.get('knowledgeState', 'READY' if result.get('challengeId') else 'FAILED'),
                    result.get('knowledgeReason', 'PREPARATION_UNAVAILABLE'), result.get('knowledgeRetryable') is True, result.get('knowledgeAttempt', attempt + 1))
                if (not body.get('statusOnly') and result.get('knowledgeState') == 'FAILED'
                        and result.get('knowledgeRetryable') is True and attempt == 0 and current(conn, generation)):
                    await asyncio.sleep(.25)
                    continue
                break
            if not current(conn, generation):
                return
            trace_result = result
            if result.get('challengeId'):
                from core.utils.child_safety import review as review_content
                approval = await review_content(conn, result.get('text', '') + result.get('reply', ''))
                if not current(conn, generation) or approval.get('superseded'):
                    return
                if approval.get('allowed') is not True:
                    _knowledge_state(conn, owner, 'FAILED', 'SAFETY_REJECTED')
                    policy = rejection_policy(approval)
                    trace_result = {'reply': policy['forcedReply']}
                elif await show_challenge(conn, result, generation):
                    _knowledge_state(conn, owner, 'READY', 'READY')
                    policy = reply_policy(result.get('text') or result.get('reply', ''))
                else:
                    _knowledge_state(conn, owner, 'FAILED', 'DISPLAY_UNCONFIRMED', True)
                    policy = reply_policy('题目已准备，但设备尚未确认显示，可以说查看知识准备。')
            else:
                policy = reply_policy(result.get('reply') or '知识准备状态尚未确认，可以说查看知识准备。')
            if not current(conn, generation):
                return
            await learning_trace.record(conn, input_text, 'AUDIO', getattr(conn, 'education_mode', {}),
                                        'PET_POLICY_REPLY', trace_result)
            from core.handle.receiveAudioHandle import startToChat
            await startToChat(conn, '', monitor_policy=policy)
        except asyncio.CancelledError:
            _knowledge_state(conn, owner, 'CANCELLED', 'CANCELLED')
            try:
                await asyncio.wait_for(request(conn, 'status', {'mac': conn.device_id, 'active': False,
                    'expectedChildId': settings['childId'], 'cancelGameEventId': body['eventId'],
                    'gameToken': body.get('gameToken')}), 5)
            except Exception:
                pass
            raise
        except Exception:
            _knowledge_state(conn, owner, 'UNCONFIRMED', 'TRANSPORT_UNCONFIRMED')
            if current(conn, generation):
                from core.handle.receiveAudioHandle import startToChat
                await startToChat(conn, '', monitor_policy=reply_policy('知识准备结果尚未确认，可以说查看知识准备，已完成的投喂不会重放。'))
    conn.pet_game_task = asyncio.create_task(run())


async def pause_for_status_recheck(conn):
    """Stop protected output while authorization is unknown; retain position."""
    generation=getattr(conn,'pet_input_generation',0)
    cancel_game(conn)
    cancel_feed_knowledge(conn)
    feed=getattr(conn,'pet_feed_task',None)
    if feed is not None and feed is not asyncio.current_task() and not feed.done():
        feed.cancel()
    from core.handle.abortHandle import handleAbortMessage
    from core.handle.deviceVoiceHandle import stop_camera_preview
    from core.handle.educationHandle import _rpc
    await handleAbortMessage(conn)
    if not current(conn,generation):return
    await asyncio.wait_for(stop_camera_preview(conn),2)
    if not current(conn,generation):return
    cleared=await asyncio.wait_for(_rpc(conn,'self.education.clear_card',{}),2)
    if current(conn,generation) and not cleared:
        raise RuntimeError('PET_STATUS_PAUSE_UNCONFIRMED')
    if current(conn,generation):conn.last_education_card=None


async def verified_status(conn,body,generation):
    """A transient transport failure pauses, then needs a fresh bounded check.

    No cached permission authorizes output during recovery. Explicit denial,
    invalid responses and exhausted retries retain the fail-closed behavior.
    """
    for attempt in range(3):
        try:
            value=await asyncio.wait_for(request(conn,'status',body),6)
            if not isinstance(value,dict) or type(value.get('bound')) is not bool:
                raise ValueError('PET_STATUS_INVALID')
            if value['bound'] is not True:
                raise ValueError('PET_STATUS_UNBOUND')
            if type(value.get('allowed')) is not bool or value.get('version') is None:
                raise ValueError('PET_STATUS_INVALID')
            if current(conn,generation):
                if getattr(conn,'pet_status_pending',False):
                    conn.logger.bind(tag=__name__).info('Pet status verification recovered')
                conn.pet_status_pending=False
            return value
        except (httpx.TransportError,asyncio.TimeoutError) as error:
            if not current(conn,generation):
                return None
            if attempt==0:
                conn.pet_status_pending=True
                try:
                    await pause_for_status_recheck(conn)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    raise error
            if attempt==2:
                raise
            if not current(conn,generation):
                return None
            conn.logger.bind(tag=__name__).info('Pet status temporarily unavailable; retry={}, type={}',attempt+1,type(error).__name__)
            await asyncio.sleep(.25)


async def heartbeat(conn):
    try:
        while not conn.stop_event.is_set():
            await asyncio.sleep(20)
            active = (getattr(conn, 'client_is_speaking', False)
                      or time.time() * 1000 - getattr(conn, 'last_voice_activity_time', 0) <= 5000)
            generation = getattr(conn, 'pet_input_generation', 0)
            monitor_generation = getattr(conn, 'monitor_generation', 0)
            old = getattr(conn, 'pet_settings', {})
            reminder_ready = bool(old.get('allowed') and not old.get('educationOnly') and not active and reminder_idle(conn))
            value = await verified_status(conn, {'mac': conn.device_id, 'sessionId': conn.session_id,
                                                   'active': active, 'reminderReady': reminder_ready,
                                                   'reminderVersion': old.get('version')},generation)
            # A status poll must never replace settings from an input that arrived while it was in flight.
            if not current(conn, generation):
                continue
            old = getattr(conn, 'pet_settings', {})
            newly_denied = old.get('allowed', True) and not value.get('allowed', True)
            identity_changed = old.get('childId') is not None and old.get('childId') != value.get('childId')
            if old.get('version') != value.get('version') or identity_changed or newly_denied:
                cancel_game(conn)
                from core.handle.deviceVoiceHandle import stop_camera_preview
                await stop_camera_preview(conn)
                if not current(conn,generation):
                    continue
                conn.pet_input_generation = getattr(conn, 'pet_input_generation', 0) + 1
                invalidated_generation=conn.pet_input_generation
                from core.handle.abortHandle import handleAbortMessage
                await handleAbortMessage(conn)
                if not current(conn,invalidated_generation):
                    continue
                from core.handle.educationHandle import _rpc
                conn.education_generation = getattr(conn, 'education_generation', 0) + 1
                conn.education_mode = {}
                conn.last_education_card = None
                await _rpc(conn, 'self.education.clear_card', {})
                if not current(conn,invalidated_generation):
                    continue
                if newly_denied and value.get('reply'):
                    from core.handle.sendAudioHandle import send_display_message
                    await send_display_message(conn, value['reply'])
            conn.pet_settings = value
            name_generation = getattr(conn, 'pet_input_generation', 0)
            await sync_pet_display_name(conn, value, name_generation)
            if not current(conn, name_generation):
                continue
            pending = value.get('feed')
            if (pending and value.get('allowed', True) and not value.get('educationOnly') and not getattr(conn, 'pet_feed_active', False)
                    and not getattr(conn, 'client_is_speaking', False)):
                conn.pet_input_generation = getattr(conn, 'pet_input_generation', 0) + 1
                start_feed(conn, pending, conn.pet_input_generation)
            elif (reminder_ready and value.get('allowed') and old.get('version') == value.get('version')
                  and monitor_generation == getattr(conn, 'monitor_generation', 0) and reminder_idle(conn)):
                reminder = value.get('reminder', {})
                reminder_id = reminder.get('id')
                if isinstance(reminder_id, str) and re.fullmatch('[a-f0-9]{32}', reminder_id):
                    claimed = await request(conn, 'reminder', {'mac': conn.device_id, 'id': reminder_id})
                    if (not current(conn, generation) or not reminder_idle(conn)
                            or monitor_generation != getattr(conn, 'monitor_generation', 0)
                            or not claimed.get('allowed') or claimed.get('version') != value.get('version')):
                        continue
                    reminder = claimed.get('reminder', {})
                    if reminder.get('id') != reminder_id:
                        continue
                if reminder.get('reply'):
                    from core.handle.monitorHandle import chat_with_monitor
                    from core.utils.turn_dispatcher import submit_monitor_turn
                    conn.client_abort = False
                    conn.monitor_generation = monitor_generation + 1
                    policy = {**reply_policy(reminder['reply']), 'childId': value['childId'],
                              'version': value['version'] if value.get('standalone') else value.get('monitorVersion'),
                              'preserveContext': True}
                    if reminder_id:
                        policy['petReminderId'] = reminder_id
                    if not await start_reminder_playback(conn):
                        continue
                    if reminder_id:
                        policy['petReminderStartSent'] = True
                    submit_monitor_turn(conn, chat_with_monitor, policy, conn.monitor_generation)
    except asyncio.CancelledError:
        raise
    except Exception as error:
        # A protected connection must not continue after its permissions become unverifiable.
        if not conn.stop_event.is_set():
            from core.utils.device_diagnostics import diagnostic
            conn.diagnostic_close_reason = 'AUTH_UNAVAILABLE'
            diagnostic(conn, 'fault', 'POLICY_UNAVAILABLE')
            conn.logger.bind(tag=__name__).warning('Pet status verification failed; type={}', type(error).__name__)
            from core.utils.connection_cleanup import close_connection
            await close_connection(conn)


def reminder_idle(conn):
    recognized = getattr(conn, 'recognized_turn_dispatcher', None)
    monitor = getattr(conn, 'monitor_turn_dispatcher', None)
    return (time.monotonic() >= getattr(conn, 'direct_wake_quiet_until', 0)
            and getattr(conn, 'tts', None) is not None
            and not getattr(conn,'pet_status_pending',False)
            and not getattr(conn, 'client_have_voice', False)
            and not getattr(conn, 'client_is_speaking', False)
            and not getattr(conn, 'pet_feed_active', False)
            and not getattr(conn, 'pet_card_active', False)
            and not getattr(conn, 'education_mode', {})
            and not (recognized and (recognized.active is not None or recognized.pending))
            and not (monitor and (monitor.workers or monitor.pending)))


async def prepare_pet_turn(conn, text, dictionary_intent=False, control_context=None, input_review=None):
    if not getattr(conn, 'read_config_from_api', False) or getattr(conn, 'need_bind', True) or not hasattr(conn, 'config'):
        return None
    # The first speaker-labelled turn keeps metadata for ordinary dialogue.
    # Device actions must match the utterance, never that JSON envelope.
    if isinstance(text, str) and text.lstrip().startswith('{'):
        try:
            envelope = json.loads(text)
            if isinstance(envelope, dict) and isinstance(envelope.get('content'), str):
                text = envelope['content']
        except (ValueError, TypeError):
            pass
    conn.pet_input_generation = getattr(conn, 'pet_input_generation', 0) + 1
    conn.education_generation = getattr(conn, 'education_generation', 0) + 1
    generation = conn.pet_input_generation
    if input_review is not None:
        input_review.advance(text, 3)
    cancel_game(conn)
    if not re.fullmatch(r'(?:请)?(?:查看知识准备|知识准备状态|重试知识题)[。！？!?]*', str(text).strip()):
        cancel_feed_knowledge(conn)
    from core.handle.deviceVoiceHandle import camera_stop_requested
    if camera_stop_requested(text):
        return {'protected': True, 'record': False, 'controlReply': True,
                'deviceAction': {'kind': 'CAMERA_STOP'}, 'inputText': text}
    if re.fullmatch(r'(?:请|先|帮我)?(?:关机|待机|结束聊天|停一下|暂停记录|停止记录)(?:吧|一下)?[。！？!?]*', str(text).strip()):
        return None
    try:
        body = {'mac': conn.device_id, 'sessionId': conn.session_id,
                'eventId': uuid.uuid4().hex, 'text': str(text)[:2000],
                'visibleChallengeId': getattr(conn, 'pet_visible_challenge', '') if getattr(conn, 'pet_card_active', False) else ''}
        from core.utils.device_control_context import valid_control_context
        if valid_control_context(control_context):
            body['controlContext'] = control_context
        if dictionary_intent:
            body['dictionaryIntent'] = True
        result = await request(conn, 'gate', body)
        if not current(conn, generation):
            return {'superseded': True}
        if (isinstance(result,dict) and result.get('bound') is True
                and type(result.get('allowed')) is bool and result.get('version') is not None):
            conn.pet_status_pending=False
        conn.pet_settings = result
        from core.utils.lesson_reconnect import lesson_reconnect
        if result.get('identityConfirmationRequired') or result.get('identityConfirmed'):
            clear_session_context(conn, drop_learning=True)
        elif lesson_reconnect.after_fresh_gate(conn, result):
            conn.logger.bind(tag=__name__).info('Lesson position recovered after fresh authorization')
        await sync_pet_display_name(conn, result, generation)
        if not current(conn, generation):
            return {'superseded': True}
        if not result.get('bound'):
            return None
        if getattr(conn, 'pet_policy_task', None) is None or conn.pet_policy_task.done():
            conn.pet_policy_task = asyncio.create_task(heartbeat(conn))
        if result.get('emergency'):
            from core.handle.monitorHandle import prepare_monitor_turn
            return await prepare_monitor_turn(conn, text)
        if result.get('deviceAction', {}).get('kind') == 'CAMERA_STOP':
            return {'protected': True, 'record': False, 'controlReply': True,
                    'deviceAction': result['deviceAction'], 'inputText': text}
        from core.utils.child_safety import review as review_content, knowledge_reference
        if result.get('gameRequest'):
            reference = knowledge_reference(conn)
            body = {'mac': conn.device_id, 'eventId': result.get('gameEventId', body['eventId']), 'version': result.get('version'),
                    'expectedChildId': result['childId']}
            if result.get('gameToken'):
                body['gameToken'] = result['gameToken']
            if result.get('feedId'):
                body['feedId'] = result['feedId']
            if result.get('knowledgeStatusOnly') is True:
                body['statusOnly'] = True
            if reference:
                body['reference'] = reference
            start_game(conn, body, result, generation, text)
            return {'protected': True, 'record': False, 'petReply': True, 'silent': True, 'inputText': text}
        if result.get('leaveGame'):
            await restore_card(conn, resume=False)
        if result.get('foods') is not None:
            from core.handle.educationHandle import _rpc, bounded_card
            items = [f"{item['name']} {item['quantity']}份" for item in result['foods']]
            card = bounded_card({'id': uuid.uuid4().hex, 'title': '食物篮',
                'foods': result['foods'],
                'pages': ['\n'.join(items[:5]), '\n'.join(items[5:])],
                'detail': '学习获得食物 · 可说投喂苹果', 'autoCloseMs': 15000})
            await _rpc(conn, 'self.education.show_card', {'card': json.dumps(card, ensure_ascii=False)})
            if not current(conn, generation):
                return {'superseded': True}
        if result.get('restoreCard'):
            await restore_card(conn)
            if not current(conn, generation):
                return {'superseded': True}
        if result.get('challengeId'):
            approval = await review_content(conn, result.get('text', '') + result.get('reply', ''))
            if not current(conn, generation) or approval.get('superseded'):
                return {'superseded': True}
            if approval.get('allowed') is not True:
                return rejection_policy(approval)
            if not await show_challenge(conn, result, generation):
                if not current(conn, generation):
                    return {'superseded': True}
                return reply_policy('这次题目还未显示，可以直接继续学习。')
            if not current(conn, generation):
                return {'superseded': True}
        if result.get('feed'):
            reference = knowledge_reference(conn)
            result['feed']['petVersion'] = result.get('version')
            if reference:
                result['feed']['knowledgeReference'] = reference
            await learning_trace.record(conn, text, 'AUDIO', getattr(conn, 'education_mode', {}),
                                        'PET_FEED_RESERVED', result)
            start_feed(conn, result['feed'], generation)
            return {'protected': True, 'record': False, 'petReply': True, 'silent': True, 'inputText': text}
        if result.get('handled'):
            if result.get('allowed') is True and not result.get('challengeId') and not result.get('controlReply'):
                approval = await review_content(conn, result.get('reply', ''))
                if not current(conn, generation) or approval.get('superseded'):
                    return {'superseded': True}
                if approval.get('allowed') is not True:
                    return rejection_policy(approval)
            await learning_trace.record(conn, text, 'AUDIO', getattr(conn, 'education_mode', {}),
                                        'PET_POLICY_REPLY', result)
            policy = reply_policy(result.get('reply', '请稍后再试。'))
            if result.get('controlReply'):
                policy['controlReply'] = True
            if result.get('identityConfirmationRequired'):
                policy['clearLearningCard'] = True
            policy['inputText'] = result.get('inputText', text)
            return policy
        # Identity comes from the verified parent profile. A short name query
        # does not need a model request and must never invent a different pet.
        if (result.get('allowed') is True and result.get('petFeaturesAllowed') is not False and valid_pet_name(result.get('petName'))
                and re.fullmatch(r'(?:请问)?(?:你叫什么(?:名字)?|你的名字(?:是(?:什么|啥))?|你叫啥(?:名字)?)[呀啊呢吗嘛吧？?。！!]*', str(text).strip())):
            return {**reply_policy('我叫' + result['petName'] + '。'), 'clearLearningCard': True}
        if result.get('deviceAction') and result.get('standalone'):
            return {'protected': True, 'record': False, 'controlReply': True,
                    'petStandalone': True,
                    'childId': result['childId'], 'version': result['version'],
                    'deviceAction': result['deviceAction'], 'inputText': text}
        return None
    except asyncio.CancelledError:
        raise
    except Exception:
        if not current(conn, generation):
            return {'superseded': True}
        from core.utils.companion_emergency import fallback
        emergency = fallback(str(text))
        if emergency:
            return emergency
        return reply_policy('宠物设置暂时无法核对，请稍后再试。')


async def show_challenge(conn, result, generation):
    from core.handle.educationHandle import _rpc, bounded_card
    pages = [result['text'][i:i+88] for i in range(0, len(result['text']), 88)]
    if len(pages) > 8 or any(len(page.encode('utf8')) > 400 for page in pages):
        return False
    if not getattr(conn, 'pet_card_active', False) and not getattr(conn, 'pet_display_handoff_pending', False):
        conn.pet_saved_card = getattr(conn, 'last_education_card', None)
        conn.pet_saved_mode = getattr(conn, 'education_mode', {})
        conn.pet_saved_policy_version = getattr(conn, 'pet_settings', {}).get('version')
    conn.pet_visible_challenge = ''
    conn.education_mode = {}
    conn.pet_card_active = True
    card = bounded_card({'id': result['challengeId'], 'title': result['title'],
        'text': result['text'], 'pages': pages, 'detail': '可说退出游戏'})
    accepted = await _rpc(conn, 'self.education.show_card', {'card': json.dumps(card, ensure_ascii=False)})
    if not current(conn, generation):
        return False
    if accepted is not True:
        await restore_card(conn, resume=False)
        return False
    conn.pet_card_active = True
    conn.pet_display_handoff_pending = False
    conn.pet_visible_challenge = result['challengeId']
    return True


async def restore_card(conn, resume=True):
    conn.pet_visible_challenge = ''
    if not getattr(conn, 'pet_card_active', False):
        return
    from core.handle.educationHandle import _rpc
    if getattr(conn, 'pet_saved_requires_explicit', False):
        resume = False
    saved_mode = getattr(conn, 'pet_saved_mode', {})
    card = getattr(conn, 'pet_saved_card', None) if resume else None
    settings = getattr(conn, 'pet_settings', {})
    authorized = (not settings.get('bound') or (settings.get('educationAllowed') is True
                  and settings.get('version') == getattr(conn, 'pet_saved_policy_version', None)))
    if not authorized:
        card = None
        saved_mode = {}
    # Books and shelf contents can be withdrawn while the game is open.
    # Resume through the authorized reading endpoint; never replay cached text.
    reading = saved_mode.get('kind') in {'read', 'read-paused', 'library', 'book-confirm', 'book-options'}
    if reading or (card and card.get('reading')):
        card = None
    conn.pet_card_active = False
    conn.pet_saved_card = None
    conn.pet_saved_mode = {}
    conn.pet_saved_policy_version = None
    conn.pet_display_handoff_pending = False
    conn.pet_saved_requires_explicit = False
    if card:
        await _rpc(conn, 'self.education.show_card', {'card': json.dumps(card, ensure_ascii=False)})
    else:
        await _rpc(conn, 'self.education.clear_card', {})
    if resume and not reading:
        conn.education_mode = saved_mode
    else:
        conn.education_suspended_mode = saved_mode
        conn.education_mode = {}


def standalone_policy(conn, text, observation_pending=None):
    settings = getattr(conn, 'pet_settings', {})
    if settings.get('educationOnly') and settings.get('allowed', False):
        return reply_policy('当前已开启学习，可以查字、查词或开始课程；普通陪伴需要另行开启。')
    independent = (isinstance(observation_pending, dict)
                   and observation_pending.get('observationAwaitingAssent') is True
                   and observation_pending.get('silent') is True
                   and observation_pending.get('record') is False
                   and not any(observation_pending.get(key) for key in ('deviceAction', 'controlReply', 'closeAfterReply', 'identityConfirmationRequired', 'identityConfirmed'))
                   and observation_pending.get('childId') == settings.get('childId')
                   and observation_pending.get('version') == settings.get('monitorVersion')
                   and settings.get('companionAllowed') is True
                   and not settings.get('educationOnly'))
    if ((settings.get('standalone') or independent) and settings.get('bound') is True and settings.get('allowed') is True
            and settings.get('petFeaturesAllowed') is not False
            and not settings.get('identityConfirmationRequired') and not settings.get('identityConfirmed')):
        return {'protected': True, 'record': False, 'ephemeralChat': True,
                'childId': settings['childId'], 'version': settings['version'],
                'prompt': settings['prompt'], 'inputText': text}
    return None
