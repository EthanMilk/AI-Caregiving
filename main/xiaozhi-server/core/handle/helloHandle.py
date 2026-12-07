from core.utils.s31_device_scope import S31_DEVICE_MAC
import time
import json
import uuid
import random
import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler
from core.utils.dialogue import Message
from core.utils.util import audio_to_data, audio_file_to_wav_bytes
from core.providers.tts.dto.dto import SentenceType
from core.utils.wakeup_word import WakeupWordsConfig
from core.utils.s31_owner_voiceprint import requires_owner_voice
from core.handle.sendAudioHandle import sendAudioMessage, send_tts_message
from core.utils.util import remove_punctuation_and_length, opus_datas_to_wav_bytes
from core.providers.tools.device_mcp import MCPClient, send_mcp_initialize_message

TAG = __name__

WAKEUP_CONFIG = {
    "refresh_time": 10,
    "responses": [
        "我一直都在呢，您请说。",
        "在的呢，请随时吩咐我。",
        "来啦来啦，请告诉我吧。",
        "您请说，我正听着。",
        "请您讲话，我准备好了。",
        "请您说出指令吧。",
        "我认真听着呢，请讲。",
        "请问您需要什么帮助？",
        "我在这里，等候您的指令。",
    ],
}

# 创建全局的唤醒词配置管理器
wakeup_words_config = WakeupWordsConfig()

# 用于防止并发调用wakeupWordsResponse的锁
_wakeup_response_lock = asyncio.Lock()


async def handleHelloMessage(conn: "ConnectionHandler", msg_json):
    """处理hello消息"""
    if getattr(conn, "audio_hello_received", False):
        await conn.websocket.send(json.dumps(conn.welcome_msg))
        return
    conn.welcome_msg = dict(conn.welcome_msg)
    audio_params = msg_json.get("audio_params")
    if audio_params:
        format = audio_params.get("format")
        conn.logger.bind(tag=TAG).debug(f"客户端音频格式: {format}")
        conn.audio_format = format
        conn.welcome_msg["audio_params"] = audio_params
    features = msg_json.get("features")
    features = features if isinstance(features, dict) else {}
    conn.companion_plan_capable = features.get('s31_companion_plan_v1') is True
    from core.utils.voice_frames import accepts_short_frames
    short = accepts_short_frames(conn, msg_json, audio_params, features)
    conn.voice_frame_ms = 20 if short else 60
    if short:
        conn.welcome_msg["audio_params"] = {**audio_params, "frame_duration": 20}
    welcome_features = conn.welcome_msg.get('features', {})
    welcome_features = welcome_features if isinstance(welcome_features, dict) else {}
    local_barge = (short and features.get('local_barge_in') is True
                           and features.get('audio_stop_ack') is True
                           and features.get('playback_started_ack') is True
                           and features.get('audio_sentence_id') is True
                           and features.get('voice_interrupt') == 'asr')
    urgent_barge = (local_barge and features.get('urgent_barge_in') is True
                    and str(getattr(conn, 'device_id', '')).lower() == S31_DEVICE_MAC)
    # Native wake and indexed capture still use urgent_barge_in. Only the
    # board's autonomous speaker stop has to wait for the server's verdict.
    owner_voice = requires_owner_voice(conn)
    owner_pause = urgent_barge and owner_voice and features.get('s31_owner_pause_v1') is True
    local_prompt = urgent_barge and owner_voice and features.get('s31_listening_wake_prompt_v1') is True
    conn.welcome_msg = {**conn.welcome_msg, 'features': {
        **welcome_features, 'opus20_v1': short,
        'local_barge_in': local_barge and not owner_voice,
        'urgent_barge_in': urgent_barge,
        's31_owner_pause_v1': owner_pause,
        's31_wake_flow_v1': (owner_pause and local_prompt and features.get('s31_wake_ready_v1') is True
                              and features.get('s31_wake_flow_v1') is True),
        's31_listen_window_v1': (owner_pause and local_prompt and features.get('s31_wake_ready_v1') is True
                                  and features.get('s31_wake_flow_v1') is True
                                  and features.get('s31_listen_window_v1') is True),
        's31_cold_greeting_end_v1': (owner_pause and local_prompt
                                    and all(features.get(key) is True for key in (
                                        's31_wake_ready_v1', 's31_wake_flow_v1',
                                        's31_listen_window_v1', 's31_cold_greeting_end_v1'))),
        's31_repeat_wake_v1': (owner_pause and local_prompt and features.get('s31_wake_ready_v1') is True
                               and features.get('s31_wake_flow_v1') is True and features.get('s31_named_wake_cut_v1') is True
                               and features.get('s31_stream_wake_v1') is True and features.get('s31_repeat_wake_v1') is True),
        's31_greeting_handoff_v1': (owner_pause and local_prompt
                                    and all(features.get(key) is True for key in (
                                        's31_wake_ready_v1', 's31_wake_flow_v1',
                                        's31_listen_window_v1', 's31_named_wake_cut_v1',
                                        's31_greeting_handoff_v1'))),
        's31_stream_wake_v1': (owner_pause and local_prompt and features.get('s31_wake_ready_v1') is True
                               and features.get('s31_wake_flow_v1') is True and features.get('s31_named_wake_cut_v1') is True
                               and features.get('s31_stream_wake_v1') is True),
        's31_wake_route_v1': (owner_pause and local_prompt and all(features.get(key) is True for key in (
            's31_wake_ready_v1', 's31_wake_flow_v1', 's31_named_wake_cut_v1', 's31_stream_wake_v1',
            's31_greeting_handoff_v1', 's31_wake_route_v1'))),
        's31_named_wake_cut_v1': (owner_pause and local_prompt and features.get('s31_wake_ready_v1') is True
                                   and features.get('s31_wake_flow_v1') is True
                                   and features.get('s31_named_wake_cut_v1') is True),
        's31_playback_flow_v2': (owner_pause and local_prompt
                                 and not getattr(conn, 'conn_from_mqtt_gateway', False)
                                 and features.get('s31_playback_flow_v2') is True),
        's31_question_cue_v1': (owner_pause and local_prompt and features.get('s31_wake_flow_v1') is True
                                and features.get('s31_question_cue_v1') is True),
        's31_question_cue_v2': (urgent_barge and features.get('s31_speech_end_v1') is True
                                and features.get('s31_question_cue_v2') is True),
        's31_question_cue_v3': (urgent_barge and features.get('s31_speech_end_v1') is True
                                and features.get('s31_question_cue_v3') is True),
        's31_question_cue_v4': (urgent_barge and features.get('s31_speech_end_v1') is True
                                 and features.get('s31_question_cue_v3') is True
                                 and features.get('s31_question_cue_v4') is True),
        's31_single_question_cue_v1': (urgent_barge and all(features.get(key) is True for key in (
            's31_speech_end_v1', 's31_question_cue_v4', 's31_question_cue_v5', 's31_single_question_cue_v1'))),
        's31_question_cue_v5': (urgent_barge and features.get('s31_speech_end_v1') is True
                                  and features.get('s31_question_cue_v4') is True
                                  and features.get('s31_question_cue_v5') is True),
        's31_speech_end_v1': urgent_barge and features.get('s31_speech_end_v1') is True,
        's31_wake_ready_v1': urgent_barge and features.get('s31_wake_ready_v1') is True,
        's31_listening_wake_prompt_v1': local_prompt,
        's31_reply_notice_v1': urgent_barge and features.get('s31_reply_notice_v1') is True,
        's31_voice_standby_v1': urgent_barge and features.get('s31_voice_standby_v1') is True,
        's31_voice_standby_keep_v1': (urgent_barge and features.get('s31_voice_standby_v1') is True
                                     and features.get('s31_voice_standby_keep_v1') is True),
        'playback_pause_v1': urgent_barge and not owner_voice and features.get('playback_pause_v1') is True,
        'playback_started_ack': (features.get('playback_started_ack') is True
                                 and features.get('audio_sentence_id') is True),
        'audio_continuity': isinstance(features, dict) and features.get('audio_continuity') is True}}
    conn.s31_quality_session = conn.welcome_msg['features']['s31_reply_notice_v1']
    conn.interruption_mode = "asr" if isinstance(features, dict) and features.get("voice_interrupt") == "asr" else "vad"
    from core.utils.audio_input import AudioInputQueue
    queue = getattr(conn, 'asr_audio_queue', None)
    if urgent_barge and isinstance(queue, AudioInputQueue):
        queue.allow_capture_backlog()
    if not getattr(conn, "audio_hello_received", False):
        # ASR-confirmed full duplex starts at listen.start/detect. The encoded
        # wake-word cache sent before that boundary is not a second question.
        conn.audio_capture_ready = conn.interruption_mode != "asr"
        if urgent_barge:
            conn.dialogue_input_phase = 'awaiting_activation'
        conn.audio_hello_received = True
    if features:
        conn.logger.bind(tag=TAG).debug(f"客户端特性: {features}")
        conn.features = features
        if features.get("mcp"):
            conn.logger.bind(tag=TAG).debug("客户端支持MCP")
            conn.mcp_client = MCPClient()
        if features.get("aec"):
            conn.logger.bind(tag=TAG).debug("客户端启用了服务端AEC")
            conn.client_aec = True

    from core.utils import s31_control
    control_enabled = (conn.welcome_msg["features"].get("playback_pause_v1") is True
                       and s31_control.begin(conn, features))
    from core.utils import s31_playback_proof
    proof_enabled = not control_enabled and s31_playback_proof.begin(conn, features)
    conn.welcome_msg["features"]["playback_control_v1"] = control_enabled or proof_enabled
    await conn.websocket.send(json.dumps(conn.welcome_msg))
    prewarm = getattr(conn, "prewarm_bound_s31_output", None)
    if prewarm is not None:
        prewarm()
    if control_enabled:
        s31_control.start(conn)

    # The device waits for the server hello before processing MCP messages.
    if features and features.get("mcp"):
        asyncio.create_task(send_mcp_initialize_message(conn))


async def checkWakeupWords(conn: "ConnectionHandler", text):
    if getattr(conn, 'read_config_from_api', False):
        # Legacy ASR clients may deliver a standalone configured wake as text.
        # A managed pet opens listening silently even with an old greeting cache.
        _, normalized = remove_punctuation_and_length(text)
        if normalized in conn.config.get('wakeup_words', []):
            return True
    enable_wakeup_words_response_cache = conn.config[
        "enable_wakeup_words_response_cache"
    ]

    # 等待tts初始化，最多等待3秒
    start_time = time.time()
    while time.time() - start_time < 3:
        if conn.tts:
            break
        await asyncio.sleep(0.1)
    else:
        return False

    if not enable_wakeup_words_response_cache:
        return False

    _, filtered_text = remove_punctuation_and_length(text)
    if filtered_text not in conn.config.get("wakeup_words"):
        return False

    conn.wake_guard_until = time.monotonic() + 0.35
    await send_tts_message(conn, "start")

    # 获取当前音色
    voice = getattr(conn.tts, "voice", "default")
    if not voice:
        voice = "default"

    # 获取唤醒词回复配置
    response = wakeup_words_config.get_wakeup_response(voice)
    if not response or not response.get("file_path"):
        response = {
            "voice": "default",
            "file_path": "config/assets/wakeup_words_short.wav",
            "time": 0,
            "text": "我在这里哦！",
        }

    # 获取音频数据
    opus_packets = await audio_to_data(response.get("file_path"), use_cache=False)
    # 播放唤醒词回复
    conn.client_abort = False

    # 将唤醒词回复视为新会话，生成新的 sentence_id，确保流控器重置
    conn.sentence_id = str(uuid.uuid4().hex)

    conn.logger.bind(tag=TAG).info(f"播放唤醒词回复: {response.get('text')}")
    await sendAudioMessage(conn, SentenceType.FIRST, opus_packets, response.get("text"))
    await sendAudioMessage(conn, SentenceType.LAST, [], None)

    # 补充对话
    conn.dialogue.put(Message(role="assistant", content=response.get("text")))

    # 检查是否需要更新唤醒词回复
    if time.time() - response.get("time", 0) > WAKEUP_CONFIG["refresh_time"]:
        if not _wakeup_response_lock.locked():
            asyncio.create_task(wakeupWordsResponse(conn))
    return True


async def wakeupWordsResponse(conn: "ConnectionHandler"):
    if not conn.tts:
        return

    try:
        # 尝试获取锁，如果获取不到就返回
        if not await _wakeup_response_lock.acquire():
            return

        # 从预定义回复列表中随机选择一个回复
        result = random.choice(WAKEUP_CONFIG["responses"])
        if not result or len(result) == 0:
            return

        # 生成TTS音频
        tts_result = await asyncio.to_thread(conn.tts.to_tts, result)
        if not tts_result:
            return

        # 获取当前音色
        voice = getattr(conn.tts, "voice", "default")

        # 保留的 TTS 音频是文件路径而非 Opus 帧：直接转目标采样率 wav，跳过有损 Opus 往返
        if isinstance(tts_result, str):
            wav_bytes = await asyncio.to_thread(
                audio_file_to_wav_bytes, tts_result, conn.sample_rate
            )
        else:
            wav_bytes = opus_datas_to_wav_bytes(tts_result, sample_rate=conn.sample_rate)
        file_path = wakeup_words_config.generate_file_path(voice)
        with open(file_path, "wb") as f:
            f.write(wav_bytes)
        # 更新配置
        wakeup_words_config.update_wakeup_response(voice, file_path, result)
    finally:
        # 确保在任何情况下都释放锁
        if _wakeup_response_lock.locked():
            _wakeup_response_lock.release()
