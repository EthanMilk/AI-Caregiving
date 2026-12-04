"""Expressions describe the assistant's approved reply, never the user's mental state."""
import json


async def send_expression(conn, text, generation):
    from core.utils.textUtils import EMOJI_MAP
    stopped = getattr(conn, 'stop_event', None)
    if (getattr(conn, 'client_abort', False) or generation != getattr(conn, 'monitor_generation', 0)
            or (stopped is not None and stopped.is_set())):
        return
    emoji, emotion = '', 'neutral'
    for char in text:
        if char in EMOJI_MAP:
            emoji, emotion = char, EMOJI_MAP[char]
            break
    try:
        await conn.websocket.send(json.dumps({'type': 'llm', 'text': emoji,
            'emotion': emotion, 'session_id': conn.session_id}))
    except Exception:
        pass  # Optional expression must never break speech.
