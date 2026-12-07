import json
import gzip
import uuid
import asyncio
import time
import aiohttp
import websockets
from core.providers.asr.base import ASRProviderBase, verified_cloud_capture, verified_cloud_request
from core.providers.asr.doubao_live import TRANSCRIPTION_TAIL_SAMPLES
from config.logger import setup_logging
from core.providers.asr.dto.dto import InterfaceType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()


class ASRProvider(ASRProviderBase):
    local_review_on_cloud = True
    verified_transcription_tail = TRANSCRIPTION_TAIL_SAMPLES

    def __init__(self, config, delete_audio_file):
        super().__init__()
        self.interface_type = InterfaceType.STREAM
        self.config = config
        self.api_key = (config.get("api_key") or "").strip()
        self.verified_turn_cloud = False
        self._transport = None
        self._warm = None
        self._warmed_at = 0.
        self._warmed_capture = None
        self._live_capture = None
        self._live_skip = None
        self._wake_stream = None
        self._wake_stream_timer = None
        self._closing_streams = set()
        self.text = ""
        self.asr_ws = None
        self.forward_task = None
        self.is_processing = False  # 添加处理状态标志
        self._is_stopping = False  # 添加停止标志，防止竞态条件

        # 配置参数
        self.appid = str(config.get("appid"))
        self.access_token = config.get("access_token")
        # 资源ID，用于区分不同的ASR模型（默认1.0模型小时版，v2版本使用seed-asr）
        self.resource_id = config.get("resource_id", "volc.bigasr.sauc.duration")

        self.boosting_table_name = config.get("boosting_table_name", "")
        self.correct_table_name = config.get("correct_table_name", "")
        self.output_dir = config.get("output_dir", "tmp/")
        self.delete_audio_file = delete_audio_file

        # 火山引擎ASR配置
        enable_multilingual = config.get("enable_multilingual", False)
        self.enable_multilingual = (
            False if str(enable_multilingual).lower() == "false" else True
        )
        if self.enable_multilingual:
            self.ws_url = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_nostream"
        else:
            self.ws_url = "wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async"
        self.uid = config.get("uid", "streaming_asr_service")
        self.workflow = config.get(
            "workflow", "audio_in,resample,partition,vad,fe,decode,itn,nlu_punctuate"
        )
        self.result_type = config.get("result_type", "single")
        self.format = config.get("format", "pcm")
        self.codec = config.get("codec", "pcm")
        self.rate = config.get("sample_rate", 16000)
        # language参数仅在多语种模式(bigmodel_nostream)下有效
        self.language = config.get("language") if self.enable_multilingual else None
        self.bits = config.get("bits", 16)
        self.channel = config.get("channel", 1)
        self.auth_method = config.get("auth_method", "token")
        self.secret = config.get("secret", "access_secret")
        end_window_size = config.get("end_window_size")
        self.end_window_size = int(end_window_size) if end_window_size else 200

    async def open_audio_channels(self, conn):
        from core.utils.s31_owner_voiceprint import TARGET_DEVICE, requires_owner_voice
        self.verified_turn_cloud = (str(getattr(conn, 'device_id', '')).lower() == TARGET_DEVICE
                                    or requires_owner_voice(conn))
        if self.verified_turn_cloud:
            # Local endpointing binds the complete question to its owner decision.
            # The upload itself still uses the streaming WebSocket protocol.
            self.interface_type = InterfaceType.NON_STREAM
        await super().open_audio_channels(conn)

    async def receive_audio(self, conn: "ConnectionHandler", pcm_frame, audio_have_voice):
        if self.verified_turn_cloud and audio_have_voice:
            capture = (getattr(conn, "audio_input_generation", 0),
                       getattr(conn, "asr_utterance_generation", 0))
            if capture != self._warmed_capture:
                self._warmed_capture = capture
                self.prepare_wake_input(conn, speaking=True)
        # 先调用父类方法处理基础逻辑
        await super().receive_audio(conn, pcm_frame, audio_have_voice)
        if self.verified_turn_cloud:
            return

        # 如果本次有声音，且之前没有建立连接
        if audio_have_voice and self.asr_ws is None and not self.is_processing:
            try:
                self.is_processing = True
                # 建立新的WebSocket连接
                headers = self.token_auth() if self.auth_method == "token" else None
                logger.bind(tag=TAG).info("正在连接豆包流式识别")

                self.asr_ws = await websockets.connect(
                    self.ws_url,
                    additional_headers=headers,
                    max_size=1000000000,
                    ping_interval=None,
                    ping_timeout=None,
                    close_timeout=10,
                )

                # 发送初始化请求
                request_params = self.construct_request(str(uuid.uuid4()))
                try:
                    payload_bytes = str.encode(json.dumps(request_params))
                    payload_bytes = gzip.compress(payload_bytes)
                    full_client_request = self.generate_header()
                    full_client_request.extend((len(payload_bytes)).to_bytes(4, "big"))
                    full_client_request.extend(payload_bytes)

                    await self.asr_ws.send(full_client_request)

                    # 等待初始化响应
                    init_res = await self.asr_ws.recv()
                    result = self.parse_response(init_res)
                    logger.bind(tag=TAG).info(f"收到初始化响应: {result}")

                    # 检查初始化响应
                    if "code" in result and result["code"] != 1000:
                        error_msg = f"ASR服务初始化失败: {result.get('payload_msg', {}).get('error', '未知错误')}"
                        logger.bind(tag=TAG).error(error_msg)
                        raise Exception(error_msg)

                except Exception as e:
                    logger.bind(tag=TAG).error(f"发送初始化请求失败: {str(e)}")
                    if hasattr(e, "__cause__") and e.__cause__:
                        logger.bind(tag=TAG).error(f"错误原因: {str(e.__cause__)}")
                    raise e

                # 启动接收ASR结果的异步任务
                self.forward_task = asyncio.create_task(self._forward_asr_results(conn))

                # 发送缓存的音频数据
                if conn.asr_audio and len(conn.asr_audio) > 0:
                    for cached_pcm in conn.asr_audio[-10:]:
                        try:
                            payload = gzip.compress(cached_pcm)
                            audio_request = bytearray(
                                self.generate_audio_default_header()
                            )
                            audio_request.extend(len(payload).to_bytes(4, "big"))
                            audio_request.extend(payload)
                            await self.asr_ws.send(audio_request)
                        except Exception as e:
                            logger.bind(tag=TAG).info(
                                f"发送缓存音频数据时发生错误: {e}"
                            )

            except Exception as e:
                logger.bind(tag=TAG).error(f"建立ASR连接失败: {str(e)}")
                if hasattr(e, "__cause__") and e.__cause__:
                    logger.bind(tag=TAG).error(f"错误原因: {str(e.__cause__)}")
                if self.asr_ws:
                    await self.asr_ws.close()
                    self.asr_ws = None
                self.is_processing = False
                return

        # 发送当前音频数据
        if self.asr_ws and self.is_processing and not self._is_stopping:
            try:
                payload = gzip.compress(pcm_frame)
                audio_request = bytearray(self.generate_audio_default_header())
                audio_request.extend(len(payload).to_bytes(4, "big"))
                audio_request.extend(payload)
                await self.asr_ws.send(audio_request)
            except Exception as e:
                logger.bind(tag=TAG).info(f"发送音频数据时发生错误: {e}")

    async def _forward_asr_results(self, conn: "ConnectionHandler"):
        try:
            while self.asr_ws and not conn.stop_event.is_set():
                # 获取当前连接的音频数据
                audio_data = conn.asr_audio
                try:
                    response = await self.asr_ws.recv()
                    result = self.parse_response(response)
                    logger.bind(tag=TAG).debug(f"收到ASR结果: {result}")

                    if "payload_msg" in result:
                        payload = result["payload_msg"]
                        # 检查是否是错误码1013（无有效语音）
                        if "code" in payload and payload["code"] == 1013:
                            # 静默处理，不记录错误日志
                            continue

                        if "result" in payload:
                            utterances = payload["result"].get("utterances", [])
                            # 检查duration和空文本的情况
                            if (
                                not self.enable_multilingual  # 注意：多语种模式不返回中间结果，需要等待最终结果
                                and payload.get("audio_info", {}).get("duration", 0)
                                > 2000
                                and not utterances
                                and not payload["result"].get("text")
                                and conn.client_listen_mode != "manual"
                            ):
                                logger.bind(tag=TAG).error(f"识别文本：空")
                                self.text = ""
                                if len(audio_data) > 15:  # 确保有足够音频数据
                                    await self.handle_voice_stop(conn, audio_data)
                                break

                            # 专门处理没有文本的识别结果（手动模式下可能已经识别完成但是没松按键）
                            elif not payload["result"].get("text") and not utterances:
                                # 多语种模式会持续返回空文本，直到最后返回完整结果，所以需要排除
                                if self.enable_multilingual:
                                    continue

                                if conn.client_listen_mode == "manual" and conn.client_voice_stop and len(audio_data) > 15:
                                    logger.bind(tag=TAG).debug("消息结束收到停止信号，触发处理")
                                    await self.handle_voice_stop(conn, audio_data)
                                    break

                            for utterance in utterances:
                                if utterance.get("definite", False):
                                    current_text = utterance["text"]
                                    logger.bind(tag=TAG).info(
                                        f"识别到文本: {current_text}"
                                    )

                                    # 手动模式下累积识别结果
                                    if conn.client_listen_mode == "manual":
                                        if self.text:
                                            self.text += current_text
                                        else:
                                            self.text = current_text

                                        # 在接收消息中途时收到停止信号
                                        if conn.client_voice_stop and len(audio_data) > 0:
                                            logger.bind(tag=TAG).debug("消息中途收到停止信号，触发处理")
                                            await self.handle_voice_stop(conn, audio_data)
                                        break
                                    else:
                                        # 自动模式下直接覆盖
                                        self.text = current_text
                                        if len(audio_data) > 15:  # 确保有足够音频数据
                                            await self.handle_voice_stop(
                                                conn, audio_data
                                            )
                                    break
                        elif "error" in payload:
                            error_msg = payload.get("error", "未知错误")
                            logger.bind(tag=TAG).error(f"ASR服务返回错误: {error_msg}")
                            break

                except websockets.ConnectionClosed:
                    logger.bind(tag=TAG).info("ASR服务连接已关闭")
                    self.is_processing = False
                    break
                except Exception as e:
                    logger.bind(tag=TAG).error(f"处理ASR结果时发生错误: {str(e)}")
                    if hasattr(e, "__cause__") and e.__cause__:
                        logger.bind(tag=TAG).error(f"错误原因: {str(e.__cause__)}")
                    self.is_processing = False
                    break

        except Exception as e:
            logger.bind(tag=TAG).error(f"ASR结果转发任务发生错误: {str(e)}")
            if hasattr(e, "__cause__") and e.__cause__:
                logger.bind(tag=TAG).error(f"错误原因: {str(e.__cause__)}")
        finally:
            if self.asr_ws:
                await self.asr_ws.close()
                self.asr_ws = None
            self.is_processing = False
            self._is_stopping = False
            # 重置所有音频相关状态
            conn.reset_audio_states()

    def stop_ws_connection(self):
        if self.asr_ws:
            asyncio.create_task(self.asr_ws.close())
            self.asr_ws = None
        self.is_processing = False
        self._is_stopping = False

    async def _send_stop_request(self):
        """发送最后一个音频帧以通知服务器结束"""
        self._is_stopping = True  # 先标记为停止状态，阻止后续音频发送
        if self.asr_ws:
            try:
                # 发送结束标记的音频帧（gzip压缩的空数据）
                empty_payload = gzip.compress(b"")
                last_audio_request = bytearray(
                    self.generate_last_audio_default_header()
                )
                last_audio_request.extend(len(empty_payload).to_bytes(4, "big"))
                last_audio_request.extend(empty_payload)
                await self.asr_ws.send(last_audio_request)
                logger.bind(tag=TAG).debug("已发送结束音频帧")
            except Exception as e:
                logger.bind(tag=TAG).debug(f"发送结束音频帧时出错: {e}")

    def construct_request(self, reqid):
        if self.api_key:
            audio = {"format": "pcm", "codec": "raw", "rate": 16000, "bits": 16, "channel": 1}
            if self.enable_multilingual and self.language:
                audio["language"] = self.language
            request = {"model_name": "bigmodel", "show_utterances": True,
                       "enable_punc": True, "enable_itn": True, "end_window_size": self.end_window_size}
            if self.verified_turn_cloud:
                request["result_type"] = "full"
            corpus = {name: value for name, value in (("boosting_table_name", self.boosting_table_name),
                       ("correct_table_name", self.correct_table_name)) if value}
            if corpus:
                request["corpus"] = corpus
            return {"user": {"uid": self.uid}, "audio": audio, "request": request}
        req = {
            "app": {
                "appid": self.appid,
                "token": self.access_token,
            },
            "user": {"uid": self.uid},
            "request": {
                "reqid": reqid,
                "workflow": self.workflow,
                "show_utterances": True,
                "result_type": self.result_type,
                "sequence": 1,
                "end_window_size": self.end_window_size,
                "corpus": {
                    "boosting_table_name": self.boosting_table_name,
                    "correct_table_name": self.correct_table_name,
                }
            },
            "audio": {
                "format": self.format,
                "codec": self.codec,
                "rate": self.rate,
                "bits": self.bits,
                "channel": self.channel,
                "sample_rate": self.rate,
            },
        }

        # language参数仅在多语种模式下添加
        if self.enable_multilingual and self.language:
            req["audio"]["language"] = self.language

        return req

    def token_auth(self):
        if self.api_key:
            return {"X-Api-Key": self.api_key, "X-Api-Resource-Id": self.resource_id,
                    "X-Api-Request-Id": str(uuid.uuid4())}
        return {
            "X-Api-App-Key": self.appid,
            "X-Api-Access-Key": self.access_token,
            "X-Api-Resource-Id": self.resource_id,
            "X-Api-Connect-Id": str(uuid.uuid4()),
        }

    def generate_header(
        self,
        version=0x01,
        message_type=0x01,
        message_type_specific_flags=0x00,
        serial_method=0x01,
        compression_type=0x01,
        reserved_data=0x00,
        extension_header: bytes = b"",
    ):
        header = bytearray()
        header_size = int(len(extension_header) / 4) + 1
        header.append((version << 4) | header_size)
        header.append((message_type << 4) | message_type_specific_flags)
        header.append((serial_method << 4) | compression_type)
        header.append(reserved_data)
        header.extend(extension_header)
        return header

    def generate_audio_default_header(self):
        return self.generate_header(
            version=0x01,
            message_type=0x02,
            message_type_specific_flags=0x00,
            serial_method=0x01,
            compression_type=0x01,
        )

    def generate_last_audio_default_header(self):
        return self.generate_header(
            version=0x01,
            message_type=0x02,
            message_type_specific_flags=0x02,
            serial_method=0x01,
            compression_type=0x01,
        )

    def parse_response(self, res: bytes) -> dict:
        if not isinstance(res, bytes) or len(res) < 8:
            raise ValueError("Invalid Doubao ASR response")
        kind, flags = res[1] >> 4, res[1] & 15
        offset = (res[0] & 15) * 4
        if kind == 15:
            return {"code": int.from_bytes(res[offset:offset+4], "big"), "payload_msg": {}}
        if kind != 9 or offset < 4:
            raise ValueError("Unexpected Doubao ASR frame")
        if flags & 1:
            offset += 4
        length = int.from_bytes(res[offset:offset+4], "big")
        data = res[offset+4:]
        if len(data) != length:
            raise ValueError("Truncated Doubao ASR response")
        if res[2] & 15 == 1:
            data = gzip.decompress(data)
        return {"payload_msg": json.loads(data), "final": bool(flags & 2)}

    def _client(self):
        if self._transport is None or self._transport.closed:
            self._transport = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
        return self._transport

    def prepare_wake_input(self, conn, *, speaking=False):
        from core.utils.s31_owner_turn import applies, window_open
        if self.verified_turn_cloud and applies(conn) and window_open(conn):
            from core.utils.s31_owner_voiceprint import prepare_owner_reply
            prepare_owner_reply(conn)
        if self._wake_stream is not None and self._wake_stream.closed:
            self._expire_wake_stream()
        if (not self.verified_turn_cloud or self._wake_stream is not None
                or getattr(conn, "need_bind", False) or conn.stop_event.is_set()
                or (self._warm is not None and not self._warm.done())):
            return
        started = time.monotonic()
        if not speaking and started - self._warmed_at < 12:
            return
        self._warmed_at = started

        async def prepare():
            # Only initialize the transport. PCM still belongs to the verified turn.
            try:
                stream = await asyncio.wait_for(self._open_verified_stream(), 2)
            except (asyncio.TimeoutError, aiohttp.ClientError, OSError, ValueError, TypeError, RuntimeError):
                return
            if conn.stop_event.is_set():
                self._retire_verified_stream(stream)
                return
            self._wake_stream = stream
            self._wake_stream_timer = asyncio.get_running_loop().call_later(6, self._expire_wake_stream)
        self._warm = asyncio.create_task(prepare())

    def advance_verified_capture(self, conn, pcm, voiced, board_interruption):
        if not self.verified_turn_cloud or self.enable_multilingual:
            return
        from core.providers.asr.doubao_live import LiveCapture
        from core.utils.asr_timing import sample_end
        from core.utils.audio_input import dialogue_input_current
        from core.utils.fast_stop import capture_epoch
        from core.utils.incremental_asr import complete_question, ordinary_capture
        from core.utils.owner_interruption import (capturing, fixed_prompt_playing, greeting_question,
                                                   remote_question, wake_followup)
        from core.utils.s31_owner_turn import applies, window_open
        from core.utils.s31_owner_voiceprint import owner_sample_start

        live = self._live_capture
        end = sample_end(conn)
        position = getattr(conn, 'asr_vad_position', None)
        epoch = capture_epoch(conn)
        owner = getattr(conn, 's31_owner_voiceprint', None)
        playback = getattr(conn, 'asr_playback_snapshot', None)
        pause = capturing(conn)
        overlap = pause if remote_question(conn, pause) or greeting_question(conn, pause) else None
        prompt_active = fixed_prompt_playing(conn)
        ordinary = (getattr(conn, 'owner_interruption', None) is None
                     and not prompt_active and ordinary_capture(conn, playback))
        if (end is None or position is None or position[0] != epoch or type(position[1]) is not int
                or board_interruption or not (ordinary or overlap is not None)
                or (live is not None and live.interruption is not overlap)):
            if voiced and prompt_active:
                self._live_skip = (epoch, 'GREETING_PLAYING')
            self.cancel_verified_capture()
            return
        quiet = (end - position[1]) & 0xffffffff
        if live is not None:
            live.feed(pcm, quiet, end_sample=end, last_voice=position[1])
            return
        prompt_end = (getattr(conn, 's31_owner_prompt_end', None)
                      if overlap is None and wake_followup(conn) else None)
        indexed_greeting = (type(prompt_end) is int
                            and prompt_end == getattr(conn, 's31_owner_prompt_end_exact', None))
        # A quiet frame can arrive immediately after the board proves the end
        # of its greeting. Use that turn's buffered speech without waiting for
        # another voiced frame to open the stream.
        if (not (voiced or (indexed_greeting or overlap is not None) and conn.client_have_voice)
                or owner is None or not applies(conn) or not window_open(conn)
                or getattr(conn, 'need_bind', True)):
            return
        first_voice = getattr(conn, 'asr_first_vad_window', None)
        if type(first_voice) is not int:
            return
        audio = b''.join(conn.asr_audio)
        first = owner_sample_start(len(audio)//2, end, first_voice, prompt_end)
        if first is None or (type(prompt_end) is int and not 512 <= (first_voice - prompt_end) & 0xffffffff < 0x80000000):
            self._live_skip = (epoch, 'GREETING_ONSET' if first is not None else 'CAPTURE_BOUNDARY')
            return
        identity, revision = conn.session_id, owner.revision

        def current():
            return (dialogue_input_current(conn, epoch[0]) and conn.session_id == identity
                    and conn.asr is self and owner is getattr(conn, 's31_owner_voiceprint', None)
                    and revision == getattr(conn, 'device_credential_revision', None)
                    and not getattr(conn, 'need_bind', True)
                    and ((remote_question(conn, overlap) or greeting_question(conn, overlap))
                         if overlap is not None
                         else not getattr(conn, 'client_is_speaking', False))
                    and not getattr(conn, 's31_question_challenge', None)
                    and (live.detached or capture_epoch(conn) == epoch))

        def review_candidate(words):
            from core.utils.early_input_review import owner_question, start
            from core.utils.speech_intents import complete_arithmetic
            arithmetic = complete_arithmetic(words)
            if not arithmetic and not owner_question(words, playback, self.language):
                return None, 'QUESTION_RULE'
            ticket = start(conn, words, allow_arithmetic=arithmetic)
            if ticket is not None:
                logger.bind(tag=TAG).info('S31_STREAM_INPUT_REVIEW_STARTED epoch={}', epoch)
                return ticket, 'STARTED'
            return None, 'SCOPE_PENDING'

        boundary = (end - (len(audio)//2 - first)) & 0xffffffff
        self._live_skip = None
        live = self._live_capture = LiveCapture(self, owner, epoch, current,
                                                first_sample=boundary, interruption=overlap,
                                                review_candidate=review_candidate if ordinary else None,
                                                complete_question=(
                                                    lambda words: complete_question(
                                                        words, playback, self.language, review_quantity=True)
                                                ) if ordinary else None)
        live.feed(audio[first * 2:], quiet, end_sample=end, last_voice=position[1])

    @staticmethod
    def log_overlap_upload(interruption, epoch, first_sample, duration_ms):
        logger.bind(tag=TAG).info('S31_DUPLEX_ASR_AUDIO ticket={} prior={} epoch={} firstSample={} uploadedMs={}',
                                  interruption.ticket, interruption.sentence, epoch, first_sample, duration_ms)

    def stable_live_ending(self, epoch, last, *, acoustic_end=None):
        live = self._live_capture
        return (live is not None and live.origin == epoch and live.current()
                and live.stable_at(last, acoustic_end=acoustic_end))

    def detach_verified_capture(self, utterance):
        live, self._live_capture = self._live_capture, None
        skip, self._live_skip = self._live_skip, None
        timing = utterance.timing or {}
        if live is None:
            if skip is not None and skip[0] == timing.get('capture_epoch'):
                logger.bind(tag=TAG).info('S31_ASR_STREAM_SKIP reason={} epoch={}', skip[1], skip[0])
            return
        if live.interruption is None:
            permitted = timing.get('capture_without_playback')
        else:
            permitted = (timing.get('capture_during_owner_pause')
                         and getattr(utterance, 'owner_pause', None) is live.interruption)
        if (timing.get('capture_epoch') != live.origin or not permitted
                or not getattr(utterance, 'owner_window_open', False)):
            live.cancel()
            return
        live.seal(utterance)
        if live.review_candidate is not None:
            logger.bind(tag=TAG).info(
                'S31_STREAM_INPUT_REVIEW_WINDOW epoch={} result={} uploadedMs={} '
                'boundaryDeltaMs={} quietAligned={} captureContiguous={}',
                live.origin, live.review_reason, live.uploaded // 32, live.boundary_delta_ms,
                live.boundary_aligned_to_quiet, live.capture_contiguous)
        utterance.verified_live_capture = live

    def cancel_verified_capture(self):
        live, self._live_capture = self._live_capture, None
        if live is not None:
            live.cancel()

    def _take_wake_stream(self):
        if self._wake_stream_timer is not None:
            self._wake_stream_timer.cancel()
            self._wake_stream_timer = None
        stream, self._wake_stream = self._wake_stream, None
        return stream if stream is not None and not stream.closed else None

    def _expire_wake_stream(self):
        stream = self._take_wake_stream()
        if stream is not None:
            self._retire_verified_stream(stream)

    def _retire_verified_stream(self, stream):
        async def close_stream():
            try:
                await stream.close()
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError):
                pass
        task = asyncio.create_task(close_stream())
        self._closing_streams.add(task)
        task.add_done_callback(self._closing_streams.discard)

    @staticmethod
    def _frame(header, body):
        compressed = gzip.compress(body, compresslevel=1)
        return bytes(header) + len(compressed).to_bytes(4, "big") + compressed

    async def _open_verified_stream(self):
        timeout = aiohttp.ClientWSTimeout(ws_close=0.25)
        stream = await self._client().ws_connect(self.ws_url, headers=self.token_auth(),
                                                 max_msg_size=2**20, timeout=timeout)
        try:
            request = json.dumps(self.construct_request(str(uuid.uuid4()))).encode()
            await stream.send_bytes(self._frame(self.generate_header(), request))
            ack = self.parse_response(await stream.receive_bytes())
            if "code" in ack:
                raise ValueError(f"Doubao ASR initialization code {ack['code']}")
            return stream
        except BaseException:
            self._retire_verified_stream(stream)
            raise

    async def _ready_verified_stream(self, current):
        if self._warm is not None and not self._warm.done():
            await asyncio.shield(self._warm)
        if not current():
            return None, False
        stream = self._take_wake_stream()
        reused = stream is not None
        if stream is None:
            stream = await self._open_verified_stream()
        return stream, reused

    async def _read_verified_final(self, stream, current, on_partial=None):
        while current():
            result = self.parse_response(await stream.receive_bytes())
            if "code" in result:
                raise ValueError(f"Doubao ASR response code {result['code']}")
            if result["final"]:
                final = result["payload_msg"].get("result", {}).get("text", "")
                if not isinstance(final, str):
                    raise ValueError("Invalid Doubao final transcript")
                return final
            if on_partial is not None:
                on_partial(result.get('payload_msg'))
        return ""

    async def _verified_text(self, pcm, current):
        started = time.monotonic()
        stream, reused = await self._ready_verified_stream(current)
        if stream is None:
            return ""
        ready = time.monotonic()
        try:
            block_size = 6400  # 200 ms at 16 kHz, 16-bit mono.
            for offset in range(0, len(pcm), block_size):
                if not current():
                    return ""
                end = min(offset + block_size, len(pcm))
                header = (self.generate_last_audio_default_header() if end == len(pcm)
                          else self.generate_audio_default_header())
                await stream.send_bytes(self._frame(header, pcm[offset:end]))
            sent = time.monotonic()
            words = await self._read_verified_final(stream, current)
            logger.bind(tag=TAG).info(
                "Doubao ASR transport reused={} readyMs={} uploadMs={} finalMs={}",
                reused, round((ready - started) * 1000),
                round((sent - ready) * 1000), round((time.monotonic() - sent) * 1000))
            return words
        finally:
            self._retire_verified_stream(stream)

    async def _verified_result(self, pcm, current, metrics):
        capture = verified_cloud_capture.get()
        if capture is not None:
            live, version = capture
            try:
                result = await asyncio.wait_for(live.finish(pcm, version, current), .8)
            except asyncio.TimeoutError:
                live.cancel()
                result = None
                logger.bind(tag=TAG).info('S31_ASR_FINAL_RETRY reason=STREAM_FINAL_TIMEOUT')
            if result is not None:
                words, uploaded, final_wait = result
                end_sample = (live.first_sample + live.uploaded // 2) & 0xffffffff
                metrics.update(streamAudioMs=uploaded, streamFinalMs=final_wait, streamEndSample=end_sample)
                logger.bind(tag=TAG).info('S31 Doubao ASR streamed preEndpointMs={} finalMs={}', uploaded, final_wait)
                return words
        return await self._verified_text(pcm, current)

    async def speech_to_text(self, opus_data, session_id, artifacts=None):
        if self.verified_turn_cloud:
            scope = verified_cloud_request.get()
            if not scope or not scope[1]():
                return {"_asrStatus": "SUPERSEDED"}, None
            _, current, report, deadline = scope
            pcm = getattr(artifacts, "pcm_bytes", None)
            if not pcm:
                return "", None
            start = time.monotonic()
            remaining = deadline - start
            attempted = remaining > 0
            status, words = "CLOUD_TIMEOUT", ""
            metrics = {}
            if attempted:
                try:
                    words = await asyncio.wait_for(self._verified_result(pcm, current, metrics), remaining)
                    status = "OK" if current() else "SUPERSEDED"
                except asyncio.TimeoutError:
                    pass
                except (aiohttp.ClientError, OSError, ValueError, TypeError, RuntimeError) as error:
                    logger.bind(tag=TAG).warning("Doubao ASR failed: {}", type(error).__name__)
                    status = "CLOUD_UNAVAILABLE"
            elapsed = round((time.monotonic() - start) * 1000)
            report(status, {**metrics, "cloudMs": elapsed, "attempts": int(attempted), "firstAttemptMs": elapsed})
            return (words if status == "OK" else {"_asrStatus": status}), None
        result = self.text
        self.text = ""  # 清空text
        return result, None

    async def close(self):
        """资源清理方法"""
        live = self._live_capture
        self.cancel_verified_capture()
        if live is not None:
            await asyncio.gather(live.task, return_exceptions=True)
        if self._warm is not None:
            self._warm.cancel()
            await asyncio.gather(self._warm, return_exceptions=True)
        self._expire_wake_stream()
        if self._closing_streams:
            await asyncio.gather(*self._closing_streams)
        if self._transport is not None:
            await self._transport.close()
        if self.asr_ws:
            await self.asr_ws.close()
            self.asr_ws = None
        if self.forward_task:
            self.forward_task.cancel()
            try:
                await self.forward_task
            except asyncio.CancelledError:
                pass
            self.forward_task = None
        self.is_processing = False
