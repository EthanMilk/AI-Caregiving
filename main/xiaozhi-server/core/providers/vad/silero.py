import time
import os
import math
import re
import numpy as np
import onnxruntime
from config.logger import setup_logging
from core.providers.vad.base import VADProviderBase

TAG = __name__
logger = setup_logging()
REALTIME_IDLE_REFRESH_SAMPLES = 32768  # About two seconds of confirmed quiet at 16 kHz.
OPEN_LESSON_SILENCE_MS = 1800
S31_SHORT_SILENCE_MS = 448
S31_CONVERSATION_SILENCE_MS = 672
S31_CONFIRMED_SHORT_MS = 416
S31_CONFIRMED_CONVERSATION_MS = 576


class VADProvider(VADProviderBase):
    def __init__(self, config):
        logger.bind(tag=TAG).info("SileroVAD", config)

        model_path = os.path.join(
            config["model_dir"], "src", "silero_vad", "data", "silero_vad.onnx"
        )
        opts = onnxruntime.SessionOptions()
        opts.inter_op_num_threads = 1
        opts.intra_op_num_threads = 1
        self.session = onnxruntime.InferenceSession(
            model_path, providers=["CPUExecutionProvider"], sess_options=opts
        )

        threshold = config.get("threshold", "0.5")
        threshold_low = config.get("threshold_low", "0.2")
        min_silence_duration_ms = config.get("min_silence_duration_ms", "1000")

        self.vad_threshold = float(threshold) if threshold else 0.5
        self.vad_threshold_low = float(threshold_low) if threshold_low else 0.2

        self.silence_threshold_ms = (
            int(min_silence_duration_ms) if min_silence_duration_ms else 1000
        )
        self.realtime_silence_threshold_ms = int(
            config.get("realtime_silence_duration_ms") or self.silence_threshold_ms
        )
        dictionary_pause = config.get('chinese_dictionary_silence_duration_ms')
        self.dictionary_silence_threshold_ms = 0
        if dictionary_pause is not None:
            if (type(dictionary_pause) not in (int, str)
                    or not re.fullmatch(r'\d{3,4}', str(dictionary_pause))
                    or not 320 <= int(dictionary_pause) <= 1500):
                raise ValueError('chinese_dictionary_silence_duration_ms must be 320..1500')
            self.dictionary_silence_threshold_ms = int(dictionary_pause)

        self.frame_window_threshold = 3
        # Optional detector-only conditioning for weak microphone capture.
        # The original PCM must still go to ASR, echo checks and recordings.
        try:
            maximum_gain = float(config.get("max_input_gain", 1.0))
        except (TypeError, ValueError):
            maximum_gain = 1.0
        self.max_input_gain = maximum_gain if math.isfinite(maximum_gain) and 1 <= maximum_gain <= 8 else 1.0
        self.speech_assist_factory = None
        if str(config.get('speech_assist', False)).lower() in {'true', '1', 'yes'}:
            import webrtcvad
            self.speech_assist_factory = lambda: webrtcvad.Vad(3)

    def _init_connection_state(self, conn):
        """为连接初始化独立的 VAD 状态"""
        generation = getattr(conn, 'audio_input_generation', 0)
        utterance = getattr(conn, 'asr_utterance_generation', 0)
        if (getattr(conn, '_vad_capture_generation', generation) != generation
                or getattr(conn, '_vad_utterance_generation', utterance) != utterance):
            # listen.start/resync or a completed endpoint starts new audio.
            # Reusing the old RNN and gain envelope can suppress the next
            # short command even though the ASR buffer itself was cleared.
            self.release_conn_resources(conn)
        conn._vad_capture_generation = generation
        conn._vad_utterance_generation = utterance
        if not hasattr(conn, "_vad_state"):
            conn._vad_state = np.zeros((2, 1, 128), dtype=np.float32)
        if not hasattr(conn, "_vad_context"):
            conn._vad_context = np.zeros((1, 64), dtype=np.float32)
        if not hasattr(conn, "vad_silence_samples"):
            conn.vad_silence_samples = 0
        if getattr(self, 'speech_assist_factory', None) and not hasattr(conn, '_vad_assist'):
            from core.providers.vad.speech_assist import SpeechAssist
            conn._vad_assist = SpeechAssist(self.speech_assist_factory())

    def release_conn_resources(self, conn):
        """释放连接的 VAD 资源（连接关闭时调用）"""
        for attr in ("_vad_state", "_vad_context", "vad_silence_samples",
                     "_vad_input_peak", "_vad_last_input_gain", "_vad_last_probability", "_vad_idle_samples",
                     "_vad_capture_generation", "_vad_utterance_generation", "_vad_assist", "_vad_last_assist",
                     "_s31_neural_voice"):
            if hasattr(conn, attr):
                try:
                    delattr(conn, attr)
                except Exception:
                    pass

    def _condition_input(self, conn, samples):
        maximum = getattr(self, "max_input_gain", 1.0)
        if maximum <= 1:
            conn._vad_last_input_gain = 1.0
            return samples
        # Attack immediately on a loud/nearby voice; release over about 0.4s.
        # The peak envelope and neural context belong to this connection.
        peak = max(float(np.max(np.abs(samples))), getattr(conn, "_vad_input_peak", 0.0) * .95)
        conn._vad_input_peak = peak
        gain = min(maximum, max(1.0, .25 / max(peak, 1e-8)))
        conn._vad_last_input_gain = gain
        return samples * gain

    def _endpoint_silence_ms(self, conn):
        if conn.client_listen_mode != 'realtime':
            return self.silence_threshold_ms
        ordinary = getattr(self, 'realtime_silence_threshold_ms', self.silence_threshold_ms)
        short = getattr(self, 'dictionary_silence_threshold_ms', 0)
        mode = getattr(conn, 'education_mode', {})
        minimum=mode.get('answerMinChars',0)
        if (mode.get('kind')=='lesson' and not mode.get('query')
                and type(minimum) is int and 4<=minimum<=8
                and not getattr(conn,'client_is_speaking',False)):
            # Open answers contain explanations and examples separated by
            # normal sentence pauses. Do not start the teacher's reply after
            # the first sentence. Playback stop recognition keeps its path.
            return max(ordinary,OPEN_LESSON_SILENCE_MS)
        # Only an authorized Chinese dictionary context has compact navigation
        # turns. Keep hesitation time for ordinary speech, English spelling,
        # lesson answers and story retelling. PCM and VAD evidence are unchanged.
        # The LCD can time out while this query remains resumable. Its display
        # lifetime must not change how the next complete voice turn is ended.
        from core.utils.s31_streaming_input import owner_left_dictionary
        new_question = mode.get('kind') == 'dictionary' and owner_left_dictionary(conn)
        if (not new_question and short and mode.get('kind') == 'dictionary'
                and re.fullmatch(r'[\u3400-\u9fff]{1,16}', str(mode.get('query', '')))):
            return min(ordinary, short)
        from core.utils.owner_interruption import capturing, remote_question
        pause = capturing(conn)
        conversational = (not getattr(conn, 'client_is_speaking', False)
                          or remote_question(conn, pause) and pause.quiet)
        if (not mode.get('kind') or new_question) and conversational:
            from core.utils.fast_stop import capture_epoch
            from core.utils.owner_interruption import wake_flow_supported
            first = getattr(conn, 'asr_first_vad_window', None)
            last = getattr(conn, 'asr_vad_position', None)
            if (wake_flow_supported(conn) and type(first) is int and last
                    and last[0] == capture_epoch(conn)):
                spoken = (last[1] - first) & 0xffffffff
                if 7680 <= spoken <= 192000:
                    standard = S31_SHORT_SILENCE_MS if spoken <= 38400 else S31_CONVERSATION_SILENCE_MS
                    target = standard
                    if last[2] != 'SILERO_VOICE':
                        neural = getattr(conn, '_s31_neural_voice', None)
                        if (not neural or neural[0] != last[0]
                                or ((last[1] - neural[1]) & 0xffffffff) > 5120):
                            # The private speaker model independently checks for
                            # speech before returning MATCH. It must have finished
                            # on this exact still-current capture and last voice window.
                            from core.utils.s31_owner_voiceprint import question_cue_supported
                            from core.utils.owner_interruption import wake_followup
                            prepared = getattr(conn, 's31_owner_preparation', None)
                            owner = getattr(conn, 's31_owner_voiceprint', None)
                            if not (question_cue_supported(conn) and owner and prepared):
                                return ordinary
                            key, _, task = prepared
                            if (key != (last[0], last, owner, bool(wake_followup(conn)))
                                    or not task.done() or task.cancelled() or task.exception() is not None
                                    or task.result().outcome != 'MATCH'):
                                return ordinary
                            target = max(target, 704)
                        else:
                            target = max(target, 640)
                    hesitation = getattr(conn, 's31_utterance_hesitation_ms', (None, 0))
                    stable_live = getattr(getattr(conn, 'asr', None), 'stable_live_ending', None)
                    neural_quiet = (last[2] == 'SILERO_VOICE'
                                    and getattr(conn, '_vad_last_probability', 1.) <= .15)
                    if (neural_quiet and stable_live and conn.vad_silence_samples >= 6144
                            and stable_live(last[0], last[1])):
                        # A complete question matching the last faintly spoken
                        # words can finish promptly despite an earlier hesitation.
                        target = S31_SHORT_SILENCE_MS
                    else:
                        if neural_quiet and hesitation[0] != last[0] and conn.vad_silence_samples >= 5120:
                            from core.utils.s31_streaming_input import has_stable_question_end
                            if has_stable_question_end(conn, last[0]):
                                target = min(target, 384)
                        if hesitation[0] == last[0]:
                            target = max(target, hesitation[1] + 160)
                        if (neural_quiet
                                and (hesitation[0] != last[0] or hesitation[1] <= 320)
                                and conn._vad_last_probability <= .1
                                and conn.vad_silence_samples >= 7168):
                            target = min(target, 512)
                    confirmed_ms = (S31_CONFIRMED_SHORT_MS if standard == S31_SHORT_SILENCE_MS
                                    else S31_CONFIRMED_CONVERSATION_MS)
                    acoustic = getattr(conn, '_s31_neural_voice', None)
                    if (target == standard and ordinary >= standard and neural_quiet and stable_live
                            and pause is None and not mode.get('kind')
                            and (hesitation[0] != last[0] or hesitation[1] + 160 <= confirmed_ms)
                            and conn.vad_silence_samples >= confirmed_ms * 16
                            and getattr(conn, 'voice_frame_ms', 60) == 20
                            and not getattr(conn, 'audio_input_resyncing', False)
                            and acoustic and acoustic[0] == last[0]
                            and (last[1] - acoustic[1]) & 0xffffffff <= 1536
                            and stable_live(last[0], last[1], acoustic_end=acoustic[1])):
                        conn._s31_endpoint_continuation_ms = standard
                        return confirmed_ms
                    return min(ordinary, target)
        return ordinary

    def is_vad(self, conn, pcm_frame):
        # 手动模式：直接返回True，不进行实时VAD检测，所有音频都缓存
        if conn.client_listen_mode == "manual":
            return True

        try:
            self._init_connection_state(conn)

            # pcm_frame已经是处理后的PCM数据
            conn.client_audio_buffer.extend(pcm_frame)

            packet_have_voice = False
            while len(conn.client_audio_buffer) >= 512 * 2:
                chunk = conn.client_audio_buffer[: 512 * 2]
                conn.client_audio_buffer = conn.client_audio_buffer[512 * 2 :]

                audio_int16 = np.frombuffer(chunk, dtype=np.int16)
                audio_float32 = audio_int16.astype(np.float32) / 32768.0
                audio_float32 = self._condition_input(conn, audio_float32)
                audio_input = np.concatenate(
                    [conn._vad_context, audio_float32.reshape(1, -1)], axis=1
                ).astype(np.float32)

                ort_inputs = {
                    "input": audio_input,
                    "state": conn._vad_state,
                    "sr": np.array(16000, dtype=np.int64),
                }
                out, state = self.session.run(None, ort_inputs)

                conn._vad_state = state
                conn._vad_context = audio_input[:, -64:]
                speech_prob = out.item()
                conn._vad_last_probability = speech_prob
                assist = getattr(conn, '_vad_assist', None)
                assisted_voice = assist.observe(chunk, speech_prob) if assist is not None else False
                conn._vad_last_assist = assisted_voice

                # 双阈值判断
                if speech_prob >= self.vad_threshold or assisted_voice:
                    is_voice = True
                elif speech_prob <= self.vad_threshold_low:
                    is_voice = False
                else:
                    is_voice = conn.last_is_voice

                # 声音没低于最低值则延续前一个状态，判断为有声音
                conn.last_is_voice = is_voice

                # 更新滑动窗口
                conn.client_voice_window.append(is_voice)
                client_have_voice = (
                    assisted_voice or conn.client_voice_window.count(True) >= self.frame_window_threshold
                )
                # Assistance has already required 120 ms of continuous
                # strict acoustic evidence. Requiring three additional neural
                # windows can discard an entire short command at its end.
                packet_have_voice = packet_have_voice or client_have_voice

                # Endpointing follows the recorded PCM clock. Wi-Fi delivery
                # stalls and queued/burst processing are not recorded silence.
                sample_end = getattr(conn, 'processed_capture_sample_end', None)
                if type(sample_end) is int:
                    sample_end = (sample_end - len(conn.client_audio_buffer) // 2) & 0xffffffff
                if conn.client_have_voice and not client_have_voice:
                    conn.vad_silence_samples += 512
                    conn._s31_endpoint_continuation_ms = None
                    threshold_ms = self._endpoint_silence_ms(conn)
                    if conn.vad_silence_samples * 1000 >= threshold_ms * 16000:
                        if not conn.client_voice_stop and type(sample_end) is int:
                            from core.utils.asr_timing import vad_endpoint
                            vad_endpoint(conn, sample_end, threshold_ms,
                                         continuation_ms=conn._s31_endpoint_continuation_ms)
                        conn.client_voice_stop = True
                if client_have_voice:
                    if type(sample_end) is int:
                        from core.utils.asr_timing import vad_voice
                        if conn.vad_silence_samples >= 3072:
                            from core.utils.fast_stop import capture_epoch
                            epoch = capture_epoch(conn)
                            previous = getattr(conn, 's31_utterance_hesitation_ms', (None, 0))
                            longest = previous[1] if previous[0] == epoch else 0
                            conn.s31_utterance_hesitation_ms = (epoch, max(longest, conn.vad_silence_samples // 16))
                        if speech_prob >= self.vad_threshold:
                            from core.utils.fast_stop import capture_epoch
                            conn._s31_neural_voice = (capture_epoch(conn), sample_end)
                        vad_voice(conn, sample_end, assisted_voice and speech_prob < self.vad_threshold)
                    conn.vad_silence_samples = 0
                    # A 60 ms Opus packet can contain both the window that
                    # reaches the endpoint and the beginning of the next word.
                    # Decide after the entire packet, not the earlier window.
                    conn.client_voice_stop = False
                    conn.client_have_voice = True
                    conn.vad_last_voice_time = time.time() * 1000

                # A continuously open ESP32 stream can spend minutes adapting
                # to room noise. Refresh stale model state during quiet gaps
                # without changing the PCM, thresholds, or active endpoint.
                # ASR-confirmed full duplex also has quiet intervals while
                # the device speaks (AEC removes its own voice). Keeping the
                # old RNN through those gaps can suppress a whole short stop.
                quiet_duplex = (conn.client_listen_mode == 'realtime'
                                and getattr(conn, 'interruption_mode', None) == 'asr')
                if (conn.client_listen_mode in {"auto", "realtime"} and not conn.client_have_voice
                        and (not getattr(conn, "client_is_speaking", False) or quiet_duplex)
                        and speech_prob <= self.vad_threshold_low):
                    conn._vad_idle_samples = getattr(conn, "_vad_idle_samples", 0) + 512
                    if conn._vad_idle_samples >= REALTIME_IDLE_REFRESH_SAMPLES:
                        conn._vad_state.fill(0)
                        conn._vad_idle_samples = 0
                else:
                    conn._vad_idle_samples = 0

            # Preserve speech in an earlier window so it invalidates a stale
            # speculative transcript even if the last window is silent.
            return packet_have_voice
        except Exception as e:
            logger.bind(tag=TAG).error(f"Error processing audio packet: {e}")
