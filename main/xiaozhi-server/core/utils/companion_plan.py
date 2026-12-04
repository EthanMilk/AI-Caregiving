import asyncio
import json
import time


def receive_step(conn, payload):
    if not isinstance(payload, dict) or payload.get("method") != "notifications/companion/step":
        return False
    pending = getattr(conn, "companion_step", None)
    params = payload.get("params")
    if pending and isinstance(params, dict) and pending[0] == params.get("event"):
        future = pending[1]
        line = params.get("line")
        if not future.done():
            future.set_result(line if isinstance(line, str) and len(line) <= 240 else "")
    return True


async def resolve_step(conn, policy, event):
    previous = getattr(conn, 'companion_active_version', None)
    conn.companion_active_version = None
    conn.companion_pending_output = None
    owner = getattr(conn, 's31_owner_voiceprint', None)
    if owner is not None:
        owner.companion_reply_until = 0
    action = policy.pop("deviceLine", None)
    if not isinstance(action, dict):
        closing = policy.get('forcedReply')
        if previous is not None and closing == "好，我们停在这里。":
            policy['_companionOutput'] = (previous, None, 'stopped', closing)
        return
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    existing = getattr(conn, "companion_step", None)
    if existing and not existing[1].done():
        existing[1].set_result("")
    conn.companion_step = (event, future)
    line = ""
    try:
        await conn.websocket.send(json.dumps({
            "type": "companion_step", "session_id": conn.session_id, "event": event,
            "planId": action["planId"], "version": action["version"], "index": action["index"],
        }))
        line = await asyncio.wait_for(future, timeout=2.5)
    except (asyncio.TimeoutError, ConnectionError, OSError):
        pass
    finally:
        if getattr(conn, "companion_step", None) == (event, future):
            conn.companion_step = None
    expected = action.get("line")
    if not line or line != expected:
        policy.pop("practiceInvitation", None)
        policy["forcedReply"] = "这份方案还没有准备好，我们可以先聊别的。"
    elif policy.get("practiceInvitation") == expected:
        policy["practiceInvitation"] = line
    elif isinstance(policy.get("forcedReply"), str):
        policy["forcedReply"] = policy["forcedReply"].replace(expected, line, 1)
    if line and line == expected and expected in (policy.get('forcedReply') or ''):
        version, index = action['version'], action['index']
        conn.companion_active_version = version
        phase = 'invitation' if index == -1 else 'step'
        policy['_companionOutput'] = (version, index, phase, line)
        conn.logger.bind(tag=__name__).info('S31_COMPANION_LINE version={} index={} source=device', version, index)


def bind_spoken_step(conn, policy, sentence, text):
    item = policy.get('_companionOutput')
    if item and item[3] in text:
        conn.companion_pending_output = (conn.session_id, sentence, *item[:3])


def step_audio_written(conn, sentence):
    pending = getattr(conn, 'companion_pending_output', None)
    if not pending or pending[:2] != (conn.session_id, sentence):
        return
    conn.companion_pending_output = None
    _, _, version, index, phase = pending
    owner = getattr(conn, 's31_owner_voiceprint', None)
    if owner is not None and phase in ('invitation', 'step'):
        owner.companion_reply_until = time.monotonic() + 60
    conn.logger.bind(tag=__name__).info('S31_COMPANION_AUDIO_WRITTEN version={} index={} phase={}', version, index, phase)

