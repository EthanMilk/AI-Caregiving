import json
import time
from core.utils.device_diagnostics import diagnostic
import asyncio
import opuslib_next
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler
from core.utils import textUtils
from core.utils.util import audio_to_data
from core.providers.tts.dto.dto import SentenceType
from core.utils.audioRateController import AudioRateController
from core.utils import playback_pause, s31_playback_flow
from core.utils.learning_trace import learning_trace

TAG = __name__
# 音频帧时长（毫秒）
AUDIO_FRAME_DURATION = 60
# 预缓冲包数量，直接发送以减少延迟
PRE_BUFFER_COUNT = 5
MAX_PENDING_PLAYBACK_ITEMS = 160
PLAYBACK_QUEUE_WAIT_SECONDS = .8
S31_VOICE_STANDBY_LINK_SECONDS = 305.


def _current_sentence(conn, sentence_id):
    stopped = getattr(conn, 'stop_event', None)
    return (sentence_id == conn.sentence_id
            and not (stopped is not None and stopped.is_set()))


def _approved_scope(conn, sentence):
    fence = getattr(conn, 'formal_audio_fence', None)
    if not fence or fence[0] != sentence:
        return True
    from core.utils.child_safety import snapshot
    return fence[1] == snapshot(conn)


def arm_first_answer_deadline(conn, sentence):
    diagnostic(conn, 'mark', 'first_answer_budget', sentence)
    deadline = diagnostic(conn, 'pending_first_audio_deadline', sentence)
    if deadline is None:
        return

    def schedule():
        from core.handle.abortHandle import _track_cancel_task, handleAbortMessage

        def expire():
            if (_current_sentence(conn, sentence) and not conn.client_abort
                    and diagnostic(conn, 'pending_first_audio_deadline', sentence) == deadline):
                _track_cancel_task(conn, handleAbortMessage(
                    conn, preserve_input=True, first_answer_timeout=sentence))

        conn.loop.call_later(max(0, deadline - time.monotonic()), expire)

    conn.loop.call_soon_threadsafe(schedule)


async def _await_playback(conn, sentence):
    from core.utils.owner_interruption import permit_output, supported as owner_pause_supported
    if owner_pause_supported(conn) and not await permit_output(conn, sentence):
        return False
    if await playback_pause.can_finish(conn, sentence):
        return True
    probe = getattr(conn, 'playback_probe', None)
    if (_current_sentence(conn, sentence) and not conn.client_abort
            and probe and probe[0] == sentence and probe[3] == 'playback_paused'
            and getattr(conn, 'playback_send_abort', None) != probe):
        conn.playback_send_abort = probe
        conn.logger.bind(tag=TAG).warning("S31 pause receipt timed out sentence={}", sentence)

        async def abort_stalled_pause():
            if (_current_sentence(conn, sentence) and not conn.client_abort
                    and getattr(conn, 'playback_probe', None) == probe):
                from core.handle.abortHandle import handleAbortMessage
                await handleAbortMessage(conn, preserve_input=True, probe_fault='PAUSE_RECEIPT_TIMEOUT')

        # Queue reset cancels the sender; the owner of the STOP must outlive it.
        from core.handle.abortHandle import _track_cancel_task
        _track_cancel_task(conn, abort_stalled_pause())
    return False


async def sendAudioMessage(conn: "ConnectionHandler", sentenceType, audios, text, sentence_id=None):
    # 跳过旧句子残留音频
    sentence_id = conn.sentence_id if sentence_id is None else sentence_id
    if not _current_sentence(conn, sentence_id):
        return

    if (sentence_id and getattr(conn, 'wire_start_pending', None) == sentence_id
            and (sentenceType == SentenceType.FIRST and text or audios)):
        if conn.client_abort or not _approved_scope(conn, sentence_id):
            return
        start_sent = await send_tts_message(conn, 'start', sentence_id=sentence_id)
        if start_sent is False or not _current_sentence(conn, sentence_id) or conn.client_abort:
            return
        conn.wire_start_pending = None
        conn.client_is_speaking = True
    if conn.tts.tts_audio_first_sentence:
        conn.logger.bind(tag=TAG).info("发送第一段语音")
        conn.tts.tts_audio_first_sentence = False

    if sentenceType == SentenceType.FIRST:
        # 同一句子的后续消息加入流控队列，其他情况立即发送
        if (
            hasattr(conn, "audio_rate_controller")
            and conn.audio_rate_controller
            and getattr(conn, "audio_flow_control", {}).get("sentence_id")
            == conn.sentence_id
        ):
            if not await _ensure_playback_capacity(conn, conn.audio_rate_controller, sentence_id):
                return
            conn.audio_rate_controller.add_message(
                lambda: send_tts_message(conn, "sentence_start", text, sentence_id=sentence_id)
            )
        else:
            # 新句子或流控器未初始化，立即发送
            await send_tts_message(conn, "sentence_start", text, sentence_id=sentence_id)

    await sendAudio(conn, audios, sentence_id=sentence_id)
    if not _current_sentence(conn, sentence_id):
        return
    # 发送句子开始消息
    if sentenceType is not SentenceType.MIDDLE:
        conn.logger.bind(tag=TAG).info(f"发送音频消息: {sentenceType}")

    # 发送结束消息（如果是最后一个文本）
    # 通话需要维持speaking状态
    if not conn.calling and sentenceType == SentenceType.LAST:
        stop_sent = await send_tts_message(conn, "stop", None, sentence_id=sentence_id)
        if stop_sent is False or not _current_sentence(conn, sentence_id):
            return
        flow = getattr(conn, 'audio_flow_control', {})
        sent_content = flow.get('sentence_id') == sentence_id and flow.get('packet_count', 0) > 0
        diagnostic(conn, "finish", "SENT", sentence_id)
        if sentence_id and getattr(conn, 's31_voice_standby_stop_sent', None) == sentence_id:
            from core.utils.audio_input import enter_standby
            if enter_standby(conn, closing=False, reason='VOICE_STANDBY'):
                conn.s31_voice_standby_until = time.monotonic() + S31_VOICE_STANDBY_LINK_SECONDS
            return
        confirmation = getattr(conn, 'book_confirmation_delivery', None)
        if sent_content and confirmation and confirmation[0] == sentence_id and getattr(conn, 'education_mode', None) is confirmation[1]:
            from core.handle.educationHandle import reading_playback_confirmed
            if not confirmation[2] or await reading_playback_confirmed(conn, confirmation[2], sentence_id):
                if _current_sentence(conn, sentence_id) and getattr(conn, 'education_mode', None) is confirmation[1]:
                    confirmation[1].update(promptReady=True, expires=int(time.time()*1000)+20000)
        if sent_content and getattr(conn, 'reading_delivery', None):
            from core.handle.educationHandle import finish_reading_delivery
            await finish_reading_delivery(conn, sentence_id)
        if _current_sentence(conn, sentence_id) and conn.close_after_chat:
            await conn.close()


async def _wait_for_audio_completion(conn: "ConnectionHandler"):
    """
    等待音频队列清空并等待预缓冲包播放完成

    Args:
        conn: 连接对象
    """
    sentence_id = conn.sentence_id
    if hasattr(conn, "audio_rate_controller") and conn.audio_rate_controller:
        rate_controller = conn.audio_rate_controller
        send_delay_ms = conn.config.get("tts_audio_send_delay", 0)
        conn.logger.bind(tag=TAG).debug(
            f"等待音频发送完成，队列中还有 {len(rate_controller.queue)} 个包"
        )
        generation = getattr(rate_controller, '_generation', None)
        await rate_controller.queue_empty_event.wait()
        if (generation != getattr(rate_controller, '_generation', None)
                or (sentence_id is not None and not _current_sentence(conn, sentence_id))):
            return False
        if getattr(rate_controller, 'send_error', None) is not None:
            pacer = rate_controller.s31_pacer
            if pacer is not None and pacer.indexed:
                await _cancel_playback_backlog(conn, sentence_id)
                return False
            raise RuntimeError('Audio sender failed') from rate_controller.send_error

        if send_delay_ms > 0:
            # 自定义节奏：等待最后帧在客户端播放完成
            playback_time = 2 * rate_controller.interval_ms / 1000.0
        else:
            # 默认节奏：前 N 帧预缓冲已直接发出，需要等待它们播放完成
            playback_time = (PRE_BUFFER_COUNT + 2) * rate_controller.interval_ms / 1000.0
        if getattr(conn, 'voice_frame_ms', 60) == 20:
            flow = getattr(conn, 'audio_flow_control', {})
            playback_time = ((flow.get('buffer_ms', 0) if send_delay_ms <= 0 else 0)
                             + 2 * flow.get('last_ms', 20)) / 1000
        pacer = rate_controller.s31_pacer
        if pacer is not None:
            playback_time = (pacer.lead_ms(s31_playback_flow.playback_clock()) + 2 * flow.get('last_ms', 20)) / 1000
        await asyncio.sleep(playback_time)

        conn.logger.bind(tag=TAG).debug("音频发送完成")
    return True


async def _send_to_mqtt_gateway(
    conn: "ConnectionHandler", opus_packet, timestamp, sequence
):
    """
    发送带16字节头部的opus数据包给mqtt_gateway，同时缓存音频用于AEC处理
    Args:
        conn: 连接对象
        opus_packet: opus数据包
        timestamp: 时间戳
        sequence: 序列号
    """
    # 如果启用了服务端AEC，缓存PCM数据用于后续AEC处理
    if conn.client_aec and timestamp > 0:
        if not hasattr(conn, "aec_audio_cache"):
            conn.aec_audio_cache = {}
            conn.aec_audio_cache_time = {}
            conn._send_opus_decoder = opuslib_next.Decoder(16000, 1)
        # 解码opus为PCM后缓存
        pcm_data = conn._send_opus_decoder.decode(bytes(opus_packet), 960)
        conn.aec_audio_cache[timestamp] = bytes(pcm_data)
        conn.aec_audio_cache_time[timestamp] = time.time()

    # 为opus数据包添加16字节头部
    header = bytearray(16)
    header[0] = 1  # type
    header[2:4] = len(opus_packet).to_bytes(2, "big")  # payload length
    header[4:8] = sequence.to_bytes(4, "big")  # sequence
    header[8:12] = timestamp.to_bytes(4, "big")  # 时间戳
    header[12:16] = len(opus_packet).to_bytes(4, "big")  # opus长度

    # 发送包含头部的完整数据包
    complete_packet = bytes(header) + opus_packet
    await conn.websocket.send(complete_packet)


async def sendAudio(
    conn: "ConnectionHandler", audios, frame_duration=AUDIO_FRAME_DURATION, sentence_id=None
):
    """
    发送音频包，使用 AudioRateController 进行精确的流量控制

    Args:
        conn: 连接对象
        audios: 单个opus包(bytes) 或 opus包列表
        frame_duration: 帧时长（毫秒），默认使用全局常量AUDIO_FRAME_DURATION
    """
    sentence_id = conn.sentence_id if sentence_id is None else sentence_id
    if not _current_sentence(conn, sentence_id) or audios is None or len(audios) == 0:
        return

    send_delay_ms = conn.config.get("tts_audio_send_delay", 0)
    if getattr(conn, 'voice_frame_ms', 60) == 20:
        frame_duration = 20
    is_single_packet = isinstance(audios, bytes)

    # 初始化或获取 RateController
    rate_controller, flow_control = _get_or_create_rate_controller(
        conn, frame_duration, is_single_packet, send_delay_ms
    )

    # 统一转换为列表处理
    audio_list = [audios] if is_single_packet else audios

    # 发送音频包
    await _send_audio_with_rate_control(
        conn, audio_list, rate_controller, flow_control, send_delay_ms
    )


def _get_or_create_rate_controller(
    conn: "ConnectionHandler", frame_duration, is_single_packet, send_delay_ms=0
):
    """
    获取或创建 RateController 和 flow_control

    Args:
        conn: 连接对象
        frame_duration: 帧时长
        is_single_packet: 是否单包模式（True: TTS流式单包, False: 批量包）
        send_delay_ms: 自定义发送间隔（毫秒）。

    Returns:
        (rate_controller, flow_control)
    """
    # 检查是否需要重置控制器
    need_reset = False

    if not hasattr(conn, "audio_rate_controller"):
        # 控制器不存在，需要创建
        need_reset = True
    else:
        rate_controller = conn.audio_rate_controller

        # 后台发送任务已停止, 则需要重置
        if (
            not rate_controller.pending_send_task
            or rate_controller.pending_send_task.done()
        ):
            need_reset = True
        # 当sentence_id 变化，需要重置
        elif (
            getattr(conn, "audio_flow_control", {}).get("sentence_id")
            != conn.sentence_id
        ):
            need_reset = True

    if need_reset:
        # 创建或获取 rate_controller
        if not hasattr(conn, "audio_rate_controller"):
            conn.audio_rate_controller = AudioRateController(
                frame_duration, send_delay=send_delay_ms
            )
        else:
            previous = getattr(conn, "audio_flow_control", {}).get("sentence_id")
            if previous != conn.sentence_id:
                playback_pause.invalidate(conn, previous)
            conn.audio_rate_controller.reset()

        # 初始化 flow_control
        conn.audio_flow_control = {
            "packet_count": 0,
            "sequence": 0,
            "sentence_id": conn.sentence_id,
            "session_id": conn.session_id,
        }

        conn.audio_rate_controller.s31_pacer = s31_playback_flow.current(conn, conn.sentence_id)
        # 启动后台发送循环
        _start_background_sender(
            conn, conn.audio_rate_controller, conn.audio_flow_control
        )

    return conn.audio_rate_controller, conn.audio_flow_control


def _start_background_sender(conn: "ConnectionHandler", rate_controller, flow_control):
    """
    启动后台发送循环任务

    Args:
        conn: 连接对象
        rate_controller: 速率控制器
        flow_control: 流控状态
    """

    async def send_callback(packet):
        # 检查是否应该中止
        if conn.client_abort or not _current_sentence(conn, flow_control['sentence_id']):
            raise asyncio.CancelledError("客户端已中止")

        conn.last_activity_time = time.time() * 1000
        await _do_send_audio(conn, packet, flow_control)

    # 使用 start_sending 启动后台循环
    rate_controller.start_sending(send_callback)


async def _ensure_playback_capacity(conn, controller, sentence):
    from core.utils.owner_interruption import permit_output, supported as owner_pause_supported
    if owner_pause_supported(conn) and not await permit_output(conn, sentence):
        return False
    if not playback_pause.supported(conn) and controller.s31_pacer is None:
        return True
    pacer = controller.s31_pacer
    timeout = (s31_playback_flow.TRANSPORT_RECOVERY_SECONDS
               if pacer is not None and pacer.indexed and pacer.sent_frames
               else PLAYBACK_QUEUE_WAIT_SECONDS)
    if await controller.wait_for_slot(MAX_PENDING_PLAYBACK_ITEMS, timeout):
        return _current_sentence(conn, sentence) and not conn.client_abort
    await _cancel_playback_backlog(conn, sentence)
    return False


async def _cancel_playback_backlog(conn, sentence):
    probe = getattr(conn, 'playback_probe', None)
    if (_current_sentence(conn, sentence) and not conn.client_abort
            and not (probe and probe[0] == sentence and probe[3] == 'playback_pause_cancel')):
        # A stalled sender must cancel the whole generation, never skip audio.
        from core.handle.abortHandle import handleAbortMessage
        conn.logger.bind(tag=TAG).warning("S31 send backlog cancelled sentence={}", sentence)
        await handleAbortMessage(conn, preserve_input=True)


async def _send_audio_with_rate_control(
    conn: "ConnectionHandler", audio_list, rate_controller, flow_control, send_delay_ms
):
    """
    使用 rate_controller 发送音频包

    Args:
        conn: 连接对象
        audio_list: 音频包列表
        rate_controller: 速率控制器
        flow_control: 流控状态
        send_delay_ms: 自定义发送间隔（毫秒）。
    """
    for packet in audio_list:
        if conn.client_abort or not _current_sentence(conn, flow_control['sentence_id']):
            return

        if not await _ensure_playback_capacity(conn, rate_controller, flow_control['sentence_id']):
            return
        conn.last_activity_time = time.time() * 1000

        if rate_controller.s31_pacer is not None:
            if not flow_control["packet_count"]:
                # The actual answer starts as soon as the first approved packet exists.
                await _do_send_audio(conn, packet, flow_control)
            else:
                from core.utils.voice_frames import packet_ms
                rate_controller.add_audio(packet, packet_ms(packet))
        elif playback_pause.supported(conn):
            # One writer keeps all audio behind the same pause and pacing gate.
            from core.utils.voice_frames import packet_ms
            rate_controller.add_audio(packet, packet_ms(packet))
        elif send_delay_ms > 0:
            # 自定义节奏模式：所有包入队按 send_delay 发（关闭预缓冲）
            rate_controller.add_audio(packet)
        else:
            # 默认节奏模式（60ms/包）：前 N 包预缓冲直接发，后续入队由后台任务按 interval_ms 节奏发
            if flow_control["packet_count"] < PRE_BUFFER_COUNT:
                await _do_send_audio(conn, packet, flow_control)
            else:
                if getattr(conn, 'voice_frame_ms', 60) == 20:
                    from core.utils.voice_frames import packet_ms
                    rate_controller.add_audio(packet, packet_ms(packet))
                else:
                    rate_controller.add_audio(packet)


async def _do_send_audio(conn: "ConnectionHandler", opus_packet, flow_control):
    """
    执行实际的音频发送
    """
    if not _current_sentence(conn, flow_control['sentence_id']) or conn.client_abort:
        return
    pacer = s31_playback_flow.current(conn, flow_control['sentence_id'])
    entered = s31_playback_flow.playback_clock() if pacer is not None else None
    duplex = getattr(conn, 'duplex_speech', None)
    controller = getattr(conn, 'audio_rate_controller', None)
    if (not playback_pause.supported(conn) and duplex and duplex.sentence == flow_control['sentence_id']
            and not duplex.triggered
            and controller and controller.pending_send_task is asyncio.current_task()):
        start = time.perf_counter()
        delay = duplex.hold_until - start
        if delay > 0:
            # Only the actual packet sender can attest that it held back audio.
            # The detector may have requested a pause while the board still had queued data.
            duplex.hold_applied_at = start
            while delay > 0:
                await asyncio.sleep(delay)
                if (not _current_sentence(conn, flow_control['sentence_id']) or conn.client_abort
                        or conn.duplex_speech is not duplex):
                    return
                delay = duplex.hold_until - time.perf_counter()
            waited = time.perf_counter() - start
            if controller.start_timestamp is not None:
                # Keep the queued samples and their pacing on a false alarm.
                # Catching up in a burst would refill the S31 playback queue.
                controller.start_timestamp += waited
            conn.logger.bind(tag=TAG).info('Duplex audio resumed sentence={} heldMs={}',
                                          duplex.sentence, round(waited * 1000))
    sentence = flow_control['sentence_id']
    if not await _await_playback(conn, sentence):
        if playback_pause.supported(conn):
            raise asyncio.CancelledError("S31 output invalidated")
        return
    if (not _current_sentence(conn, sentence) or conn.client_abort
            or conn.session_id != flow_control.get('session_id', conn.session_id)
            or not _approved_scope(conn, sentence)):
        return
    packet_index = flow_control.get("packet_count", 0)
    if packet_index == 0:
        deadline = diagnostic(conn, 'pending_first_audio_deadline', sentence)
        if deadline is not None and time.monotonic() >= deadline:
            return  # The first-answer timer owns cancellation and the screen notice.
    sequence = flow_control.get("sequence", 0)
    duration = None
    resumed_probe = None

    if conn.conn_from_mqtt_gateway:
        # 计算时间戳（基于播放位置）
        start_time = time.time()
        timestamp = int(start_time * 1000) % (2**32)
        await _send_to_mqtt_gateway(conn, opus_packet, timestamp, sequence)
    else:
        render_packet = opus_packet
        if getattr(conn, 'voice_frame_ms', 60) == 20:
            from core.utils.voice_frames import packet_ms
            duration = packet_ms(opus_packet)
            if pacer is not None and pacer.indexed:
                opus_packet = pacer.envelope(duration, opus_packet)
            else:
                opus_packet = playback_pause.envelope(conn, sentence, duration, opus_packet)
            if playback_pause.supported(conn):
                probe = getattr(conn, 'playback_probe', None)
                if (probe and probe[0] == sentence and probe[3] == 'playback_resumed'
                        and probe != flow_control.get('resumed_probe')):
                    resumed_probe = probe
            elif packet_index < PRE_BUFFER_COUNT:
                flow_control['buffer_ms'] = flow_control.get('buffer_ms', 0) + duration
            flow_control['last_ms'] = duration
        if packet_index == 0 and getattr(conn, 'welcome_msg', {}).get('features', {}).get('playback_started_ack'):
            diagnostic(conn, 'expect_output_receipt', flow_control['sentence_id'],
                       getattr(conn, 'formal_timing_sent', None) == flow_control['sentence_id'])
        started = s31_playback_flow.playback_clock() if pacer is not None else None
        await conn.websocket.send(opus_packet)
        if pacer is not None and duration is not None:
            pacer.sent(duration, entered, started, s31_playback_flow.playback_clock())
        if _current_sentence(conn, flow_control['sentence_id']) and not conn.client_abort:
            from core.utils.direct_interruption import sent_audio
            sent_audio(conn, flow_control['sentence_id'], render_packet)

    diagnostic(conn, "audio_progress", flow_control.get("sentence_id"))

    if packet_index == 0:
        diagnostic(conn, "mark", "first_audio", flow_control.get("sentence_id"))

    # 更新流控状态
    flow_control["packet_count"] = packet_index + 1
    flow_control["sequence"] = sequence + 1
    if playback_pause.supported(conn) and duration is not None:
        flow_control['sent_ms'] = flow_control.get('sent_ms', 0) + duration
        if resumed_probe:
            flow_control['resumed_probe'] = resumed_probe
            controller.rebase_at_current_packet(duration)


async def send_tts_message(conn: "ConnectionHandler", state, text=None, sentence_id=None):
    """发送 TTS 状态消息"""
    sentence_id = conn.sentence_id if sentence_id is None else sentence_id
    if not _current_sentence(conn, sentence_id) or (text is None and state == "sentence_start"):
        return False
    if state in ('start', 'sentence_start') and (
            not _approved_scope(conn, sentence_id)
            or (playback_pause.supported(conn) and conn.client_abort)):
        return False
    wake_scope = None
    if state == 'start':
        features = (getattr(conn, 'welcome_msg', None) or {}).get('features', {})
        window = getattr(conn, 's31_listen_window', None)
        if (features.get('s31_greeting_handoff_v1') is True and window is not None
                and not window.idle and window.current(conn)):
            wake_scope = (window.kind, window.ticket)
        # The board fences old remote starts during its local listening prompt.
        # Wait only at the wire; recognition and synthesis can run throughout.
        wake = getattr(conn, 's31_listening_wake', None)
        waiter = getattr(conn, 's31_wake_finished', None)
        if wake_scope is None and wake and wake[2] and waiter and waiter[0] == wake[0]:
            try:
                await asyncio.wait_for(waiter[1].wait(), timeout=3.4)
            except asyncio.TimeoutError:
                conn.logger.bind(tag=TAG).warning("S31 prompt end receipt timed out ticket={}", wake[0])
            if (not _current_sentence(conn, sentence_id) or conn.client_abort
                    or (getattr(conn, 's31_listening_wake', None) or (None,))[0] != wake[0]
                    or not _approved_scope(conn, sentence_id)):
                return False
        from core.utils.playback_receipts import before_new_playback
        stop = getattr(conn, 'playback_stop_pending', None)
        local_cut = getattr(conn, 's31_local_cut_scope', None)
        owns_stop = (wake_scope is not None and wake_scope[0] == 'interrupt'
                     and isinstance(stop, dict) and stop.get('session_id') == conn.session_id
                     and local_cut == (conn.session_id, wake_scope[1], stop.get('sentence_id')))
        if not owns_stop:
            await before_new_playback(conn)
        if not _current_sentence(conn, sentence_id):
            return False
        if wake_scope is not None and (not window.current(conn) or window.idle):
            return False
    if state in ('start', 'sentence_start') and playback_pause.supported(conn):
        if not await _await_playback(conn, sentence_id) or not _approved_scope(conn, sentence_id):
            return False
    message = {"type": "tts", "state": state, "session_id": conn.session_id}
    if wake_scope is not None:
        message["wake_kind"], message["wake_ticket"] = wake_scope
    fenced = (getattr(conn, 'voice_frame_ms', 60) == 20 and sentence_id
              and getattr(conn, 'wire_fenced_sentence', None) == sentence_id)
    if fenced or getattr(conn, 'features', {}).get('audio_sentence_id') is True:
        message['sentence_id'] = sentence_id
    if state == 'start' and sentence_id and s31_playback_flow.eligible(conn):
        pacer = s31_playback_flow.current(conn, sentence_id)
        if pacer is None:
            pacer = s31_playback_flow.create(conn, sentence_id)
            conn.s31_playback_flow = pacer
        message['s31_playback_flow'] = True
        if pacer.indexed:
            message['s31_playback_flow_v2'] = True
        message['sentence_id'] = sentence_id
    negotiated = getattr(conn, 'welcome_msg', {}).get('features', {})
    if (state == 'start' and sentence_id and negotiated.get('local_barge_in') is True
            and (negotiated.get('urgent_barge_in') is not True or playback_pause.supported(conn))):
        from core.utils.direct_interruption import enabled
        if enabled(conn):
            message['local_barge_in'] = True
    if fenced and state == 'sentence_start' and getattr(conn, 'formal_timing_sent', None) != sentence_id:
        sample = diagnostic(conn, 'formal_capture_sample', sentence_id)
        if type(sample) is int:
            message['speech_end_sample'] = sample
            conn.formal_timing_sent = sentence_id
    page = getattr(text, 'reading_page', None)
    if state == 'sentence_start' and page:
        message['readingPage'] = page
    cue = getattr(text, 'cue', None)
    if state == 'sentence_start' and isinstance(cue, dict):
        from core.utils.education_audio import valid_cue
        normalized = valid_cue(cue)
        card_id = cue.get('cardId')
        if normalized and isinstance(card_id, str) and 1 <= len(card_id) <= 64:
            message['education'] = {**normalized, 'cardId': card_id}
            conn.education_playback_word = normalized['word']
            conn.education_playback_sentence = sentence_id
            conn.education_playback_kind = normalized['kind']
            conn.education_playback_duration_ms = normalized['durationMs']
            current_card = getattr(conn, 'last_education_card', None)
            conn.education_pinyin_character = (current_card.get('character','')
                if normalized['kind']=='pinyin' and isinstance(current_card,dict)
                and current_card.get('id')==card_id else '')
    if text is not None:
        message["text"] = textUtils.check_emoji(text)
        if state == "sentence_start":
            from core.utils.speech_input import remember_playback
            remember_playback(conn, message["text"])

    # TTS播放结束
    if state == "stop":
        # 保存当前的 sentence_id，用于后续判断是否是当前轮次
        current_sentence_id = sentence_id
        # 播放提示音
        tts_notify = conn.config.get("enable_stop_tts_notify", False)
        if tts_notify:
            stop_tts_notify_voice = conn.config.get(
                "stop_tts_notify_voice", "config/assets/tts_notify.mp3"
            )
            audios = await audio_to_data(stop_tts_notify_voice, is_opus=True)
            if not _current_sentence(conn, sentence_id):
                return False
            await sendAudio(conn, audios, sentence_id=sentence_id)
        # Complete the same queue before final STOP, including ordered text.
        if await _wait_for_audio_completion(conn) is False:
            return False
        if not await _await_playback(conn, current_sentence_id):
            return False

        # 检查是否是当前轮次
        if not _current_sentence(conn, current_sentence_id):
            return False

        if getattr(conn,'education_playback_sentence',None)==sentence_id:
            flow=getattr(conn,'audio_flow_control',{})
            conn.logger.bind(tag=TAG).info(
                'Learning audio delivery end: sentence={}; kind={}; frames={}; cueMs={}',
                sentence_id,getattr(conn,'education_playback_kind',''),
                flow.get('packet_count',0) if flow.get('sentence_id')==sentence_id else 0,
                getattr(conn,'education_playback_duration_ms',0))

        flow = getattr(conn, 'audio_flow_control', {})
        sent_audio = flow.get('sentence_id') == sentence_id and flow.get('packet_count', 0) > 0
        if (sent_audio and not conn.client_abort and sentence_id
                and negotiated.get('s31_voice_standby_keep_v1') is True
                and getattr(conn, 's31_voice_standby_sentence', None) == sentence_id):
            message['s31_voice_standby'] = True
            message['s31_voice_standby_keep'] = True
        ordered = getattr(conn, 'ordered_output', None)
        if (negotiated.get('s31_reply_notice_v1') is True and not conn.client_abort and not sent_audio
                and sentence_id and ordered is not None and ordered.sentence == sentence_id):
            notice = getattr(conn, 's31_reply_notice', None)
            text = (notice[1] if notice and notice[0] == sentence_id
                    else '这次暂时没有语音，请再试一次。')
            conn.wire_start_pending = None
            await send_display_message(conn, text, sentence_id=sentence_id)
            if not _current_sentence(conn, sentence_id):
                return False

        # 停止音频发送循环（仅在流控器已初始化时调用）
        if hasattr(conn, "audio_rate_controller") and conn.audio_rate_controller:
            conn.audio_rate_controller.stop_sending()

    # 发送消息到客户端
    from core.utils.pet_reminder_receipts import before_reminder_tts_send, after_reminder_tts_send
    before_reminder_tts_send(conn, state, sentence_id)
    if state == 'start':
        playback_pause.begin_ordered_output(conn, sentence_id)
    try:
        await conn.websocket.send(json.dumps(message))
    except BaseException:
        if state == 'start':
            playback_pause.end_ordered_output(conn, sentence_id, completed=False)
        raise
    if message.get('s31_voice_standby') is True:
        conn.s31_voice_standby_stop_sent = sentence_id
        conn.logger.bind(tag=TAG).info('S31_VOICE_STANDBY_STOP_SENT sentence={} keep=True', sentence_id)
    proof = getattr(conn, 's31_playback_proof', None)
    if proof is not None and _current_sentence(conn, sentence_id) and not conn.client_abort:
        if state == 'sentence_start':
            proof.sentence_text(sentence_id, message.get('text', ''))
        elif state == 'stop':
            flow = getattr(conn, 'audio_flow_control', {})
            if flow.get('sentence_id') == sentence_id:
                proof.finished_sending(sentence_id, flow.get('sent_ms', 0), flow.get('packet_count', 0))
    # A blocked/failed STOP is not completed playback. Its eventual completion
    # also cannot clear the speaking state of a newer reply after an interrupt.
    if state == 'stop' and _current_sentence(conn, sentence_id):
        playback_pause.end_ordered_output(conn, sentence_id, completed=not getattr(conn, 'client_abort', False))
        conn.clearSpeakStatus()
        direct = getattr(conn, 'duplex_speech', None)
        if direct and direct.sentence == sentence_id and not direct.triggered:
            conn.duplex_speech = None
        conn.playback_stopped_at = time.monotonic()
    after_reminder_tts_send(conn, state, sentence_id)
    from core.utils.monitor_delivery import monitor_tts_sent
    monitor_tts_sent(conn, state, sentence_id)
    if state == 'sentence_start' and learning_trace.directory is not None:
        sentence = getattr(conn, 'sentence_id', None)
        previous = getattr(conn, 'learning_trace_spoken_sentence', None)
        pending = getattr(conn, 'learning_trace_spoken_task', None)
        if sentence != previous and (pending is None or pending.done()):
            conn.learning_trace_spoken_sentence = sentence
            conn.learning_trace_spoken_task = asyncio.create_task(learning_trace.record(
                conn, message.get('text', ''), 'TTS', getattr(conn, 'education_mode', {}),
                'FIRST_SENT_SEGMENT'))

    return True


async def send_stt_message(conn: "ConnectionHandler", text, sentence_id=None, *,
                           defer_audio_start=False, verified_owner=False):
    """发送 STT 状态消息"""
    # Legacy fixed-file prompts opt into a captured sentence. Other callers
    # retain their existing unguarded signature and wire messages.
    guarded = sentence_id is not None
    def current():
        return (not guarded or (_current_sentence(conn, sentence_id)
                                and not getattr(conn, 'client_abort', False)))
    if not current():
        return
    tts_kwargs = {'sentence_id': sentence_id} if guarded else {}
    end_prompt_str = conn.config.get("end_prompt", {}).get("prompt")
    if end_prompt_str and end_prompt_str == text:
        await send_tts_message(conn, "start", **tts_kwargs)
        return

    # 解析JSON格式，提取实际的用户说话内容
    display_text = text
    try:
        # 尝试解析JSON格式
        if text.strip().startswith("{") and text.strip().endswith("}"):
            parsed_data = json.loads(text)
            if isinstance(parsed_data, dict) and "content" in parsed_data:
                # 如果是包含说话人信息的JSON格式，只显示content部分
                display_text = parsed_data["content"]
                # 保存说话人信息到conn对象
                if "speaker" in parsed_data:
                    conn.current_speaker = parsed_data["speaker"]
    except (json.JSONDecodeError, TypeError):
        # 如果不是JSON格式，直接使用原始文本
        display_text = text
    stt_text = textUtils.get_string_no_punctuation_or_emoji(display_text)
    if stt_text and verified_owner:
        stt_text = "主人 · " + stt_text
    message = {"type": "stt", "text": stt_text, "session_id": conn.session_id}
    if guarded and defer_audio_start:
        from core.utils.s31_dialogue_ui import supports_dialogue_ui
        if stt_text and supports_dialogue_ui(conn):
            message["caption_sentence_id"] = sentence_id
    await conn.websocket.send(json.dumps(message))
    if not current() or defer_audio_start:
        return
    await send_tts_message(conn, "start", **tts_kwargs)
    if not current():
        return
    # 发送start消息后客户端状态会处于说话中状态，同步服务端状态
    conn.client_is_speaking = True


def display_message(conn, text, sentence_id):
    message = {"type": "stt", "text": text, "session_id": conn.session_id}
    if (sentence_id and getattr(conn, 'welcome_msg', {}).get('features', {})
            .get('s31_reply_notice_v1') is True):
        message['reply_sentence_id'] = sentence_id
    return message


async def send_display_message(conn: "ConnectionHandler", text, *, sentence_id=None):
    """Display text without starting a second audio reply."""
    if sentence_id is not None and (not _current_sentence(conn, sentence_id)
                                    or getattr(conn, 'client_abort', False)):
        return
    await conn.websocket.send(json.dumps(display_message(conn, text, sentence_id)))
