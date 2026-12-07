import time
from core.handle.textMessageHandler import TextMessageHandler
from core.handle.textMessageType import TextMessageType
from core.utils.playback_receipts import accept_receipt
from core.utils.device_diagnostics import diagnostic
from core.utils import s31_playback_flow
from core.utils.playback_pause import accept_probe_event, supported as playback_pause_supported


class TtsAckMessageHandler(TextMessageHandler):
    @property
    def message_type(self):
        return TextMessageType.TTS_ACK

    async def handle(self, conn, msg_json):
        from core.utils.s31_control import observe_ack
        self_control = getattr(conn, "s31_control_runner", None) is not None
        state = msg_json.get('state')
        if state == 'playback_flow':
            flow = s31_playback_flow.current(conn, msg_json.get('sentence_id'))
            if flow is not None and msg_json.get('session_id') == conn.session_id:
                flow.feedback(msg_json)
            return
        if self_control and state not in ('stop_received','queues_cleared','listening_restored','unconfirmed'):
            observe_ack(conn, msg_json)
            if state in ('playback_status','playback_pause_received'):
                return
        proof = getattr(conn, 's31_playback_proof', None)
        if state == 'playback_status' and proof is not None:
            proof.observe_status(msg_json)
            return
        if state in ('playback_paused', 'playback_resumed', 'playback_pause_cancel'):
            if accept_probe_event(conn, msg_json):
                direct = getattr(conn, 'duplex_speech', None)
                if direct is not None and direct.sentence == msg_json['sentence_id']:
                    direct.device_notice = direct.device_notice_scope = None
                if state == 'playback_pause_cancel':
                    from core.utils.direct_interruption import stop_after_probe_timeout
                    await stop_after_probe_timeout(conn, msg_json)
            return
        if state == 'near_speech':
            from core.utils.direct_interruption import stop_from_board
            await stop_from_board(conn, msg_json)
            return
        if msg_json.get('state') == 'first_audio_written':
            if (getattr(conn, 'welcome_msg', {}).get('features', {}).get('playback_started_ack') is True
                    and msg_json.get('session_id') == conn.session_id):
                diagnostic(conn, 'output_written', msg_json.get('sentence_id'),
                           msg_json.get('speech_end_to_write_ms'))
                sentence = msg_json.get('sentence_id')
                if sentence and sentence == getattr(conn, 'sentence_id', None):
                    if getattr(conn, 'companion_pending_output', None):
                        from core.utils.companion_plan import step_audio_written
                        step_audio_written(conn, sentence)
                    generation = msg_json.get('playback_generation')
                    if (playback_pause_supported(conn) and type(generation) is int and
                            0 <= generation <= 0xffffffff and
                            getattr(conn, 'device_audio_generation', (None,))[0] != sentence):
                        conn.device_audio_generation = (sentence, generation)
                        if proof is not None:
                            proof.written(sentence, generation, msg_json.get('speech_end_to_write_ms'))
                    previous = getattr(conn, 'duplex_output_written', None)
                    if not previous or previous[0] != sentence:
                        previous = conn.duplex_output_written = (sentence, time.perf_counter())
                    direct = getattr(conn, 'duplex_speech', None)
                    if direct and direct.sentence == sentence:
                        direct.first_write = previous[1]
            return
        accept_receipt(conn, msg_json)
        if self_control:
            observe_ack(conn, msg_json)

