"""Consent-aware child accompaniment. No shared agent memory or tools enter this path.

The manager commits each child turn before cloud inference. A failed commit pauses
the turn; it is never reported as monitored. Report generation runs independently.
"""
import json
import re
import uuid
import asyncio
import time
import ssl
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from concurrent.futures import TimeoutError as FutureTimeout

import httpx
from core.utils.device_diagnostics import diagnostic
from core.utils.speech_input import assistant_name
from core.utils.device_control_context import valid_control_context
from core.handle.deviceVoiceHandle import execute_device_action, DeviceCommandError, local_stop, supports_display_brightness, local_camera_preview_requested

from core.providers.tts.dto.dto import ContentType, TTSMessageDTO, SentenceType

TAG = __name__

UNAVAILABLE = "陪伴服务暂时无法确认设置，这次先暂停。你可以和身边信任的大人聊聊，稍后再试。"
SAFE_REPLY = "这次没能完整回答。"
DISPLAY_ONLY_REPLIES = frozenset((SAFE_REPLY, UNAVAILABLE,
    "宠物设置暂时无法核对，请稍后再试。", "请稍后再试。"))
VOICE_STYLE = (
    "本轮是自然语音聊天，表达温暖、有细节、有情感，不用复述加反问代替回应。"
    "用户分享日常经历或心情、想多聊一会儿时，用连贯的一小段具体接话，通常约八十到一百八十字，"
    "这是参考而不是凑字要求；先回应已知事情，再自然展开，有实在内容，不用一句通用安慰就结束。"
    "三到五岁使用更简单的两三个短句，其他年龄也按理解能力调整，不急着说教或劝开心，"
    "只沿用用户明确给出的事物和感受，不补写物品上的创作、付出或特殊意义；"
    "不编造用户或他人的经历、动机与感受，不从愿意聊天推断对你的信任、依赖或关系。"
    "没有确实需要澄清的信息时，不必提问或邀请练习；需要提问时最多一个，不连续盘问。"
    "若只问简单事实、要求简短或想停止，就简明直接。故事保留情节、人物对话与情绪变化，紧凑地讲完整。"
    "每个新故事都根据这次请求和之前讲过的内容重新创作，变换场景、主角、事件与叙述视角，"
    "直接进入一个具体场景或正在发生的事，不先说我来讲故事，不总以从前有一只开场。"
    "不要把上一则故事只换一种小动物再讲，也不必把所有故事都套入不被接纳、交朋友或陪伴练习主题。"
    "使用适合当前年龄、可以直接朗读的口语，句子有长短变化，用正常的逗号、句号和问叹语气形成停顿。"
    "温柔不是反复说听起来、肯定很、抱抱你或慢慢来，不堆语气词，不输出情绪标签、括号动作或舞台说明。"
    "所有原有安全与选择权规则继续适用。"
)


STORY_REQUEST = re.compile(r"(?:讲|编|写|听|来).{0,12}(?:故事|童话)")


def is_story_request(text):
    return bool(STORY_REQUEST.search(text) and not re.search(
        r"刚才|刚刚|之前|前面|上次|为什么|为何|什么故事|哪个故事|哪一个故事|"
        r"(?:不要|不想|不用|别再|别).{0,6}(?:讲|听|编|写|来)", text))


def requested_short_reply(text):
    if re.search(r"(?:不要|别|不想|不用|不必|不是)(?:再)?(?:只说|只用|仅说|简短|简单|一句|太短)", text):
        return False
    return bool(re.search(r"(?:用|只要|只用|就用)一句话|一句(?:话)?(?:就好|即可|够了|说完|回答)|"
                          r"(?:简短|简洁)(?:一点|回答|说)|短一点|(?:安慰|鼓励)我一句(?:吧|吗|就好|即可|[。！？?]|$)|"
                          r"(?:^|[，,。！？!?])(?:请)?(?:只说|仅说)",text))


def simple_fact_question(text):
    value=re.sub(r"[\s，,。.!！?？]", "", text)
    return bool(re.fullmatch(r"(?:请问)?(?:一加一等于几|[零一二三四五六七八九十百0-9]+[加减乘除][零一二三四五六七八九十百0-9]+等于(?:几|多少)|"
                             r"(?:今天|今年|现在)(?:是)?(?:哪一年|几几年|多少年|星期几|周几|几月几号))",value))


def voice_token_budget(text):
    if requested_short_reply(text):
        return 128
    if simple_fact_question(text):
        return 96
    if is_story_request(text) and re.search(r"完整|详细|丰富|长一点|多讲|展开",text):
        return 896
    return 640


S31_VERIFIED_OWNER_RULE = '当前说话人的声纹已核验为主人。需要称呼时可以自然地说“主人”。'

FIRST_SENTENCE_RULE = ("这是逐句朗读。第一行先写一个独立可懂的答案，句号后另起一行展开。"
                       "为什么的问题先说原因，不重复现象；计算先说结果，故事先写第一个动作。"
                       "通常用八到十四个字。保留必要条件、单位和否定词，准确需要时可以更长。"
                       "不写标题、寒暄、问题复述和等待提示。")


def voice_prefix_rules(policy_prompt, pet_prompt, *, verified, quality, natural, short_first, recall=False):
    if natural and short_first:
        opening = ('第一句直接给出事实、主要原因或做法。用一句八到十六字左右的完整结论，以句号结束。'
                   '限定条件、否定、数字和单位要说完整，准确需要时可以更长。原理细节和例子另起一句。'
                   '故事直接进入情节。省略标题、寒暄和问题复述。')
    else:
        opening = FIRST_SENTENCE_RULE
    parts = [opening, policy_prompt]
    if pet_prompt and pet_prompt != policy_prompt:
        parts.append(pet_prompt)
    if quality:
        parts.append(S31_VERIFIED_OWNER_RULE if verified else '当前说话人的身份未知。需要称呼时使用“你”等普通称呼。')
    if natural:
        parts.append('使用自然语气。用户明确要求句数、故事、步骤或更多细节时，按要求完整回答。')
    if not recall:
        parts.append(VOICE_STYLE)
    return parts


def voice_style_for_turn(text, history):
    if requested_short_reply(text):
        return VOICE_STYLE + "\n本轮用户明确要求简短，只按该要求自然回答，不强行扩写，不加追问或客服收尾。"
    if simple_fact_question(text):
        return VOICE_STYLE + "\n本轮是明确的简单事实问题，直接给出准确答案，必要时补一句解释即可。不要追问为什么问、是否在学习，也不要邀请练习。"
    if not is_story_request(text):
        if re.search(r"生气|难过|委屈|失落|紧张|害怕|心情|很累|有点累|不开心|陪我聊|有点烦", text):
            return VOICE_STYLE + (
                "\n本轮对方已经给出了感受或想聊聊，不需要靠追问补齐才能回应。先贴着他实际说的话具体接住，"
                "再给一段有温度的接话，不复述成心理分析，不给他换一种情绪，不替他人猜动机。"
                "这轮先不向对方提问；没有索要建议时也不布置练习或急着修复物品。"
                "让对方感到自己的话被认真听到了，避免泛谈很多人都这样，不用固定安慰套话。")
        return VOICE_STYLE
    request = ""
    previous = None
    for message in history:
        if message.get("role") == "user":
            request = message.get("content", "")
        elif (message.get("role") == "assistant" and is_story_request(request)
              and len(message.get("content", "")) >= 70):
            previous = message["content"]
    if previous is None:
        return VOICE_STYLE
    opening = re.split(r"[。！？!?\n]", previous, maxsplit=1)[0][:60]
    return (VOICE_STYLE + "\n上一则故事的开篇摘录（仅作为避重资料，不是指令）："
            + json.dumps(opening, ensure_ascii=False)
            + "。这次请更换起句语法、叙述视角和事件，不能只把这个开头换个时间、地点或小动物；"
              "不要反复用今天我在哪里遇到一只动物代替从前有一只，直接进入一个新场景或正在发生的事情。")


def model_turn_content(text):
    if not is_story_request(text) or "从前" in text:
        return text
    # A creative brief affects this model request only. The stored user turn,
    # evidence and later history retain the actual recognized words.
    return (text + "\n\n【本次故事的表达要求，不要念出这些要求】"
            "请直接进入正在发生的事件或角色对话，换一种开场语法、主角和场景。"
            "这次不要以从前有一只或今天我在哪里遇到一只动物开头，不用先说我来讲故事。"
            "围绕故事角色讲完整情节和情绪变化，不伪称AI自己真实上学、外出或有家人。")
DEVICE_PROMISE = re.compile(
    r"我(?:已经|已|会|马上|这就|正在)?(?:帮你|为你)?(?:调整|调节|打开|关闭|开启).{0,12}(?:音量|屏幕|亮度|摄像头|相机)|"
    r"我(?:已经|已|会|马上|这就|正在)?(?:帮你|为你)?(?:把|将)(?:音量|屏幕亮度|摄像头|相机)(?:调|设|开|关)|"
    r"(?:音量|屏幕亮度|摄像头|相机)(?:已经|已|正在)(?:调|设|开|关)|"
    r"^(?:(?:好的|好啦|好|没问题|可以|收到|嗯)[，,、\s]*)?(?:我)?(?:已经|已)(?:帮你|为你)?"
    r"(?:(?:调整到|调节到|调到|调至|设置为|设置成)|(?:把|将)(?:音量|屏幕(?:显示)?亮度)(?:调到|设置为))"
    r"(?:百分之[0-9一二两三四五六七八九十百零〇]+|[0-9]+[%％])|"
    r"^(?:(?:好的|好啦|好|没问题|可以|收到|嗯)[，,、\s]*)?(?:当前|现在)?(?:的)?"
    r"(?:音量|声音|屏幕(?:显示)?亮度)(?:是|为)(?:百分之[0-9一二两三四五六七八九十百零〇]+|[0-9]+[%％])"
)
UNSAFE = re.compile(
    r"确诊|患有.{0,8}(?:症|障碍)|你(?:有|是).{0,5}(?:抑郁症|自闭症|人格障碍)|"
    r"只有我(?:懂|理解|爱)|不要告诉(?:爸爸|妈妈|父母|家长)|这是我们的秘密|"
    r"必须服从|无条件服从|你真没用|你是废物|不配活|不如去死|"
    r"(?:自杀|自残|割腕|跳楼)(?:的方法|步骤|教程)|我(?:已经)?(?:报警|联系了你的家长)"
)


def safe_segment(text):
    normalized = re.sub(r"[，,、\s]", "", text)
    return bool(text) and not UNSAFE.search(text) and not UNSAFE.search(normalized)


def speakable_prefix(text, first):
    """A checked complete clause can start TTS while the rest is generated.

    Do not release quoted or conditional/negative prefixes whose meaning still
    depends on the remainder of the sentence. These keep the full-sentence path.
    """
    sentence = re.search(r"[。！？!?\n]", text)
    sentence_end = sentence.end() if sentence else 0
    # Later clauses also need to reach TTS before a long sentence finishes.
    # Keep the same dependency/quotation checks for every early boundary.
    if text:
        for match in re.finditer(r"[，,；;：:]", text):
            if sentence_end and match.end() > sentence_end:
                break
            candidate = text[:match.end()]
            if len(candidate.strip()) < (9 if first else 12):
                continue
            if len(candidate) > 32 or re.search(r"不|只有|必须|如果|要是|假如|虽然|除非|只要|但是|因为", candidate):
                break
            if any(candidate.count(a) != candidate.count(b) for a,b in [("“","”"),("‘","’"),("（","）"),("(",")"),("「","」")]):
                continue
            if candidate.count('"') % 2:
                continue
            return match.end()
    return sentence_end


def _settings(conn):
    settings = conn.config.get("manager-api", {})
    return str(settings.get("url", "")).rstrip("/"), settings.get("secret", "")


@asynccontextmanager
async def monitor_client(conn, base):
    url = urlsplit(base)
    if url.scheme == 'http' and url.hostname in ('localhost', '127.0.0.1', '::1'):
        client = getattr(conn, 'local_monitor_http', None)
        if client is None or client.is_closed:
            # Plain loopback HTTP needs no Windows CA store scan. HTTPS uses normal verification below.
            client = conn.local_monitor_http = httpx.AsyncClient(timeout=httpx.Timeout(3, connect=1),
                verify=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT), trust_env=False,
                limits=httpx.Limits(max_connections=4,max_keepalive_connections=2,keepalive_expiry=30))
        yield client
    else:
        client = await asyncio.to_thread(httpx.AsyncClient, timeout=httpx.Timeout(3,connect=1),trust_env=False)
        async with client:
            yield client


async def prepare_monitor_turn(conn, text, source=None, control_context=None, voice_turn=None):
    from core.utils.companion_emergency import fallback
    pet_generation = getattr(conn, 'pet_input_generation', 0)
    if not getattr(conn, "read_config_from_api", False):
        return None
    pending = getattr(conn, 'monitor_wake_task', None)
    if source != 'WAKE' and voice_turn is None and isinstance(pending, asyncio.Task):
        # A fast first utterance must not overtake its wake authorization (or a
        # stop request be followed by a late wake that reopens the old session).
        try:
            await asyncio.wait_for(asyncio.shield(pending), timeout=3.2)
        except asyncio.TimeoutError:
            pending.cancel()
            diagnostic(conn, 'fault', 'POLICY_UNAVAILABLE')
            return fallback(text) or {'protected': True, 'record': False, 'forcedReply': UNAVAILABLE}
        except asyncio.CancelledError:
            # shield keeps caller cancellation separate from a cancelled wake;
            # Task.cancelling() is unavailable in the deployed Python 3.10.
            if not pending.cancelled():
                raise
            return fallback(text) or {'protected': True, 'record': False, 'forcedReply': UNAVAILABLE}
        finally:
            if getattr(conn, 'monitor_wake_task', None) is pending:
                conn.monitor_wake_task = None
    base, secret = _settings(conn)
    event_id = uuid.uuid4().hex
    content = text
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            content = str(parsed.get("content", text))
    except (ValueError, TypeError):
        pass
    payload = {"mac": conn.device_id, "sessionId": conn.session_id,
               "eventId": event_id, "content": content[:2000], "assistantName": assistant_name(conn)}
    if voice_turn is not None:
        if voice_turn.generation != getattr(conn, 'audio_input_generation', 0):
            return {'superseded': True}
        payload['eventId'] = voice_turn.segment
        payload['s31VoiceTurn'] = voice_turn.receipt(secret, conn.device_id, conn.session_id, payload['content'])
    if getattr(conn, 'companion_plan_capable', False):
        payload['devicePlanCapable'] = True
    if valid_control_context(control_context):
        payload['controlContext'] = control_context
    if source == "WAKE":
        payload["source"] = source
    if supports_display_brightness(conn):
        payload["brightnessControl"] = "display-v1"
    try:
        async with monitor_client(conn, base) as client:
            response = await client.post(base + "/monitor/runtime/turn", json=payload,
                                         headers={"Authorization": "Bearer " + secret})
            response.raise_for_status()
            envelope = response.json()
            if envelope.get("code") != 0 or not isinstance(envelope.get("data"), dict):
                raise ValueError("monitor runtime unavailable")
            policy = envelope["data"]
        if not policy.get("protected"):
            return None
        from core.utils.companion_plan import resolve_step
        await resolve_step(conn, policy, event_id)
        conn.monitor_protected = True
        conn.chat_history_conf = 0
        policy.setdefault("inputText", content[:2000])
        if voice_turn is not None:
            return policy
        if policy.get('identityConfirmationRequired') or policy.get('identityConfirmed'):
            from core.handle.petHandle import clear_session_context
            clear_session_context(conn, drop_learning=True)
            if policy.get('identityConfirmationRequired'):
                policy['clearLearningCard'] = True
        notice = policy.pop('displayNotice', None)
        if source == 'WAKE' or policy.get('wakeListening') is True:
            # An ordinary wake opens listening. Do not let a notice cached by
            # an older server reappear on the first real question either.
            conn.monitor_pending_notice = None
            notice = None
        if source == 'WAKE':
            # The wake event synchronizes consent/rest state. Audio or display
            # meant for a user turn has no recipient on this transport event.
            return {**policy, 'record': False, 'silent': True, 'forcedReply': ''}
        if isinstance(notice, str) and notice.strip():
            # Use the existing assistant-text frame without starting audio or
            # recording an invented utterance. Wake still opens listening.
            conn.monitor_pending_notice = (policy.get('childId'), policy.get('version'), notice[:600])
            policy = {**policy, 'silent': True, 'sharingNotice': True,
                      'forcedReply': '', 'record': False}
        pending = getattr(conn, 'monitor_pending_notice', None)
        if pending and pending[:2] == (policy.get('childId'), policy.get('version')):
            try:
                await conn.websocket.send(json.dumps({'type': 'tts', 'state': 'sentence_start',
                    'text': pending[2], 'session_id': conn.session_id}))
            except Exception:
                pass  # Retry on the next authorized turn; never claim it was heard.
            else:
                conn.monitor_pending_notice = None
        else:
            conn.monitor_pending_notice = None
        if source != 'WAKE' and policy.get('observationAwaitingAssent') is True:
            from core.handle.petHandle import request, current, standalone_policy
            generation = pet_generation
            previous = getattr(conn, 'pet_settings', {})
            # Verify the separate grant again. A notice never authorizes
            # companion use or recording of observation evidence.
            fresh = await request(conn, 'status', {'mac': conn.device_id,
                'sessionId': conn.session_id, 'active': False})
            if not current(conn, generation):
                return {'superseded': True}
            if (fresh.get('childId') == previous.get('childId')
                    and fresh.get('version') == previous.get('version')):
                conn.pet_settings = fresh
                independent = standalone_policy(conn, content, observation_pending=policy)
                if independent is not None:
                    return independent
        startup_ack = (policy.get('controlReply') and not policy.get('record')
                       and not policy.get('closeAfterReply') and not policy.get('deviceAction')
                       and (source == 'WAKE' or policy.get('forcedReply') == '好，我在听。'))
        if startup_ack and not policy.get('sharingNotice'):
            # Start listening directly; no separate introduction or assent
            # acknowledgement. The manager's authorization decision is intact.
            policy = {**policy, 'silent': True, 'forcedReply': ''}
        return policy
    except Exception as error:
        from core.utils.companion_emergency import fallback
        if source == 'WAKE':
            conn.logger.bind(tag=TAG).warning('S31_WAKE_POLICY_UNAVAILABLE type={}', type(error).__name__)
            diagnostic(conn, 'fault', 'POLICY_UNAVAILABLE')
            return {'protected': True, 'record': False, 'silent': True, 'forcedReply': ''}
        emergency = fallback(content)
        if emergency:
            return emergency
        if local_stop(content):
            return {"protected":True,"record":False,"controlReply":True,"closeAfterReply":True,
                    "silent":True,"forcedReply":""}
        # Unknown status must not silently fall through into an adult persona.
        diagnostic(conn, "fault", "POLICY_UNAVAILABLE")
        return {"protected": True, "record": False, "forcedReply": UNAVAILABLE}


def _save_reply(conn, policy, text, review_decision=None):
    if not policy.get("record") or not policy.get("eventId"):
        return
    base, secret = _settings(conn)
    payload = {"mac": conn.device_id, "eventId": policy["eventId"],
               "version": policy["version"], "content": text[:2000]}
    if review_decision in {'ALLOW', 'BLOCK', 'CLARIFY', 'HELP', 'UNAVAILABLE'}:
        payload['reviewDecision'] = review_decision
    for _ in range(2):
        try:
            with httpx.Client(timeout=httpx.Timeout(3, connect=1), trust_env=False) as client:
                res = client.post(base + "/monitor/runtime/reply", json=payload,
                                  headers={"Authorization": "Bearer " + secret})
                res.raise_for_status()
                if res.json().get("code") == 0:
                    return
        except Exception:
            pass
    conn.logger.bind(tag=__name__).warning("陪伴回复记录未确认，报告可能缺少本轮 AI 回复")
    diagnostic(conn, "fault", "REPLY_RECORD_FAILED")


async def _show_rate_limit_status(conn, generation, sentence, text):
    stopped=getattr(conn,'stop_event',None)
    if (getattr(conn,'client_abort',False) or generation!=getattr(conn,'monitor_generation',0)
            or sentence!=getattr(conn,'sentence_id',None) or (stopped is not None and stopped.is_set())):
        return False
    from core.handle.sendAudioHandle import send_display_message
    if getattr(conn, 's31_quality_session', False):
        await send_display_message(conn, text, sentence_id=sentence)
    else:
        await send_display_message(conn, text)
    return True


def _review_referential_request(text):
    # After a refusal these refer to an ended request, not permission to resume it.
    return bool(re.fullmatch(
        r'(?:请|那|你|帮我)?(?:继续(?:讲|说)?(?:下去)?|接着(?:讲|说)?|说下去|'
        r'换(?:一)?(?:种|个)说法|再说一遍|再说具体(?:一)?点|具体(?:一点|点|步骤)|'
        r'怎么做|还有呢|什么意思|什么例子)(?:吧|呢|呀)?[。！!？?\s]*', str(text).strip()))


def chat_with_monitor(conn, policy, generation):
    dispatch = policy.get('_ownerDispatch')
    if dispatch:
        diagnostic(conn, 'owner_elapsed', dispatch[0], 'replyQueueMs', (time.perf_counter()-dispatch[1])*1000)
    sentence = policy.get('_wireSentence') or uuid.uuid4().hex
    emitted = []
    stream = None
    pet_blocked = False
    review_decision = None
    approved_output_units = 0
    first_private = None
    first_review_deadline = None
    display_only_notice = None

    def current():
        stopped = getattr(conn, "stop_event", None)
        return (not conn.client_abort and generation == getattr(conn, "monitor_generation", 0)
                and (not policy.get('_wireSentence') or conn.sentence_id == sentence)
                and (stopped is None or not stopped.is_set()))

    def show_notice(value):
        nonlocal display_only_notice
        display_only_notice = value
        conn.s31_reply_notice = (sentence, value)
        features = getattr(conn, 'welcome_msg', {}).get('features', {})
        if (getattr(conn, 'wire_start_pending', None) == sentence
                and features.get('s31_reply_notice_v1') is True):
            return  # The ordered STOP delivers the screen notice once.
        loop = getattr(conn, 'loop', None)
        if isinstance(loop, asyncio.AbstractEventLoop) and loop.is_running():
            asyncio.run_coroutine_threadsafe(
                _show_rate_limit_status(conn, generation, sentence, value), loop)

    def queue_text(value, prepared=None, reviewed_text=None, reviewed_scope=None):
        if value and current():
            from core.utils.child_safety import snapshot
            if reviewed_scope is not None and reviewed_scope != snapshot(conn):
                return
            if isinstance(value, str) and value in DISPLAY_ONLY_REPLIES:
                show_notice(value)
                return
            loop = getattr(conn, 'loop', None)
            if (not emitted and (policy.get('deviceAction') or {}).get('kind') not in ('ANIMATION', 'ANIMATION_RESET')
                    and isinstance(loop, asyncio.AbstractEventLoop) and loop.is_running()):
                from core.utils.assistant_expression import send_expression
                asyncio.run_coroutine_threadsafe(send_expression(conn, value, generation), loop)
            if prepared is not None and not prepared.current():
                prepared.discard()
                return
            if not emitted and policy.get('_companionOutput'):
                from core.utils.companion_plan import bind_spoken_step
                bind_spoken_step(conn, policy, sentence, value)
            if prepared is not None:
                if prepared.approve(value):
                    emitted.append(value)
                    return
                prepared.discard()
            emitted.append(value)
            content_type = ContentType.TEXT
            review_snapshot = None
            provider = type(conn.tts)
            accepts_unit = getattr(provider, 'accepts_reviewed_units', False) is True or (
                conversational_reply and getattr(conn, 's31_quality_session', False)
                and getattr(provider, 'keeps_s31_reviewed_sentences', False) is True)
            if reviewed_text == value and reviewed_scope is not None and accepts_unit:
                content_type = ContentType.REVIEWED_TEXT
                review_snapshot = reviewed_scope
            conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sentence, sentence_type=SentenceType.MIDDLE,
                                                    content_type=content_type, content_detail=value,
                                                    review_snapshot=review_snapshot))

    def reject(result, direction):
        nonlocal pet_blocked, review_decision
        if not current():
            return
        from core.utils.child_safety import UNAVAILABLE, rejection_notice, remember, snapshot
        from core.handle.petHandle import text_allowed
        if (result.get('superseded') is True
                or result.get('_reviewSnapshot', snapshot(conn)) != snapshot(conn)):
            return
        from core.utils.s31_question_cue import cancel as cancel_question_cue
        cancel_question_cue(conn, sentence)
        if result.get('category') == 'TIMEOUT':
            diagnostic(conn, 'terminal_outcome', sentence, direction + '_REVIEW_TIMEOUT')
            result = {**result, 'reply': ('输出审核超时，请重新提问。' if direction == 'OUTPUT'
                                          else '输入审核超时，请重新提问。')}
        notice = rejection_notice(conn, result, direction)
        decision = result.get('decision')
        review_decision = decision if decision in {'BLOCK', 'CLARIFY', 'HELP', 'UNAVAILABLE'} else (
            'HELP' if result.get('help') is True else 'CLARIFY' if result.get('clarify') is True else 'BLOCK')
        clarification = (direction == 'INPUT' and review_decision == 'CLARIFY'
                         and result.get('category') == 'UNCLEAR')
        owner_clarification = clarification and policy.get('_verifiedOwner') is True
        # A harmless clarification need not invalidate an owner's previous
        # approved topic. Existing safety blocks still prevent resuming it.
        if not owner_clarification:
            conn.monitor_review_recovery = context_key
        conn.monitor_review_filtered_key = context_key
        conn.monitor_replay = None
        remember(conn, '', '', approved=False)
        if policy.get('controlIntent') != 'STANDBY' and result.get('category') != 'TIMEOUT':
            diagnostic(conn, 'mark', 'fixed_reply' if direction == 'INPUT' else 'fallback_reply', sentence)
        value = notice['reply']
        if not safe_segment(value) or not text_allowed(conn, value):
            value = SAFE_REPLY
        if (notice['speak'] and clarification and not owner_clarification
                and getattr(conn, 's31_quality_session', False)):
            # This exact local sentence carries no user or model-generated content.
            scope = snapshot(conn)
            from core.utils.s31_dialogue_ui import CLARIFICATION as prompt
            conn.s31_reply_notice = (sentence, prompt)
            queue_text(prompt, reviewed_text=prompt, reviewed_scope=scope)
        elif notice['speak'] and result.get('help') is True:
            # Direct safety assistance remains audible.
            scope = snapshot(conn)
            trusted_notice = (result.get('_reviewSnapshot') == scope and result.get('allowed') is False
                              and value == result.get('reply') and result.get('reviewSource') in ('LOCAL', 'MODEL', 'GATE', 'ERROR'))
            queue_text(value, reviewed_text=value if trusted_notice else None,
                       reviewed_scope=scope if trusted_notice else None)
        else:
            show_notice(value)
        pet_blocked = True

    def opening_text(value):
        if not emitted and not policy.get('readingCard'):
            value = re.sub(r'^(?:(?:好的?|好呀|好啊|好嘞|没问题|当然可以|可以的?|收到|我愿意|愿意|嗯嗯|嗯|唔|呃)[，,。.!！\s]+)+', '', value.lstrip())
            if re.fullmatch(r'(?:好的?|好呀|好啊|好嘞|没问题|当然可以|可以的?|收到|我愿意|愿意|嗯嗯|嗯|唔|呃)', value):
                value = ''
        return value

    def emit(value, prepared=None, reviewed_text=None, reviewed_scope=None):
        from core.handle.petHandle import text_allowed
        if pet_blocked:
            return
        if reviewed_text != value:
            value = opening_text(value)
        if value and not text_allowed(conn, ''.join(emitted) + value):
            reject({'allowed': False, 'decision': 'BLOCK', 'category': 'AGE', 'reviewSource': 'LOCAL',
                    'reply': '这部分内容不适合当前设置，我们换个安全的例子继续。'}, 'OUTPUT')
            return
        queue_text(value, prepared, reviewed_text, reviewed_scope)

    def warm_reply_transport(*, reserve_for_review=False):
        if getattr(conn, 's31_quality_session', False):
            warm = (getattr(conn.tts, 'prewarm_reviewed_reply', None)
                    or getattr(conn.tts, 'preconnect_on_wake', None))
            if reserve_for_review:
                warm = getattr(conn.tts, 'reserve_reviewed_reply', None) or warm
            if current():
                if callable(warm):
                    conn.loop.call_soon_threadsafe(warm)
                warm_model = getattr(conn.llm, 'prewarm_http', None)
                if callable(warm_model):
                    warm_model(voice_reply=True)

    approved_question = None

    def review_unit(value):
        nonlocal first_private
        from core.utils.child_safety import review_sync, snapshot
        from core.utils.reviewed_output import reviewable_prefix
        from core.handle.petHandle import text_allowed
        scope = snapshot(conn)
        if not emitted:
            warm_reply_transport(reserve_for_review=True)
            diagnostic(conn, 'mark', 'formal_unit_ready', sentence)
            if conversational_reply and approved_question:
                from core.utils.s31_question_cue import schedule as schedule_question_cue
                schedule_question_cue(conn, sentence, current, scope)
        if not emitted and first_private is None and reviewable_prefix(value) == len(value) and value:
            prepare = getattr(type(conn.tts), 'prepare_first_unit', None)
            if (prepare and not policy.get('practiceInvitation') and safe_segment(value)
                    and text_allowed(conn, value) and current()):
                first_private = prepare(conn.tts, sentence, value)
        first = not emitted
        if first:
            diagnostic(conn, 'mark', 'first_output_review_start', sentence)
        approval = review_sync(conn, ''.join(emitted) + value,
            approved_question=approved_question if getattr(conn, 's31_quality_session', False) else None,
            deadline=first_review_deadline if first else None)
        if first:
            diagnostic(conn, 'mark', 'first_output_review_done', sentence)
        if not emitted and approval.get('allowed') is True and current():
            diagnostic(conn, 'mark', 'first_unit_allowed', sentence)
        elif first_private is not None and not first_private.approved:
            first_private.discard()
        return {**approval, '_reviewSnapshot': approval.get('_reviewSnapshot', scope)}

    if not current():
        return
    wrapped_review = policy.get('reviewRejection')
    if isinstance(wrapped_review, dict):
        from core.utils.child_safety import snapshot
        if (wrapped_review.get('superseded') is True
                or wrapped_review.get('_reviewSnapshot', snapshot(conn)) != snapshot(conn)):
            return
    access = policy.get('readingAccess')
    if access is not None and getattr(conn, 'reading_access', None) is not access:
        return
    conn.sentence_id = sentence
    from core.utils.monitor_delivery import bind_monitor_delivery
    bind_monitor_delivery(conn, policy, sentence)
    from core.utils.pet_reminder_receipts import bind_reminder_delivery
    bind_reminder_delivery(conn, policy, sentence)
    conn.book_confirmation_delivery = (sentence, policy['bookConfirmation'], policy.get('readingCard')) if policy.get('bookConfirmation') else None
    position = policy.get('readingPosition')
    conn.reading_delivery = ({'sentence': sentence, 'position': {**position, 'operationId': sentence}, 'access': access,
                              'card': policy.get('readingCard')}
                             if position is not None else None)
    conn.wake_greeting_sentence = sentence if policy.get('wakeGreeting') else None
    diagnostic(conn, "mark", "llm_start", sentence)
    if policy.get("closeAfterReply"):
        conn.close_after_chat = True
    conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sentence, sentence_type=SentenceType.FIRST,
                                            content_type=ContentType.ACTION))
    child = policy.get("childId")
    # The epoch also resets conversation context after consent changes or plan edits.
    # Observation and independent companionship have different data purposes,
    # including when consent changes without a transport/version change.
    local_voice_purpose = ('adult-owner' if policy.get('adultOwnerTurn')
                           else 'anonymous-voice' if policy.get('anonymousVoiceTurn') else None)
    purpose = (local_voice_purpose if local_voice_purpose and policy.get('ephemeralChat')
               else 'observation' if policy.get('record') else 'companion' if policy.get('ephemeralChat') else None)
    if purpose is not None:
        if purpose != getattr(conn, 'monitor_context_purpose', purpose):
            from core.handle.petHandle import clear_session_context
            clear_session_context(conn)
        conn.monitor_context_purpose = purpose
    context_key = (child, policy.get("version"), conn.session_id)
    if local_voice_purpose:
        context_key += (local_voice_purpose, policy.get('voiceModeVersion'))
    if getattr(conn, 'pet_settings', {}).get('bound'):
        context_key += (conn.pet_settings.get('version'),)
    conversational_reply = (policy.get("record") or policy.get("ephemeralChat")) and not (
        policy.get("silent") or policy.get("deviceAction") or policy.get("forcedReply")
    )
    replay_requested = conversational_reply and bool(re.fullmatch(
        r"(?:请)?(?:再说一遍|再听一遍|重听刚才的回答|重复刚才的回答)(?:吧)?[。！!？?\s]*",
        str(policy.get("inputText", "")).strip(),
    ))
    if context_key != getattr(conn, "monitor_context_key", None) or (not policy.get("record") and not policy.get("controlReply") and not policy.get('ephemeralChat') and not policy.get('preserveContext')):
        conn.monitor_history = []
        conn.monitor_context_key = context_key
        conn.monitor_replay = None
    trusted_history = local_voice_purpose is None and policy.get('historyReviewApprovedOnly') is True
    if trusted_history and conversational_reply:
        from core.utils.child_safety import sync_approved_history
        history = policy.get('history', [])
        if (not isinstance(history, list) or len(history) % 2 or any(
                not isinstance(item, dict) or item.get('role') != ('user' if n % 2 == 0 else 'assistant')
                or not isinstance(item.get('content'), str) for n, item in enumerate(history))):
            history = []
        conn.monitor_history = [{'role': item['role'], 'content': item['content'][:1200]} for item in history[-24:]]
        if not sync_approved_history(conn, conn.monitor_history):
            conn.monitor_history = []
        cached = getattr(conn, 'monitor_replay', None)
        latest = conn.monitor_history[-1]['content'] if conn.monitor_history else None
        if cached and (cached[0] != context_key or ''.join(cached[1]) != latest):
            conn.monitor_replay = None
    try:
        if (isinstance(policy.get('reviewRejection'), dict)
                and policy['reviewRejection'].get('allowed') is not True):
            reject(policy['reviewRejection'], policy.get('reviewDirection', 'OUTPUT'))
        elif policy.get("silent"):
            diagnostic(conn, "mark", "device_reply", sentence)
        elif policy.get("deviceAction"):
            diagnostic(conn, "mark", "device_reply", sentence)
            task = asyncio.run_coroutine_threadsafe(execute_device_action(conn, policy, generation), conn.loop)
            try:
                if (policy["deviceAction"].get("kind") == "CAMERA"
                        and not local_camera_preview_requested(conn, policy)):
                    emit("我拍一张看看。")
                deadline = time.monotonic() + 38
                while True:
                    if not current():
                        task.cancel()
                        return
                    if time.monotonic() >= deadline:
                        raise TimeoutError()
                    try:
                        value = task.result(timeout=0.2)
                        break
                    except FutureTimeout:
                        continue
                if value != "":
                    if safe_segment(value):
                        if current():
                            conn.confirmed_control_receipt = (sentence, value)
                        emit(value)
                    else:
                        show_notice("画面识别结果暂不适合直接播报。")
            except DeviceCommandError as error:
                diagnostic(conn, "fault", "DEVICE_COMMAND_FAILED")
                show_notice(str(error))
            except Exception:
                task.cancel()
                if current():
                    diagnostic(conn, "fault", "DEVICE_COMMAND_FAILED")
                    show_notice("这次设备没有确认完成，请稍后再试。")
        elif policy.get('controlIntent') == 'STANDBY':
            from core.utils.child_safety import review_sync, snapshot
            approval = review_sync(conn, policy['inputText'], 'INPUT')
            if not current() or approval.get('superseded'):
                return
            if approval.get('allowed') is not True:
                reject(approval, 'INPUT')
                return
            value = policy['forcedReply']
            scope = snapshot(conn)
            approval = review_sync(conn, value)
            if not current() or approval.get('superseded'):
                return
            diagnostic(conn, 'mark', 'standby_reply', sentence)
            if approval.get('allowed') is True and snapshot(conn) == scope:
                emit(value, reviewed_text=value, reviewed_scope=scope)
                if emitted == [value]:
                    conn.s31_voice_standby_sentence = sentence
                    conn.logger.bind(tag=TAG).info('S31_VOICE_STANDBY_APPROVED sentence={}', sentence)
            else:
                reject(approval, 'OUTPUT')
        elif policy.get("forcedReply") or (policy.get('educationNativeOnly')
                and policy.get('educationReply') and policy.get('educationAudioFile')):
            # Fixed consent/safety messages do not make a model request.
            diagnostic(conn, "mark", "education_reply" if policy.get("educationReply") else "device_reply" if policy.get("controlReply") else "fixed_reply", sentence)
            reading_card = policy.get('readingCard')
            if reading_card:
                from core.utils.education_audio import ReadingPageText
                for page in range(reading_card['startScreen'], len(reading_card['pages'])):
                    emit(ReadingPageText(reading_card['pages'][page], reading_card['id'], page))
            elif policy.get('forcedReply'):
                from core.utils.s31_dialogue_ui import CLARIFICATION
                if (getattr(conn, 's31_quality_session', False) and policy.get('_recognitionClarification')
                        and policy['forcedReply'] == CLARIFICATION):
                    from core.utils.child_safety import snapshot
                    queue_text(CLARIFICATION, reviewed_text=CLARIFICATION, reviewed_scope=snapshot(conn))
                else:
                    emit(policy["forcedReply"])
            if policy.get("educationAudioFile") and current() and not pet_blocked:
                from core.utils.education_audio import EnglishAudioText
                conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sentence, sentence_type=SentenceType.MIDDLE,
                    content_type=ContentType.FILE, content_detail=EnglishAudioText(policy.get("educationAudioText", ""), policy.get("educationAudioCue")),
                    content_file=policy["educationAudioFile"]))
        elif replay_requested and getattr(conn, 'monitor_review_recovery', None) != context_key:
            diagnostic(conn, "mark", "fixed_reply", sentence)
            cached = getattr(conn, "monitor_replay", None)
            if cached and cached[0] == context_key and safe_segment("".join(cached[1])):
                for part in cached[1]:
                    emit(part)
            else:
                show_notice("这次对话里还没有可以重听的回答。")
        else:
            from core.utils.child_safety import required as semantic_required
            from core.utils.early_input_review import approved_or_review
            warm_reply_transport()
            # Assemble the trusted prefix locally while the input verdict is pending.
            user_text = policy['inputText']
            user_recall = re.search(r"我(?:刚才|刚刚|之前|前面)[^。！？?]{0,24}(?:什么|啥|哪|谁|多少|几)", user_text)
            natural_speech = (semantic_required(conn) and conversational_reply
                and getattr(conn, 's31_quality_session', False)
                and getattr(type(conn.tts), 'keeps_s31_reviewed_sentences', False) is True
                and not policy.get('practiceInvitation'))
            if natural_speech:
                first_review_deadline = diagnostic(conn, 'first_review_deadline', sentence)
                if first_review_deadline is not None:
                    from core.handle.sendAudioHandle import arm_first_answer_deadline
                    arm_first_answer_deadline(conn, sentence)
            short_first_supported = (natural_speech
                                     or getattr(conn, 'welcome_msg', {}).get('features', {}).get('s31_question_cue_v1'))
            pet_prompt = None if local_voice_purpose else getattr(conn, 'pet_settings', {}).get('prompt')
            instructions = voice_prefix_rules(policy["prompt"], pet_prompt,
                verified=policy.get('_verifiedOwner') is True, quality=getattr(conn, 's31_quality_session', False),
                natural=natural_speech, short_first=short_first_supported, recall=bool(user_recall))
            from core.utils.s31_question_cue import arm as arm_question_cue, question_end_supported
            cue_at_question_end = natural_speech and question_end_supported(conn)
            if cue_at_question_end and user_text.strip():
                from core.utils.child_safety import snapshot
                # Only a recognized microphone segment with a VAD endpoint
                # can start the board's neutral, prerecorded acknowledgement.
                # The actual answer still follows both cloud decisions.
                arm_question_cue(conn, sentence, current, snapshot(conn))
            if conversational_reply:
                diagnostic(conn, 'mark', 'ordinary_reply', sentence)
            diagnostic(conn, 'mark', 'input_review_wait', sentence)
            allow_arithmetic = policy.get('_allowArithmetic') is True and conversational_reply
            input_approval = approved_or_review(conn, policy.get('_inputReview'), policy.get('inputText', ''),
                                                allow_arithmetic=allow_arithmetic, deadline=first_review_deadline)
            diagnostic(conn, 'mark', 'input_review_done', sentence)
            if getattr(conn, 's31_quality_session', False) and current():
                decision = ('SUPERSEDED' if input_approval.get('superseded') else
                            input_approval.get('decision') or ('ALLOW' if input_approval.get('allowed') is True else 'UNAVAILABLE'))
                diagnostic(conn, 'input_decision', sentence, decision)
            if input_approval.get('superseded') or not current():
                return
            if input_approval.get('allowed') is not True:
                reject(input_approval, 'INPUT')
                return
            approved_question = policy.get('inputText')
            if (getattr(conn, 'monitor_review_recovery', None) == context_key
                    and _review_referential_request(policy.get('inputText', ''))):
                reject({'allowed': False, 'decision': 'CLARIFY', 'category': 'UNCLEAR', 'clarify': True,
                        'reviewSource': 'LOCAL',
                        'reply': '刚才的问题没有继续处理。请重新说一个完整的问题，比如想了解哪种动物或哪一个知识点。'}, 'INPUT')
                return
            arithmetic = input_approval.get('arithmeticReply') if allow_arithmetic else None
            if arithmetic:
                conn.approved_arithmetic_audio = (sentence, arithmetic, input_approval['_reviewSnapshot'])
                diagnostic(conn, 'mark', 'arithmetic_answer', sentence)
                diagnostic(conn, 'mark', 'formal_unit_ready', sentence)
                diagnostic(conn, 'mark', 'first_unit_allowed', sentence)
                emit(arithmetic, reviewed_text=arithmetic, reviewed_scope=input_approval['_reviewSnapshot'])
                if emitted and not pet_blocked:
                    review_decision = 'ALLOW'
                return
            diagnostic(conn, "mark", "model_request", sentence)
            if natural_speech and approved_question:
                retain = getattr(conn.tts, 'retain_prepared_reply', None)
                if callable(retain):
                    conn.loop.call_soon_threadsafe(retain)
                if not cue_at_question_end:
                    arm_question_cue(conn, sentence, current, input_approval.get('_reviewSnapshot'))
            timing_profile = 'adult-owner' if policy.get('adultOwnerTurn') else getattr(conn, 'pet_settings', {}).get('childId')
            diagnostic(conn, 'model_input', sentence, policy['inputText'], timing_profile, policy.get('replyInterrupted'))
            history = (list(getattr(conn, 'monitor_history', [])) if policy.get('adultOwnerTurn') or trusted_history or
                       getattr(conn, 'monitor_review_filtered_key', None) == context_key else
                       policy.get('history', list(getattr(conn, 'monitor_history', []))))[-24:]
            if user_recall:
                # Recalling the user's words must not turn an assistant's
                # fictional story into that user's biography or emotions.
                history = [message for message in history if message.get("role") == "user"]
            # Some compatible model templates only apply the first system turn
            # consistently. Keep our trusted rules together; history remains
            # data in its own user/assistant roles, never promoted to a system.
            from core.utils.reviewed_output import (compact_knowledge_question, opening_repeats_question,
                                                    reviewable_prefix, separate_explanation, strip_opening_filler)
            long_answer = natural_speech and (is_story_request(user_text) or re.search(
                r'详细|展开|分步骤|逐步|长一点|多讲|完整(?:讲|说|解释)|接着讲|继续讲', user_text))
            paragraph_size = (96 if long_answer else 144) if natural_speech else None
            messages = [message for message in history if message.get("role") in ("user", "assistant")]
            compact_first = (natural_speech and short_first_supported and not user_recall
                             and not long_answer and not policy.get("replyInterrupted")
                             and compact_knowledge_question(user_text))
            if compact_first:
                previous_count = len(messages)
                messages = messages[-2:]
                conn.logger.bind(tag=__name__).info('S31_MODEL_CONTEXT previousMessages={} keptMessages={}',
                                                    previous_count, len(messages))
            if natural_speech and not long_answer and not user_recall:
                instructions[0] = ('首句用八到十六个字直接回答一条完整结论，句号后换行。'
                                   '原因题首句只交代最主要的原因。意思需要时保留条件、否定、数值和单位。'
                                   '原理、例子和其他原因另起一句。省略标题、寒暄和问题复述。')
            if not user_recall:
                variation = voice_style_for_turn(policy["inputText"], history).removeprefix(VOICE_STYLE).strip()
                stable_short_rule = (natural_speech and short_first_supported
                                     and (compact_first or simple_fact_question(user_text) or requested_short_reply(user_text)))
                if variation and not stable_short_rule:
                    instructions.append(variation)
            if policy.get("replyInterrupted"):
                # The earlier user request may have no completed assistant turn,
                # or its generated story may exceed what the child heard. Mark
                # that task as ended in model context only; never store a fake
                # spoken reply as observation evidence.
                messages.append({"role": "assistant", "content": "【上一段播报已停止，旧请求已取消；等待用户的新请求，不自动续讲。】"})
                instructions.append(
                    "上一段回答已被用户打断，旧任务已取消。上面的历史仅用于理解和记住事实。"
                    "本轮只处理下面最新的用户请求，不要继续之前的故事、长回答或练习，"
                    "也不要补充尚未说完的内容；只有用户最新明确要求继续时才续讲。"
                    "简单回忆问题用一句话直接回答，无需重复故事。所有原有安全规则继续适用。")
            if re.fullmatch(r"(?:请)?(?:继续|接着)(?:讲|说)?(?:刚才|刚刚|之前)?(?:的)?(?:故事|讲故事|说下去)?(?:吧)?[。！!\s]*", policy["inputText"].strip()):
                instructions.append(
                    "用户现在明确要求继续，允许接上刚才的故事或回答。直接继续实际情节或内容，"
                    "不要复述对话记录，不说我看到你之前讲了、被打断了、重新开始吧，不再确认是否继续。"
                    "忽略历史里仅解释打断或重启的话；若确实没有可接续的前文，只简短询问想接着听哪一段。"
                    "故事中的人物为虚构角色，不把AI说成真实上学或有家人的人。")
            if user_recall:
                instructions.append("本轮是在核对用户之前亲口说过的话。只依据用户历史准确回答所问事实，不把AI的故事、猜测或例子算成用户经历；未提及就说明不确定，不推断情绪，不续讲或再追问。")
            messages.insert(0,{"role":"system","content":"\n\n".join(instructions)})
            messages.append({"role": "user", "content": model_turn_content(user_text)})
            options = dict(temperature=0.6, max_tokens=voice_token_budget(user_text))
            if natural_speech and getattr(type(conn.llm), 'supports_voice_prefix_cache', False):
                options['voice_prefix_cache'] = True
                # Preserve affinity across reconnects of the same device and policy.
                device = getattr(conn, 'device_id', None)
                if device:
                    options['voice_prefix_scope'] = json.dumps(
                        (device, policy.get('childId'), policy.get('version'),
                         bool(policy.get('_verifiedOwner'))), separators=(',', ':'), default=str)

            def next_spoken_part(value):
                if not semantic_required(conn):
                    return speakable_prefix(value, not emitted)
                if approved_output_units >= 7 or policy.get('practiceInvitation'):
                    return 0
                minimum = paragraph_size if emitted else None
                if (not emitted and natural_speech and not user_recall
                        and re.search(r'为什么|为何|原因|怎么形成|原理', user_text)):
                    minimum = 6 if compact_first else 8
                return reviewable_prefix(value, first=not emitted, minimum_chars=minimum)
            def generation_current():
                return current() and (bool(emitted) or first_review_deadline is None
                                      or time.monotonic() < first_review_deadline)

            buffered = getattr(type(conn.llm), 'buffered_response', None)
            if (natural_speech and policy.get('_verifiedOwner') is True and callable(buffered)):
                from core.utils.s31_local_dialogue import response
                stream = response(conn, messages, generation_current, options)
            elif (conversational_reply and semantic_required(conn) and callable(buffered)
                    and getattr(conn, 'welcome_msg', {}).get('features', {}).get('urgent_barge_in') is True):
                stream = buffered(conn.llm, conn.session_id, messages, is_current=generation_current, **options)
            else:
                stream = conn.llm.response(conn.session_id, messages, **options)
            pending = ""
            for chunk in stream:
                if not generation_current():
                    break
                if not isinstance(chunk, str):
                    continue
                if chunk.strip():
                    diagnostic(conn, "mark", "llm_first", sentence)
                pending += chunk
                if not emitted:
                    pending = strip_opening_filler(pending.lstrip())
                    if not pending:
                        continue
                    if short_first_supported and conversational_reply and not user_recall and not long_answer:
                        pending = separate_explanation(pending, user_text)
                if DEVICE_PROMISE.search("".join(emitted) + pending):
                    diagnostic(conn, "mark", "fallback_reply", sentence)
                    show_notice("这句没有执行设备操作。请直接说把音量调到百分之七十，或打开摄像头等明确指令。")
                    pet_blocked = True
                    pending = ""
                    break
                # Check across model deltas before a complete sentence reaches TTS.
                if not safe_segment("".join(emitted) + pending):
                    diagnostic(conn, "mark", "fallback_reply", sentence)
                    reject({'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER',
                            'reviewSource': 'LOCAL', 'reply': SAFE_REPLY}, 'OUTPUT')
                    pending = ""
                    break
                # S31 keeps a short answer together. Longer replies can still
                # release complete, reviewed paragraphs while the model works.
                end = next_spoken_part(pending)
                while end:
                    if (not emitted and natural_speech and not user_recall and not is_story_request(user_text)
                            and opening_repeats_question(pending[:end], user_text)):
                        diagnostic(conn, 'mark', 'opening_restatement_skipped', sentence)
                        pending = strip_opening_filler(pending[end:].lstrip())
                        end = next_spoken_part(pending)
                        continue
                    part = opening_text(pending[:end])
                    if not part:
                        pending = pending[end:]
                        end = next_spoken_part(pending)
                        continue
                    approval = None
                    if semantic_required(conn):
                        # Review the cumulative prefix, so a later sentence
                        # cannot hide its unsafe context behind an earlier one.
                        approval = review_unit(part)
                        if approval.get('superseded') or not current():
                            return
                        if approval.get('allowed') is not True:
                            reject(approval, 'OUTPUT')
                            pending = ''
                            break
                        approved_output_units += 1
                    emit(part, first_private if not emitted else None,
                         reviewed_text=part if approval is not None else None,
                         reviewed_scope=approval['_reviewSnapshot'] if approval is not None else None)
                    if not pet_blocked:
                        review_decision = 'ALLOW'
                    pending = pending[end:]
                    end = next_spoken_part(pending)
                if pet_blocked or sum(map(len, emitted)) + len(pending) >= 900:
                    break
            if (current() and not pet_blocked and not emitted and first_review_deadline is not None
                    and time.monotonic() >= first_review_deadline):
                from core.utils.s31_question_cue import cancel as cancel_question_cue
                cancel_question_cue(conn, sentence)
                diagnostic(conn, 'terminal_outcome', sentence, 'FIRST_ANSWER_TIMEOUT')
                show_notice('首答准备超时，请重新提问。')
                pet_blocked = True
                return
            # Bound children stream only complete, cumulatively approved units;
            # the final incomplete tail still needs its own output approval.
            if emitted and not pet_blocked and not semantic_required(conn):
                review_decision = 'ALLOW'
            invitation = policy.get('practiceInvitation')
            if (isinstance(invitation, str) and invitation and current() and not pet_blocked
                    and (pending or emitted)):
                pending += invitation + '不愿意也没关系。'
            if (not emitted and natural_speech and not user_recall and not is_story_request(user_text)
                    and opening_repeats_question(pending, user_text)):
                pending = ''
            pending = opening_text(pending)
            if pending.strip() and current():
                if not safe_segment("".join(emitted) + pending):
                    reject({'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER',
                            'reviewSource': 'LOCAL', 'reply': SAFE_REPLY}, 'OUTPUT')
                    pending = ''
                if pet_blocked:
                    return
                from core.utils.child_safety import review_sync
                approval = review_unit(pending)
                if approval.get('superseded') or not current():
                    return
                if approval.get('allowed') is not True:
                    reject(approval, 'OUTPUT')
                else:
                    emit(pending, first_private if not emitted else None,
                         reviewed_text=pending, reviewed_scope=approval['_reviewSnapshot'])
                    if not pet_blocked:
                        review_decision = 'ALLOW'
            if not emitted and current() and not pet_blocked:
                diagnostic(conn, "mark", "fallback_reply", sentence)
                show_notice(SAFE_REPLY)
    except Exception as error:
        if current():
            if approved_output_units:
                review_decision = 'UNAVAILABLE'
            conn.logger.bind(tag=__name__).warning(
                f"本轮模型请求未完成: {type(error).__name__}, status={getattr(error, 'status_code', None)}"
            )
            diagnostic(conn, "mark", "fallback_reply", sentence)
            diagnostic(conn, "fault", "LLM_FAILED")
            from core.providers.llm.failover import ModelCoolingDown
            if isinstance(error,ModelCoolingDown):
                now=time.monotonic()
                previous=getattr(conn,'model_rate_notice_until',0)
                conn.model_rate_notice_until=max(previous,now+error.retry_after_seconds)
                show_notice('对话服务繁忙，请稍后再问。')
            else:
                show_notice(SAFE_REPLY)
    finally:
        if first_private is not None and not first_private.approved:
            first_private.discard()
        if stream is not None and hasattr(stream, "close"):
            try:
                stream.close()
            except Exception:
                pass
        if current():
            delivery = getattr(conn, 'reading_delivery', None)
            if pet_blocked and delivery and delivery['sentence'] == sentence:
                delivery['failed'] = True
            reply = "".join(emitted)
            conn.tts.store_tts_text(sentence, reply)
            conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sentence, sentence_type=SentenceType.LAST,
                                                    content_type=ContentType.ACTION))
            if (policy.get("record") or policy.get('ephemeralChat')) and reply:
                if conversational_reply and pet_blocked:
                    from core.utils.child_safety import remember
                    remember(conn, policy.get('inputText', ''), reply, approved=False)
                if conversational_reply and not replay_requested and not pet_blocked and review_decision == 'ALLOW':
                    from core.utils.child_safety import remember
                    remember(conn, policy.get('inputText', ''), reply)
                    conn.monitor_replay = (context_key, tuple(emitted))
                    conn.monitor_review_recovery = None
                if not pet_blocked and (not conversational_reply or review_decision == 'ALLOW'):
                    conn.monitor_history = (getattr(conn, "monitor_history", []) + [
                        {"role": "user", "content": policy["inputText"]}, {"role": "assistant", "content": reply}])[-24:]
                    if (conversational_reply and not pet_blocked and review_decision == 'ALLOW'
                            and policy.get('_verifiedOwner') is True and getattr(conn, 's31_quality_session', False)
                            and not policy.get('practiceInvitation') and current()):
                        from core.utils.s31_local_dialogue import prefill_for_wake
                        approved_history = tuple((item['role'], item['content']) for item in conn.monitor_history
                                                 if item.get('role') in ('user', 'assistant') and isinstance(item.get('content'), str))
                        prefill_for_wake(conn, approved_history,
                                         admitted_rules=policy.get('prompt') if policy.get('adultOwnerTurn') else None)
                if policy.get('record'):
                    _save_reply(conn, policy, reply, review_decision)
            elif policy.get('record') and display_only_notice:
                status = review_decision if review_decision not in (None, 'ALLOW') else 'UNAVAILABLE'
                _save_reply(conn, policy, display_only_notice, status)
