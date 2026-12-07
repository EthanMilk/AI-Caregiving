from core.utils.s31_device_scope import S31_DEVICE_MAC
import time
import uuid
import asyncio
import json
import re
from core.utils.device_diagnostics import diagnostic
from core.utils.audio_input import (begin_capture, detach_utterance, enter_standby, indexed_duplex,
                                    resume_device_listening, dialogue_input_current)
from core.utils.wake_audio_probe import wake_audio_probe
from core.utils.fast_stop import capture_epoch, confirmed_stop_result
from core.utils.learning_trace import learning_trace
from typing import Dict, Any, TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

from core.utils.dialogue import Message
from core.providers.asr.dto.dto import InterfaceType
from core.handle.receiveAudioHandle import startToChat
from core.handle.monitorHandle import prepare_monitor_turn
from core.handle.educationHandle import prepare_education_turn
from core.handle.reportHandle import enqueue_asr_report
from core.handle.sendAudioHandle import send_stt_message, send_tts_message
from core.handle.textMessageHandler import TextMessageHandler
from core.handle.textMessageType import TextMessageType
from core.utils.util import remove_punctuation_and_length
from core.utils.speech_input import assistant_name
from core.utils.s31_owner_voiceprint import requires_owner_voice
from core.providers.tts.dto.dto import ContentType, TTSMessageDTO, SentenceType


TAG = __name__


def is_configured_wake(conn, filtered_text):
    return (filtered_text == assistant_name(conn)
            or (str(getattr(conn, 'device_id', '')).lower() == S31_DEVICE_MAC
                and filtered_text == (getattr(conn, 'pet_settings', None) or {}).get('petName'))
            or filtered_text in conn.config.get('wakeup_words', []))


def local_profile_wake(conn, msg):
    # Only the registered board emits this on native detection with an applied
    # signed profile. This event prepares audio; it grants no speaker identity.
    return bool(msg.get("state") == "detect" and msg.get("source") == "s31_local_wake"
            and getattr(conn, "read_config_from_api", False) and not getattr(conn, "need_bind", True)
            and str(getattr(conn, "device_id", "")).lower() == S31_DEVICE_MAC
            and bool(msg.get("session_id")) and msg["session_id"] == getattr(conn, "session_id", None)
            and isinstance(msg.get("wake_revision"), str) and re.fullmatch(r"[a-f0-9]{32}", msg["wake_revision"])
            and isinstance(msg.get("text"), str) and re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9]{1,12}", msg["text"]))

def configured_detect_wake(conn, text):
    if not text.strip() or text.startswith("[device_call]"):
        return None
    _, filtered = remove_punctuation_and_length(text)
    salutation = re.sub(r'^(?:你好|您好|哈喽|嗨)[，,、\s]*', '', text)
    name = re.fullmatch(r"([\u4e00-\u9fffA-Za-z0-9]{1,12})在吗[？?。！!\s]*", salutation)
    # The board's fixed wake word still works after a display-name change.
    if name:
        spoken_name = name.group(1)
        if (spoken_name in ('元仔', assistant_name(conn), getattr(conn, 'pet_settings', {}).get('petName'))
                or is_configured_wake(conn, spoken_name + '在吗')):
            return spoken_name + '在吗', spoken_name
    return (filtered, None) if filtered and is_configured_wake(conn, filtered) else None


async def listening_wake_prompt(conn, message):
    """Renew S31 input around its local prompt on the same signed connection."""
    from core.utils.audio_input import enqueue_audio
    from core.utils.owner_interruption import arm_wake_followup, post_wake_frames, wake_flow_supported
    features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
    ticket, cutoff = message.get('ticket'), message.get('capture_before')
    input_phase = getattr(conn, 'dialogue_input_phase', 'listening')
    phase = message.get('phase')
    expired = (input_phase == 'idle' and phase == 'begin'
               and features.get('s31_listen_window_v1') is True)
    if (features.get('s31_listening_wake_prompt_v1') is not True
            or not requires_owner_voice(conn) or message.get('session_id') != conn.session_id
            or (input_phase != 'listening' and not expired)
            or getattr(conn, 'client_listen_mode', None) != 'realtime'
            or type(ticket) is not int or not 0 < ticket <= 0xffffffff
            or type(cutoff) is not int or not 0 <= cutoff <= 0xffffffff):
        return
    previous = getattr(conn, 's31_listening_wake', None)
    flow = wake_flow_supported(conn)
    if phase == 'begin':
        if previous:
            if not 0 < ((ticket - previous[0]) & 0xffffffff) < 0x80000000:
                return
            if previous[2] and features.get('s31_greeting_handoff_v1') is not True:
                return
            waiter = getattr(conn, 's31_wake_finished', None)
            if waiter and waiter[0] == previous[0]:
                waiter[1].set()
        if expired:
            resume_device_listening(conn)
        prefix = post_wake_frames(conn, cutoff) if flow else ()
        word_end = None
        if flow and features.get('s31_wake_route_v1') is True:
            from core.utils.s31_stream_wake import matched_end
            word_end = matched_end(conn, cutoff)
        begin_capture(conn)
        if word_end is not None:
            conn.s31_wake_word_end = (conn.audio_input_generation, word_end)
        from core.utils.s31_owner_turn import open_for_wake
        open_for_wake(conn)
        from core.utils.s31_owner_voiceprint import prepare_owner_reply
        prepare_owner_reply(conn)
        conn.s31_listening_wake = (ticket, cutoff, True)
        if features.get('s31_question_cue_v1') and features.get('s31_greeting_handoff_v1') is not True:
            conn.s31_wake_finished = (ticket, asyncio.Event())
        conn.audio_capture_ready = flow
        if flow:
            conn.s31_owner_prompt_end = None
            conn.s31_owner_prompt_end_exact = None
            arm_wake_followup(conn, 'listening', ticket)
            prepare_input = getattr(getattr(conn, 'asr', None), 'prepare_wake_input', None)
            if prepare_input:
                try:
                    prepare_input(conn)
                except Exception as error:
                    conn.logger.bind(tag=TAG).debug('S31 listening wake ASR prewarm: {}', type(error).__name__)
            prepare_output = getattr(getattr(conn, 'tts', None), 'preconnect_on_wake', None)
            if prepare_output:
                try:
                    prepare_output()
                except Exception as error:
                    conn.logger.bind(tag=TAG).debug('S31 listening wake prewarm: {}', type(error).__name__)
        conn.last_activity_time = time.time() * 1000
        conn.logger.bind(tag=TAG).info('S31_LISTENING_WAKE_BEGIN ticket={} captureBefore={}', ticket, cutoff)
        if getattr(conn, 'client_is_speaking', False):
            from core.handle.abortHandle import handleAbortMessage
            await handleAbortMessage(conn, preserve_input=flow)
        for end, pcm in prefix:
            enqueue_audio(conn, pcm, end)
    elif phase == 'end' and previous == (ticket, cutoff, True):
        selected = getattr(conn, 'owner_interruption', None)
        if flow and message.get('played') is True:
            sample = message.get('playback_end_sample')
            if (type(sample) is int and 0 <= sample <= 0xffffffff
                    and 0 < ((sample - cutoff) & 0xffffffff) <= 16_000 * 12):
                conn.s31_owner_prompt_end = conn.s31_owner_prompt_end_exact = sample
                from core.utils.s31_owner_turn import remember_listening_greeting_end
                remember_listening_greeting_end(conn, ticket, sample)
                conn.logger.bind(tag=TAG).info('S31_GREETING_BOUNDARY ticket={} sample={}', ticket, sample)
            else:
                received = post_wake_frames(conn, cutoff)
                if received:
                    conn.s31_owner_prompt_end = received[-1][0]
        if not flow and (selected is None or selected.prompt != ticket or not selected.committed):
            begin_capture(conn)
        else:
            conn.audio_capture_ready = True
        conn.s31_listening_wake = (ticket, cutoff, False)
        if flow:
            from core.utils.s31_owner_supplement import arm_on_wake
            arm_on_wake(conn)
        waiter = getattr(conn, 's31_wake_finished', None)
        if waiter and waiter[0] == ticket:
            waiter[1].set()
        conn.realtime_capture_started = True
        conn.last_activity_time = time.time() * 1000
        first_ms = message.get('first_audio_ms')
        if type(first_ms) is not int or not 0 <= first_ms <= 10000:
            first_ms = None
        conn.logger.bind(tag=TAG).info('S31_LISTENING_WAKE_RESUMED ticket={} played={} firstAudioMs={}',
                                      ticket, message.get('played') is True, first_ms)


class ListenTextMessageHandler(TextMessageHandler):
    """Listen消息处理器"""

    @property
    def message_type(self) -> TextMessageType:
        return TextMessageType.LISTEN

    async def handle(self, conn: "ConnectionHandler", msg_json: Dict[str, Any]) -> None:
        state = msg_json.get("state")
        phase = getattr(conn, 'dialogue_input_phase', 'listening')
        same_session = (msg_json.get('session_id') is not None
                        and msg_json.get('session_id') == getattr(conn, 'session_id', None))
        if phase == 'closing':
            return
        if state == 's31_cold_greeting_end':
            from core.utils.s31_owner_turn import receive_cold_greeting_end
            receive_cold_greeting_end(conn, msg_json)
            return
        if state == 's31_listen_window_ack':
            if same_session:
                from core.utils.s31_owner_turn import receive_window_ack
                receive_window_ack(conn, msg_json)
            return
        if state == 's31_question_cue_end':
            if same_session:
                from core.utils import s31_question_cue
                if s31_question_cue.timed_supported(conn):
                    s31_question_cue.record_end(conn, msg_json)
            return
        if state == 's31_question_cue_written':
            if same_session:
                from core.utils import s31_question_cue
                if s31_question_cue.supported(conn):
                    s31_question_cue.record(conn, msg_json)
                else:
                    from core.utils.s31_owner_voiceprint import record_question_cue
                    record_question_cue(conn, msg_json)
            return
        if state == 's31_owner_pause':
            from core.utils.owner_interruption import receive
            await receive(conn, msg_json)
            return
        if state == 's31_local_prompt':
            await listening_wake_prompt(conn, msg_json)
            return
        original_text = msg_json.get('text') if state == 'detect' else None
        wake = configured_detect_wake(conn, original_text) if isinstance(original_text, str) else None
        from_board = local_profile_wake(conn, msg_json)
        if from_board:
            from core.utils.s31_owner_turn import open_for_wake
            open_for_wake(conn)
            wake = (original_text, original_text)
            if conn.welcome_msg.get('features', {}).get('s31_stream_wake_v1') is True:
                from core.utils.s31_stream_wake import warm
                conn.s31_stream_wake_profile = (original_text, msg_json['wake_revision'])
                asyncio.create_task(warm(conn))
        if phase in ('idle', 'awaiting_activation'):
            mode = msg_json.get('mode', getattr(conn, 'client_listen_mode', None))
            valid_start = state == 'start' and mode in ('auto', 'manual', 'realtime')
            expired = getattr(getattr(conn, 's31_listen_window', None), 'idle', False)
            if expired and not from_board:
                return
            if not same_session or not (valid_start or wake):
                return
            resume_device_listening(conn)
        if (state == 'stop' and indexed_duplex(conn)
                and msg_json.get('mode', getattr(conn, 'client_listen_mode', None)) == 'realtime'):
            if same_session:
                # S31 StopListening enters Idle; closing a manual PTT utterance
                # remains the existing branch below.
                enter_standby(conn, closing=False)
            return
        await wake_audio_probe.boundary(conn, state, msg_json.get("text"))
        if "mode" in msg_json:
            conn.client_listen_mode = msg_json["mode"]
            conn.logger.bind(tag=TAG).debug(
                f"客户端拾音模式：{conn.client_listen_mode}"
            )
        if msg_json["state"] == "start":
            from core.utils.pet_reminder_receipts import reminder_device_listening
            from core.utils.monitor_delivery import monitor_device_listening
            monitor_device_listening(conn)
            reminder_device_listening(conn)
            if not getattr(conn, 'client_is_speaking', False):
                conn.device_listening_after_sentence = getattr(conn, 'sentence_id', None)
            # Full-duplex capture never stopped during playback. A VAD-triggered
            # interruption already contains the beginning of the new command;
            # clearing it here loses short words such as "停一下".
            realtime = getattr(conn, "client_listen_mode", "auto") == "realtime"
            first_wake = (realtime and msg_json.get("session_id") is not None
                          and msg_json["session_id"] == getattr(conn, "session_id", None)
                          and getattr(conn, "welcome_msg", {}).get("features", {}).get("urgent_barge_in") is True
                          and getattr(conn, "first_wake_audio_epoch", None) == capture_epoch(conn)
                          and getattr(conn, "sentence_id", None) is None
                          and not getattr(conn, "client_is_speaking", False)
                          and not getattr(conn, "audio_input_resyncing", False))
            if not (realtime and (getattr(conn, "realtime_capture_started", False) or first_wake)):
                begin_capture(conn)
            conn.realtime_capture_started = realtime
        elif msg_json["state"] == "stop":
            conn.realtime_capture_started = False
            diagnostic(conn, "end_speech")
            # 收到stop但asr未初始化，跳过处理
            if conn.asr is None:
                return

            conn.client_voice_stop = True
            if conn.asr.interface_type == InterfaceType.STREAM:
                # 流式模式下，发送结束请求
                asyncio.create_task(conn.asr._send_stop_request())
            else:
                # 非流式模式：直接触发ASR识别
                if len(conn.asr_audio) > 0:
                    asr_audio_task = detach_utterance(conn, conn.asr_audio)
                    confirmed_stop = confirmed_stop_result(conn)
                    conn.reset_audio_states()

                    if len(asr_audio_task) > 0:
                        if confirmed_stop:
                            dispatch=getattr(conn.asr, 'dispatch_voice_stop', conn.asr.handle_voice_stop)
                            await dispatch(conn, asr_audio_task, confirmed_stop=confirmed_stop)
                        else:
                            dispatch=getattr(conn.asr, 'dispatch_voice_stop', conn.asr.handle_voice_stop)
                            await dispatch(conn, asr_audio_task)
        elif msg_json["state"] == "detect":
            conn.client_have_voice = False
            begin_capture(conn)
            conn.realtime_capture_started = getattr(conn, "client_listen_mode", "auto") == "realtime"
            if isinstance(original_text, str):
                conn.last_activity_time = time.time() * 1000
                if wake:
                    phrase, name = wake
                    if from_board:
                        from core.utils.s31_owner_voiceprint import prepare_owner_reply
                        prepare_owner_reply(conn)
                        prepare_input = getattr(getattr(conn, "asr", None), "prepare_wake_input", None)
                        prepare_output = getattr(getattr(conn, "tts", None), "preconnect_on_wake", None)
                        for prepare, args in ((prepare_input, (conn,)), (prepare_output, ())):
                            if prepare:
                                try:
                                    prepare(*args)
                                except Exception as error:
                                    conn.logger.bind(tag=TAG).debug("S31 wake prewarm: {}", type(error).__name__)
                        conn.logger.bind(tag=TAG).info("S31_WAKE_PREWARM_REQUEST asr={} tts={}",
                                                      bool(prepare_input), bool(prepare_output))
                    if name:
                        conn.monitor_assistant_name = name
                    # Authenticate this genuine wake without blocking ordered PCM.
                    conn.direct_wake_phrase = phrase
                    conn.direct_wake_quiet_until = time.monotonic() + 5
                    trace_task = getattr(conn, 'wake_trace_task', None)
                    if not isinstance(trace_task, asyncio.Task) or trace_task.done():
                        conn.wake_trace_task = asyncio.create_task(learning_trace.record(
                            conn, original_text, 'WAKE', getattr(conn, 'education_mode', {}), 'DEVICE_WAKE'))
                    pending = getattr(conn, 'monitor_wake_task', None)
                    if getattr(conn, 'read_config_from_api', False) and (pending is None or pending.done()):
                        conn.monitor_wake_task = asyncio.create_task(
                            prepare_monitor_turn(conn, original_text, source='WAKE'))
                    ordered = (getattr(conn, 'audio_hello_received', False)
                               and getattr(conn, 'interruption_mode', None) == 'asr')
                    if ordered:
                        conn.first_wake_audio_epoch = capture_epoch(conn)
                    conn.wake_guard_until = 0 if ordered else time.monotonic() + 0.35
                    ticket = msg_json.get("wake_ticket")
                    if (from_board and ordered and type(ticket) is int and 0 < ticket <= 0xffffffff
                            and conn.welcome_msg.get("features", {}).get("s31_wake_ready_v1") is True):
                        from core.utils.owner_interruption import arm_wake_followup, wake_flow_supported
                        if wake_flow_supported(conn):
                            conn.s31_owner_prompt_end = None
                            conn.s31_owner_prompt_end_exact = None
                            arm_wake_followup(conn, 'idle', ticket)
                        await conn.websocket.send(json.dumps({"type": "s31_wake_ready",
                            "session_id": conn.session_id, "wake_ticket": ticket}))
                        from core.utils.s31_owner_supplement import arm_on_wake
                        arm_on_wake(conn)
                        from core.utils.s31_owner_comparison import arm_on_wake as arm_owner_comparison
                        arm_owner_comparison(conn)
                        conn.logger.bind(tag=TAG).info("S31_WAKE_COMMITTED connection={} ticket={}",
                            getattr(getattr(conn, "diagnostics", None), "connection_id", ""), ticket)
                    return
                # The board's typed call events are independent of audio. A
                # transcript shortcut cannot replace the PCM owner verdict.
                if requires_owner_voice(conn) and not original_text.startswith('[device_call]'):
                    return
                self._enqueue_detected_text(conn, original_text)

    def _enqueue_detected_text(self, conn, text):
        from core.utils.recognized_turns import RecognizedTurnDispatcher
        epoch, session = getattr(conn, 'audio_input_generation', 0), conn.session_id
        def current():
            return session == conn.session_id and dialogue_input_current(conn, epoch)
        async def route(c, value):
            if current():
                await self._route_detected_text(c, value, current)
        # Reuse the bounded, ordered ASR business dispatcher, including its
        # priority-stop cancellation and capture/disconnect cleanup. Do not
        # launch all handlers concurrently or retain a separate task family.
        dispatcher = getattr(conn, 'recognized_turn_dispatcher', None)
        if dispatcher is None:
            dispatcher = conn.recognized_turn_dispatcher = RecognizedTurnDispatcher(conn)
        dispatcher.submit(text, route, input_generation=epoch)

    async def _route_detected_text(self, conn, original_text, current):
        if not original_text.startswith('[device_call]'):
            from core.handle.petHandle import prepare_pet_turn, standalone_policy
            policy = await prepare_pet_turn(conn, original_text)
            if not current():
                return
            if policy is None:
                policy = await prepare_education_turn(conn, original_text, source='TEXT')
                if not current():
                    return
                if policy is None:
                    policy = standalone_policy(conn, original_text)
            if policy is None:
                policy = await prepare_monitor_turn(conn, original_text)
                if not current():
                    return
            if policy is not None:
                await startToChat(conn, original_text, policy)
                return

        if original_text.startswith('[device_call]'):
            if getattr(conn, 'read_config_from_api', False):
                # Keep the original authorization gate before a device-origin
                # text can be spoken. Background dispatch grants no permission.
                policy = await prepare_monitor_turn(conn, original_text)
                if not current():
                    return
                if policy is not None:
                    await startToChat(conn, original_text, policy)
                    return
            call_text = original_text[len('[device_call]'):].strip()
            conn.logger.bind(tag=TAG).info('收到设备呼叫指令')
            conn.incoming_call = True
            sentence = conn.sentence_id = uuid.uuid4().hex
            await send_stt_message(conn, call_text)
            if not current() or conn.sentence_id != sentence:
                return
            started = time.monotonic()
            while not conn.tts and time.monotonic() - started < 3:
                await asyncio.sleep(.1)
                if not current() or conn.sentence_id != sentence:
                    return
            if conn.tts:
                conn.tts.store_tts_text(sentence, call_text)
                conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sentence, sentence_type=SentenceType.FIRST, content_type=ContentType.ACTION))
                conn.tts.tts_one_sentence(conn, ContentType.TEXT, content_detail=call_text)
                conn.tts.tts_text_queue.put(TTSMessageDTO(sentence_id=sentence, sentence_type=SentenceType.LAST, content_type=ContentType.ACTION))
            conn.dialogue.put(Message(role='assistant', content=call_text))
            return

        # Configured wakes already returned inline, so this is genuine ordinary
        # text. Preserve its existing reporting and business authorization.
        conn.wake_guard_until = time.monotonic() + .35
        enqueue_asr_report(conn, original_text, [])
        await startToChat(conn, original_text)
