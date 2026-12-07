import uuid
import json
import base64
import asyncio
from pathlib import Path
import requests

from config.logger import setup_logging
from core.utils.util import check_model_key
from core.providers.tts.base import TTSProviderBase
from core.providers.tts.reviewed_pcm import ReviewedPcmProvider, TemporarySpeechError


TAG = __name__
logger = setup_logging()


class DoubaoKeyTTS(ReviewedPcmProvider):
    api_url = "https://openspeech.bytedance.com/api/v3/tts/unidirectional"
    retry_provider_error = True
    TTS_PARAM_CONFIG = [
        ("ttsVolume", "loudness", -50, 100, 0, int),
        ("ttsRate", "speed", -50, 100, 0, int),
        ("ttsPitch", "pitch", -12, 12, 0, int),
    ]

    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        self.api_key = config["api_key"].strip()
        self.resource = config.get("resource_id") or "seed-tts-2.0"
        self.voice = config.get("private_voice") or config.get("voice") or "zh_female_vv_uranus_bigtts"
        self.audio_file_type = config.get("format") or "mp3"
        self._duplex = None
        self.loudness = self.speed = self.pitch = 0
        self._apply_percentage_params(config)

    def _public_voice(self, voice):
        return voice if voice == "zh_female_vv_uranus_bigtts" else None

    def _duplex_transport(self):
        if (self._session is not None and self.resource == 'seed-tts-2.0'
                and getattr(self.conn, 's31_quality_session', False)):
            if self._duplex is None:
                from core.providers.tts.doubao_duplex import DoubaoDuplex
                self._duplex = DoubaoDuplex(self._session, self.api_key, self.resource, self.tts_timeout,
                                           self._notify_question_cue_transport)
            return self._duplex
        return None

    async def _warm_connection(self):
        duplex = self._duplex_transport()
        if duplex is not None:
            await duplex.prepare()
        else:
            await super()._warm_connection()

    def refresh_wake_preconnect(self):
        if self._duplex_transport() is not None:
            self.preconnect_on_wake()

    def prewarm_reviewed_reply(self, *, reserve_for_review=False):
        duplex = self._duplex_transport()
        if duplex is None:
            self.preconnect_on_wake()
            return
        # The final delivery still checks the Manager's current voice selection.
        # A change in voice or settings invalidates the prepared session.
        rate = getattr(self.conn, 'sample_rate', 24000)
        rate = rate if rate in (8000, 16000, 24000) else 24000
        asyncio.create_task(duplex.prepare_session(
            self._payload('', self.voice, 'pcm', stream=True, sample_rate=rate),
            reserve_for_review=reserve_for_review))

    def reserve_reviewed_reply(self):
        self.prewarm_reviewed_reply(reserve_for_review=True)

    def retain_prepared_reply(self):
        # Extend the prepared voice-only session without acquiring the async
        # transport lock or starting a new request on the answer path.
        duplex = self._duplex_transport()
        if duplex is not None:
            rate = self.conn.sample_rate
            rate = rate if rate in (8000, 16000, 24000) else 24000
            duplex.retain_prepared(self._payload('', self.voice, 'pcm', stream=True, sample_rate=rate))

    def _notify_question_cue_transport(self, state):
        if getattr(self.conn, 'tts', None) is self:
            from core.utils.s31_question_cue import transport_changed
            transport_changed(self.conn, state)

    def question_cue_transport_state(self):
        if self._duplex is None:
            return 'PENDING'
        rate = self.conn.sample_rate
        rate = rate if rate in (8000, 16000, 24000) else 24000
        settings = self._payload('', self.voice, 'pcm', stream=True, sample_rate=rate)
        return 'READY' if self._duplex.prepared_for(settings) else 'PENDING'

    def ready_for_reviewed_audio(self, sentence):
        duplex = self._duplex_transport()
        prepared = self._prepared_audio
        if (duplex is None or self._turn != sentence or not prepared or prepared[0][0] != sentence
                or self._failed_turn == sentence):
            return False
        rate = self.conn.sample_rate
        rate = rate if rate in (8000, 16000, 24000) else 24000
        return duplex.prepared_for(self._payload('', self.voice, 'pcm', stream=True, sample_rate=rate))

    def _payload(self, text, voice, audio_format, *, sample_rate=24000, stream=False):
        params = {"speaker": voice, "text": text, "audio_params": {
            "format": audio_format, "sample_rate": sample_rate, "speech_rate": self.speed,
            "loudness_rate": self.loudness}}
        if self.pitch:
            params["additions"] = json.dumps({"post_process": {"pitch": self.pitch}})
        return {"user": {"uid": "device-speech"}, "req_params": params}

    async def _audio(self, session, payload):
        headers = {"X-Api-Key": self.api_key, "X-Api-Resource-Id": self.resource,
                   "X-Api-Request-Id": str(uuid.uuid4())}
        received = False
        async with session.post(self.api_url, headers=headers, json=payload,
                                allow_redirects=False, auto_decompress=True, read_bufsize=512*1024) as response:
            if response.status in (408, 502, 503, 504):
                raise TemporarySpeechError(f"Doubao TTS HTTP {response.status}")
            if response.status != 200:
                raise RuntimeError(f"Doubao TTS HTTP {response.status}")
            async for line in response.content:
                if not line.strip():
                    continue
                event = json.loads(line)
                code = event.get("code")
                if code == 55000000:
                    raise TemporarySpeechError(f"Doubao TTS response code {code}")
                if code not in (0, 20000000):
                    raise ValueError(f"Doubao TTS response code {code}")
                if event.get("data"):
                    data = base64.b64decode(event["data"], validate=True)
                    if data:
                        received = True
                        yield data
                if code == 20000000:
                    break
        if not received:
            raise ValueError("Doubao TTS returned no audio")

    async def _pcm_chunks(self, payload):
        from contextlib import aclosing
        duplex = self._duplex_transport()
        if duplex is not None:
            from core.utils.device_diagnostics import diagnostic
            sentence = getattr(self, 'current_sentence_id', None) or self.conn.sentence_id

            def submitted():
                diagnostic(self.conn, 'mark', 'tts_task_sent', sentence)

            def first_pcm(reused, elapsed):
                logger.bind(tag=TAG).info('S31 Vivi duplex firstPcmMs={} reused={}', elapsed, reused)

            async with aclosing(duplex.audio(payload, first_pcm, submitted)) as chunks:
                async for chunk in chunks:
                    yield chunk, False
            return
        async with aclosing(self._audio(self._session, payload)) as chunks:
            async for chunk in chunks:
                yield chunk, False

    async def _close_transport(self):
        if self._duplex is not None:
            await self._duplex.close()

    async def text_to_speak(self, text, output_file):
        buffer = bytearray()
        async with self._client() as session:
            async for chunk in self._audio(session, self._payload(text, self.voice, self.audio_file_type)):
                buffer.extend(chunk)
        if output_file:
            await asyncio.to_thread(Path(output_file).write_bytes, buffer)
        else:
            return bytes(buffer)


class TTSProvider(TTSProviderBase):
    def __new__(cls, config, delete_audio_file):
        if (config.get("api_key") or "").strip():
            return DoubaoKeyTTS(config, delete_audio_file)
        return super().__new__(cls)

    TTS_PARAM_CONFIG = [
        ("ttsVolume", "volume_ratio", 0.1, 3, 1.0, lambda v: round(float(v), 1)),
        ("ttsRate", "speed_ratio", 0.2, 3, 1.0, lambda v: round(float(v), 1)),
        ("ttsPitch", "pitch_ratio", 0.1, 3, 1.0, lambda v: round(float(v), 1)),
    ]

    def __init__(self, config, delete_audio_file):
        super().__init__(config, delete_audio_file)
        if config.get("appid"):
            self.appid = int(config.get("appid"))
        else:
            self.appid = ""
        self.access_token = config.get("access_token")
        self.cluster = config.get("cluster")

        if config.get("private_voice"):
            self.voice = config.get("private_voice")
        else:
            self.voice = config.get("voice")

        # 处理空字符串的情况
        speed_ratio = config.get("speed_ratio", "1.0")
        volume_ratio = config.get("volume_ratio", "1.0")
        pitch_ratio = config.get("pitch_ratio", "1.0")
        self.audio_file_type = config.get("format", "wav")
        self.speed_ratio = float(speed_ratio) if speed_ratio else 1.0
        self.volume_ratio = float(volume_ratio) if volume_ratio else 1.0
        self.pitch_ratio = float(pitch_ratio) if pitch_ratio else 1.0

        # 应用百分比调整（如果存在），否则使用公有化配置
        self._apply_percentage_params(config)

        self.api_url = config.get("api_url")
        self.authorization = config.get("authorization")
        self.header = {"Authorization": f"{self.authorization}{self.access_token}"}
        model_key_msg = check_model_key("TTS", self.access_token)
        if model_key_msg:
            logger.bind(tag=TAG).error(model_key_msg)

    async def text_to_speak(self, text, output_file):
        request_json = {
            "app": {
                "appid": f"{self.appid}",
                "token": self.access_token,
                "cluster": self.cluster,
            },
            "user": {"uid": "1"},
            "audio": {
                "voice_type": self.voice,
                "encoding": self.audio_file_type,
                "speed_ratio": self.speed_ratio,
                "volume_ratio": self.volume_ratio,
                "pitch_ratio": self.pitch_ratio,
            },
            "request": {
                "reqid": str(uuid.uuid4()),
                "text": text,
                "text_type": "plain",
                "operation": "query",
                "with_frontend": 1,
                "frontend_type": "unitTson",
            },
        }

        try:
            resp = requests.post(
                self.api_url,
                json.dumps(request_json),
                headers=self.header,
                timeout=self.tts_timeout,
            )
            if "data" in resp.json():
                data = resp.json()["data"]
                audio_bytes = base64.b64decode(data)
                if output_file:
                    with open(output_file, "wb") as file_to_save:
                        file_to_save.write(audio_bytes)
                else:
                    return audio_bytes
            else:
                raise Exception(
                    f"{__name__} status_code: {resp.status_code} response: {resp.content}"
                )
        except Exception as e:
            raise Exception(f"{__name__} error: {e}")
