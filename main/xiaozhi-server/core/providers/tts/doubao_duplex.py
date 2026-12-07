"""Vivi's bidirectional TTS transport for already-approved speech units."""
import asyncio
import logging
import json
import struct
import time
from uuid import uuid4

import aiohttp

from core.providers.tts.reviewed_pcm import TemporarySpeechError


URL = 'wss://openspeech.bytedance.com/api/v3/tts/bidirection'
START_CONNECTION, CONNECTION_STARTED, CONNECTION_FAILED, CONNECTION_FINISHED = 1, 50, 51, 52
START_SESSION, CANCEL_SESSION, FINISH_SESSION = 100, 101, 102
SESSION_STARTED, SESSION_CANCELED, SESSION_FINISHED, SESSION_FAILED = 150, 151, 152, 153
TASK_REQUEST, AUDIO_RESPONSE = 200, 352
TEMPORARY_STATUS = {408, 502, 503, 504, 55000000}


def _sized(value):
    return struct.pack('!I', len(value)) + value


def request(event, data, session=None):
    body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    frame = b'\x11\x14\x10\x00' + struct.pack('!I', event)
    if session is not None:
        frame += _sized(session)
    return frame + _sized(body)


def _read_value(frame, offset):
    if offset + 4 > len(frame):
        raise ValueError('Missing Doubao TTS frame length')
    length, = struct.unpack_from('!I', frame, offset)
    end = offset + 4 + length
    if end > len(frame):
        raise ValueError('Truncated Doubao TTS frame')
    return frame[offset + 4:end], end


def _failed(code, event=None):
    error = TemporarySpeechError if code in TEMPORARY_STATUS else RuntimeError
    raise error(f'Doubao TTS status={code} event={event}')


def response(frame):
    if not isinstance(frame, bytes) or len(frame) < 8 or frame[0] >> 4 != 1:
        raise ValueError('Invalid Doubao TTS frame')
    offset = (frame[0] & 15) * 4
    if offset < 4 or offset + 4 > len(frame) or frame[2] & 15:
        raise ValueError('Invalid Doubao TTS header')
    kind, flags = frame[1] >> 4, frame[1] & 15
    event, = struct.unpack_from('!I', frame, offset)
    if kind == 15:
        _failed(event)
    if kind not in (9, 11) or flags != 4:
        raise ValueError('Unexpected Doubao TTS response type')
    offset += 4
    # ConnectionFailed has no ID in some API responses. Only its status is needed.
    if event == CONNECTION_FAILED:
        data, end = _read_value(frame, offset)
        if end != len(frame):
            data, _ = _read_value(frame, end)
        _failed(_status(data), event)
    identity, offset = _read_value(frame, offset)
    data, end = _read_value(frame, offset)
    if end != len(frame):
        raise ValueError('Unexpected trailing data in Doubao TTS frame')
    if event == SESSION_FAILED:
        _failed(_status(data), event)
    return event, identity, data


def _status(data):
    try:
        body = json.loads(data)
        code = body.get('status_code', body.get('code'))
        return code if isinstance(code, int) else None
    except (ValueError, AttributeError):
        return None


log = logging.getLogger(__name__)
PREPARED_SESSION_SECONDS = 4.0
MAX_PREPARED_SESSION_SECONDS = 8.0
FIRST_OUTPUT_REVIEW_RESERVE_SECONDS = 2.4


class DoubaoDuplex:
    def __init__(self, client, key, resource, read_timeout, warm_state=None):
        self.client = client
        self.key = key
        self.resource = resource
        self.read_timeout = read_timeout
        self._lock = asyncio.Lock()
        self._idle = None
        self._prepared = None
        self._prepared_at = None
        self._expires = None
        self._closing = set()
        self._warm_state = warm_state

    @property
    def idle_ready(self):
        return self._idle is not None and not self._idle.closed

    async def _open(self):
        headers = {'X-Api-Key': self.key, 'X-Api-Resource-Id': self.resource,
                   'X-Api-Connect-Id': str(uuid4())}
        ws = await self.client.ws_connect(URL, headers=headers, max_msg_size=2**20,
            timeout=aiohttp.ClientWSTimeout(ws_close=0.25, ws_receive=self.read_timeout))
        try:
            await ws.send_bytes(request(START_CONNECTION, {}))
            event, _, _ = response(await ws.receive_bytes())
            if event != CONNECTION_STARTED:
                raise ValueError('The Doubao TTS connection did not start')
            return ws
        except BaseException:
            self._retire(ws)
            raise

    def _retire(self, ws):
        closing = asyncio.create_task(ws.close())
        self._closing.add(closing)

        def finished(task):
            self._closing.discard(task)
            if not task.cancelled():
                task.exception()

        closing.add_done_callback(finished)

    def _save(self, ws, prepared=None):
        self._idle = ws
        self._prepared = prepared
        self._prepared_at = time.monotonic() if prepared else None
        self._schedule_expiry(PREPARED_SESSION_SECONDS if prepared else 10.)

    def _schedule_expiry(self, seconds):
        if self._expires is not None:
            self._expires.cancel()
        self._expires = asyncio.get_running_loop().call_later(seconds, self._expire)

    def _take(self):
        if self._expires is not None:
            self._expires.cancel()
            self._expires = None
        ws, self._idle = self._idle, None
        prepared, self._prepared = self._prepared, None
        self._prepared_at = None
        return (ws, prepared) if ws is not None and not ws.closed else (None, None)

    def _expire(self, reason='EXPIRED'):
        ws, prepared = self._take()
        if prepared is not None:
            log.info("S31_TTS_WARM result=%s", reason)
            if self._warm_state:
                self._warm_state('EXPIRED')
        if ws is not None:
            self._retire(ws)

    async def prepare(self):
        if self._lock.locked() or self.idle_ready:
            return
        async with self._lock:
            try:
                self._take()
                self._save(await asyncio.wait_for(self._open(), 2.0))
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, RuntimeError):
                return

    async def _begin(self, ws, context, params, session):
        await ws.send_bytes(request(START_SESSION, {**context, 'event': START_SESSION,
                                                     'req_params': params}, session))
        event, identity, _ = response(await ws.receive_bytes())
        if event != SESSION_STARTED or identity != session:
            raise ValueError('The Doubao TTS session did not start')

    async def prepare_session(self, settings, *, reserve_for_review=False):
        """Prepare the voice only. No text reaches synthesis until approval."""
        if self._lock.locked():
            return
        params = dict(settings['req_params'])
        params.pop('text', None)
        user = settings['user']
        async with self._lock:
            if self.idle_ready and self._prepared is not None and self._prepared[1:] == (user, params):
                if not reserve_for_review:
                    return
                if self.retain_prepared(settings):
                    return
            if self._warm_state:
                self._warm_state('PENDING')
            ws, previous = self._take()
            if previous is not None:
                self._retire(ws)
                ws = None
            try:
                if ws is None:
                    ws = await asyncio.wait_for(self._open(), .75)
                session = uuid4().hex.encode('ascii')
                await asyncio.wait_for(self._begin(ws, {'user': user, 'namespace': 'BidirectionalTTS'},
                                                   params, session), .55)
                self._save(ws, (session, user, params))
                ws = None
                log.info("S31_TTS_WARM result=READY forReview=%s", reserve_for_review)
                if self._warm_state:
                    self._warm_state('READY')
            except (aiohttp.ClientError, asyncio.TimeoutError, OSError, ValueError, RuntimeError) as error:
                log.info("S31_TTS_WARM result=FAILED reason=%s forReview=%s",
                         type(error).__name__, reserve_for_review)
                if self._warm_state:
                    self._warm_state('FAILED')
            finally:
                if ws is not None:
                    self._retire(ws)

    def retain_prepared(self, settings):
        if not self.prepared_for(settings):
            return False
        age = time.monotonic() - self._prepared_at
        remaining = MAX_PREPARED_SESSION_SECONDS - age
        if remaining <= 0:
            return False
        keep = max(PREPARED_SESSION_SECONDS - age, FIRST_OUTPUT_REVIEW_RESERVE_SECONDS)
        self._schedule_expiry(min(remaining, keep))
        log.info("S31_TTS_WARM result=RESERVED ageMs=%d", round(age * 1000))
        if self._warm_state:
            self._warm_state('READY')
        return True

    def prepared_for(self, settings):
        params = dict(settings['req_params'])
        params.pop('text', None)
        return (self.idle_ready and self._prepared is not None
                and self._prepared[1:] == (settings['user'], params)
                and time.monotonic() - self._prepared_at <= MAX_PREPARED_SESSION_SECONDS)

    async def audio(self, approved, on_pcm, on_submit=None):
        # Reuse one transport. Each approved unit is flushed independently so
        # its PCM can play while the model and auditor prepare later sentences.
        async with self._lock:
            started = time.monotonic()
            ws, prepared = self._take()
            session = uuid4().hex.encode('ascii')
            session_started = received = completed = False
            try:
                params = dict(approved['req_params'])
                text = params.pop('text')
                context = {'user': approved['user'], 'namespace': 'BidirectionalTTS'}
                if prepared is not None and prepared[1:] != (approved['user'], params):
                    log.info("S31_TTS_WARM result=SETTINGS_CHANGED")
                    self._retire(ws)
                    ws = prepared = None
                reused = ws is not None
                log.info("S31_TTS_DELIVERY connectionReused=%s preparedSessionReused=%s",
                         reused, prepared is not None)
                if ws is None:
                    ws = await asyncio.wait_for(self._open(), min(5, self.read_timeout))
                session_started = True
                if prepared is None:
                    await self._begin(ws, context, params, session)
                else:
                    session = prepared[0]
                await ws.send_bytes(request(TASK_REQUEST, {**context, 'event': TASK_REQUEST,
                                                           'req_params': {'text': text}}, session))
                if on_submit is not None:
                    on_submit()
                await ws.send_bytes(request(FINISH_SESSION, {}, session))
                while True:
                    event, identity, data = response(await ws.receive_bytes())
                    if identity != session:
                        raise ValueError('Received audio for another Doubao TTS session')
                    if event == AUDIO_RESPONSE and data:
                        if not received:
                            received = True
                            on_pcm(reused, round((time.monotonic() - started) * 1000))
                        yield data
                    elif event == SESSION_FINISHED:
                        code = _status(data)
                        if code not in (None, 0, 20000000):
                            _failed(code, event)
                        completed = True
                        break
                    elif event == SESSION_CANCELED:
                        raise ValueError('Doubao TTS canceled the session')
                if not received:
                    raise TemporarySpeechError('Doubao returned no PCM')
            except aiohttp.WSServerHandshakeError as error:
                _failed(error.status)
            except (aiohttp.ClientConnectionError, aiohttp.ClientPayloadError, asyncio.TimeoutError, OSError, TypeError) as error:
                raise TemporarySpeechError(f'Doubao duplex transport: {type(error).__name__}') from error
            finally:
                if ws is not None:
                    if completed and received and not ws.closed:
                        self._save(ws)
                    else:
                        try:
                            if session_started and not ws.closed:
                                await asyncio.wait_for(ws.send_bytes(request(CANCEL_SESSION, {}, session)), 0.15)
                        except (aiohttp.ClientError, asyncio.TimeoutError, OSError, RuntimeError):
                            pass
                        finally:
                            self._retire(ws)

    async def close(self):
        async with self._lock:
            self._expire('CLOSED')
        if self._closing:
            await asyncio.gather(*self._closing, return_exceptions=True)
