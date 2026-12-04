"""Prepare a single Edge transport without sending any synthesis text."""
import asyncio
from urllib.parse import urlsplit

import aiohttp
from edge_tts import communicate


class EdgeConnector(aiohttp.TCPConnector):
    def __init__(self):
        super().__init__(limit=1, keepalive_timeout=10)
        self.opens = 0
        self.reused_for_speech = None

    async def _create_connection(self, req, traces, timeout):
        self.opens += 1
        return await super()._create_connection(req, traces, timeout)

    async def connect(self, req, traces, timeout):
        before = self.opens
        connection = await super().connect(req, traces, timeout)
        if req.url.scheme == "wss":
            self.reused_for_speech = before == self.opens
        return connection


class EdgePreconnect:
    def __init__(self):
        self.connector = None
        self.claimed = False
        self.on_ready = None
        self.ready_event = asyncio.Event()

    async def prepare(self, hold_seconds=8):
        context = getattr(communicate, "_SSL_CTX", None)
        endpoint = urlsplit(getattr(communicate, "WSS_URL", ""))
        if context is None or endpoint.scheme != "wss" or not endpoint.hostname:
            return

        connector = EdgeConnector()
        try:
            # Match the SDK's proxy policy and SSL context so the WebSocket
            # upgrade can use the underlying TLS connection.
            async with aiohttp.ClientSession(
                connector=connector, connector_owner=False, trust_env=True,
                timeout=aiohttp.ClientTimeout(total=3),
            ) as session, session.head(
                f"https://{endpoint.netloc}/", ssl=context, allow_redirects=False,
            ) as response:
                if response.status >= 500 or response.status == 429:
                    return
                await response.read()
            self.connector = connector
            self.ready_event.set()
            if self.on_ready is not None:
                self.on_ready("tls")
            await asyncio.sleep(hold_seconds)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return
        finally:
            self.connector = None
            if not self.claimed:
                await connector.close()

    def take(self):
        connector, self.connector = self.connector, None
        self.claimed = connector is not None
        return connector


class EdgeSpeechSocket:
    def __init__(self, session, socket):
        self.session = session
        self.socket = socket
        self.turns = 0
        self.configured = False

    async def close(self):
        await self.session.close()

    async def configure(self):
        await self.socket.send_str(
            f"X-Timestamp:{communicate.date_to_string()}\r\n"
            "Content-Type:application/json; charset=utf-8\r\n"
            "Path:speech.config\r\n\r\n"
            '{"context":{"synthesis":{"audio":{"metadataoptions":'
            '{"sentenceBoundaryEnabled":"false","wordBoundaryEnabled":"false"},'
            '"outputFormat":"audio-24khz-48kbitrate-mono-mp3"}}}}\r\n'
        )
        self.configured = True

    async def audio(self, request):
        """Send the one approved unit, yielding the same MP3 format as the SDK."""
        parts = list(request.texts)
        if len(parts) != 1:
            raise ValueError("The prepared socket accepts exactly one Edge speech unit")
        if not self.configured:
            await self.configure()
        self.configured = False
        request_id = communicate.connect_id()
        await self.socket.send_str(communicate.ssml_headers_plus_data(
            request_id, communicate.date_to_string(),
            communicate.mkssml(request.tts_config, parts[0]),
        ))
        expected = request_id.encode('ascii').lower()
        received_audio = False
        async for message in self.socket:
            if message.type == aiohttp.WSMsgType.TEXT:
                lines, _ = message.data.split("\r\n\r\n", 1)
                headers = {name.lower(): value.strip() for name, value in (
                    line.split(":", 1) for line in lines.splitlines() if ":" in line)}
                if headers.get("path") == "turn.end":
                    source = headers.get("x-requestid", "").lower()
                    if (source or self.turns) and source != request_id.lower():
                        raise ValueError("Unexpected request ID at the end of Edge speech")
                    if received_audio:
                        self.turns += 1
                        return
                    break
            elif message.type == aiohttp.WSMsgType.BINARY:
                size = int.from_bytes(message.data[:2], "big")
                if not 0 < size <= len(message.data) - 2:
                    raise ValueError("Invalid Edge audio header")
                metadata = message.data[2:2 + size]
                headers = dict(line.split(b":", 1) for line in metadata.split(b"\r\n") if line)
                source = headers.get(b'X-RequestId', b'').strip().lower()
                if (source or self.turns) and source != expected:
                    raise ValueError("Unexpected request ID on an Edge speech frame")
                audio = message.data[2 + size:]
                if headers.get(b"Path") != b"audio":
                    raise ValueError("Expected an Edge audio message")
                if audio:
                    if headers.get(b"Content-Type") != b"audio/mpeg":
                        raise ValueError("Unexpected Edge audio format")
                    received_audio = True
                    yield audio
            elif message.type == aiohttp.WSMsgType.ERROR:
                break
        raise ValueError("Edge closed before completing synthesis")


class EdgeWebsocketPreconnect(EdgePreconnect):
    """Open a speech socket and optionally warm it with a fixed application cue."""

    def __init__(self, fixed_warmup=None):
        super().__init__()
        self.ready = None
        self.fixed_warmup = fixed_warmup

    async def prepare(self, hold_seconds=8):
        session = aiohttp.ClientSession(trust_env=True, timeout=aiohttp.ClientTimeout(total=5))
        try:
            url = (f"{communicate.WSS_URL}&ConnectionId={communicate.connect_id()}"
                   f"&Sec-MS-GEC={communicate.DRM.generate_sec_ms_gec()}"
                   f"&Sec-MS-GEC-Version={communicate.SEC_MS_GEC_VERSION}")
            socket = await asyncio.wait_for(session.ws_connect(
                url, compress=15, headers=communicate.DRM.headers_with_muid(communicate.WSS_HEADERS),
                ssl=communicate._SSL_CTX,
                timeout=aiohttp.ClientWSTimeout(ws_receive=60),
            ), timeout=5)
            link = EdgeSpeechSocket(session, socket)
            await link.configure()
            if self.fixed_warmup is not None:
                # Discard the complete public cue, including turn.end. No audio
                # from it can be handed to the caller or enter the device queue.
                async def consume_cue():
                    async for _ in link.audio(self.fixed_warmup):
                        pass
                await asyncio.wait_for(consume_cue(), 4)
            self.ready = link
            self.ready_event.set()
            if self.on_ready is not None:
                self.on_ready("voice" if self.fixed_warmup is not None else "websocket")
            await asyncio.sleep(hold_seconds)
            return
        except (aiohttp.ClientError, asyncio.TimeoutError, AttributeError, TypeError, ValueError):
            pass
        finally:
            self.ready = None
            if not self.claimed:
                await session.close()
        if self.fixed_warmup is None:
            await super().prepare(hold_seconds)

    def take(self):
        if self.ready is None or self.ready.socket.closed:
            return super().take()
        self.claimed = True
        return self.ready
