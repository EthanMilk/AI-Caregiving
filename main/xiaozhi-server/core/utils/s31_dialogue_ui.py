"""Display-only notices for the S31. They never admit or cancel audio work."""
import asyncio
import json

from core.utils.audio_input import dialogue_input_current

CLARIFICATION = '刚才没听清，请再说一次。'


async def ask_to_repeat(conn, timing, input_generation):
    if not getattr(conn, 's31_quality_session', False) or getattr(conn, 'client_is_speaking', False):
        return False
    output = getattr(conn, 'ordered_output', None)
    if (output is not None and output.sentence == conn.sentence_id and not output.finished.is_set()):
        return False
    from core.handle.receiveAudioHandle import startToChat
    from core.utils.recognized_turns import submit_recognized_turn
    policy = {'protected': True, 'record': False, 'preserveContext': True,
              'forcedReply': CLARIFICATION, '_recognitionClarification': True}
    return await submit_recognized_turn(conn, CLARIFICATION, startToChat, policy, timing,
                                        input_generation=input_generation)


def supports_dialogue_ui(conn):
    return (getattr(conn, "features", None) or {}).get("s31_dialogue_ui_v1") is True


async def _send_latest(conn):
    while conn.s31_ui_notice is not None:
        turn, active = conn.s31_ui_notice
        conn.s31_ui_notice = None
        session, generation, number = turn
        if (session != conn.session_id or turn != conn.s31_ui_turn
                or not dialogue_input_current(conn, generation)):
            continue
        try:
            await conn.websocket.send(json.dumps({
                "type": "dialogue_ui", "session_id": session,
                "turn": number, "recognizing": active,
            }))
        except Exception:
            # The voice connection owns transport recovery. Display feedback
            # must not delay recognition or alter the ordinary failure path.
            return


def _notice(conn, turn, active):
    conn.s31_ui_notice = (turn, active)
    task = getattr(conn, "s31_ui_task", None)
    if task is None or task.done():
        conn.s31_ui_task = asyncio.create_task(_send_latest(conn))


def begin_recognition(conn, utterance, playback):
    if not supports_dialogue_ui(conn) or getattr(playback, "client_is_speaking", False):
        return None
    generation = utterance.generation if hasattr(utterance, "generation") else conn.audio_input_generation
    if not dialogue_input_current(conn, generation):
        return None
    conn.s31_ui_sequence = getattr(conn, "s31_ui_sequence", 0) + 1
    conn.s31_ui_turn = (conn.session_id, generation, conn.s31_ui_sequence)
    _notice(conn, conn.s31_ui_turn, True)
    return conn.s31_ui_turn


def end_unrouted_recognition(conn, turn):
    if turn is not None and turn == getattr(conn, "s31_ui_turn", None):
        _notice(conn, turn, False)
