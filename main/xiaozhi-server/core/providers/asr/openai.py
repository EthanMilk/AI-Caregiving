import asyncio
import os
import time
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

import aiohttp

from config.logger import setup_logging
from core.providers.asr.base import ASRProviderBase, verified_cloud_request
from core.providers.asr.dto.dto import InterfaceType

TAG = __name__
logger = setup_logging()


class ASRProvider(ASRProviderBase):
    local_review_on_cloud = True

    def __init__(self, config: dict, delete_audio_file: bool):
        self.interface_type = InterfaceType.NON_STREAM
        self.api_key = config.get("api_key")
        self.api_url = config.get("base_url")
        parsed = urlsplit(self.api_url or "")
        self.siliconflow = parsed.scheme == "https" and parsed.hostname == "api.siliconflow.cn"
        self.model = config.get("model_name")
        self.output_dir = config.get("output_dir")
        self.delete_audio_file = delete_audio_file
        connect_timeout = float(config.get("connect_timeout") or 5)
        read_timeout = float(config.get("read_timeout") or 30)
        self.timeout = aiohttp.ClientTimeout(
            total=connect_timeout + read_timeout,
            connect=connect_timeout,
            sock_read=read_timeout,
        )
        os.makedirs(self.output_dir, exist_ok=True)
        self._client = self._warm = None
        self._warm_at = float("-inf")

    def _transport(self):
        if self._client is None or self._client.closed:
            self._client = aiohttp.ClientSession(timeout=self.timeout,trust_env=True)
        return self._client

    def prepare_wake_input(self, conn):
        now=time.monotonic()
        if self._warm and not self._warm.done() or now-self._warm_at<20:
            return
        self._warm_at=now
        async def connect():
            try:
                async with self._transport().head(self.api_url,allow_redirects=False,
                        timeout=aiohttp.ClientTimeout(total=2.5)) as response:
                    await response.read()
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                pass
        self._warm=asyncio.create_task(connect())

    async def close(self):
        if self._warm and not self._warm.done():
            self._warm.cancel()
            await asyncio.gather(self._warm,return_exceptions=True)
        if self._client:
            await self._client.close()

    async def _transcribe(self, client, wav, timeout):
        # Multipart payloads are consumed by aiohttp. A retry needs a new form.
        form = aiohttp.FormData()
        form.add_field("model", self.model)
        form.add_field("file", wav, filename="speech.wav", content_type="audio/wav")
        async with client.post(self.api_url, data=form, allow_redirects=False, timeout=timeout,
                               headers={"Authorization": f"Bearer {self.api_key}"}) as response:
            if response.status != 200:
                return response.status, "", response.headers.get("Retry-After")
            result = await response.json(content_type=None)
            text = result.get("text") if isinstance(result,dict) else None
            if not isinstance(text,str):
                raise ValueError("Invalid transcription response")
            return 200, text, None

    async def speech_to_text(self, opus_data: List[bytes], session_id: str, artifacts=None):
        pcm = getattr(artifacts, "pcm_bytes", None)
        file_path = getattr(artifacts, "file_path", None)
        scope = verified_cloud_request.get() if self.siliconflow else None
        started = time.monotonic()
        try:
            if pcm:
                wav = self._pcm_to_wav(pcm)
            elif file_path:
                from pathlib import Path
                wav = await asyncio.to_thread(Path(file_path).read_bytes)
            else:
                return "", None
        except (OSError,ValueError,TypeError):
            return ({"_asrStatus":"CLOUD_UNAVAILABLE"} if scope else ""), None

        attempts = 2 if scope else 1
        # Both attempts draw from the same monotonic budget. A Retry-After also spends it.
        deadline = (min(started + self.timeout.total, scope[3] if len(scope)>3 else started+2.0)
                    if scope else None)
        attempt_times = []
        def finish(outcome, text=None):
            if scope:
                metrics = {'cloudMs': round((time.monotonic() - started) * 1000), 'attempts': len(attempt_times)}
                metrics.update(zip(('firstAttemptMs','secondAttemptMs'), attempt_times))
                scope[2](outcome, metrics)
                logger.bind(tag=TAG).info('S31_CLOUD_ASR segment={} attempts={} elapsedMs={} status={}',
                                          scope[0], len(attempt_times), metrics['cloudMs'], outcome)
            if outcome == 'OK':
                return text, file_path
            return ({'_asrStatus':outcome} if scope else ''), None

        failure = 'CLOUD_UNAVAILABLE'
        for attempt in range(attempts):
            if scope and not scope[1]():
                return finish('SUPERSEDED')
            timeout = self.timeout
            if scope:
                remaining = deadline - time.monotonic()
                if remaining < .12:
                    return finish('CLOUD_TIMEOUT')
                # Leave one short recovery opportunity for a stale pooled connection.
                allowance = remaining if attempt else max(.12, remaining - min(.45, remaining * .25))
                timeout = aiohttp.ClientTimeout(total=allowance, connect=min(allowance, self.timeout.connect),
                                                sock_read=min(allowance, self.timeout.sock_read), ceil_threshold=30)
            delay = 0.
            attempt_started = time.monotonic()
            try:
                if attempt == 0:
                    status, text, after = await self._transcribe(self._transport(), wav, timeout)
                else:
                    async with aiohttp.ClientSession(timeout=timeout,trust_env=True) as client:
                        status, text, after = await self._transcribe(client, wav, timeout)
                if status == 200:
                    attempt_times.append(round((time.monotonic()-attempt_started)*1000))
                    if scope and not scope[1]():
                        return finish('SUPERSEDED')
                    return finish('OK', text)
                failure = 'CLOUD_TIMEOUT' if status in (408,504) else 'CLOUD_UNAVAILABLE'
                retry = status in (408,429,500,502,503,504)
                if after is not None:
                    delay = float(after) if after.isdecimal() and len(after)<6 else float('inf')
                    retry = retry and delay <= 1.
                elif status == 429:
                    retry = False
                cause = 'HTTP_' + str(status)
            except (asyncio.TimeoutError,aiohttp.ServerTimeoutError) as error:
                failure, retry, cause = 'CLOUD_TIMEOUT', True, type(error).__name__
            except (aiohttp.ClientSSLError,aiohttp.ServerFingerprintMismatch,ValueError,TypeError) as error:
                failure, retry, cause = 'CLOUD_UNAVAILABLE', False, type(error).__name__
            except (aiohttp.ClientError,OSError) as error:
                failure, retry, cause = 'CLOUD_UNAVAILABLE', True, type(error).__name__
            attempt_times.append(round((time.monotonic()-attempt_started)*1000))
            logger.bind(tag=TAG).warning('云端语音识别失败: {} attempt={} segment={}',
                                        cause,attempt+1,scope[0] if scope else '-')
            if not retry or attempt+1 >= attempts or scope and time.monotonic()+delay+.12 >= deadline:
                break
            if delay:
                await asyncio.sleep(delay)
        return finish(failure)

