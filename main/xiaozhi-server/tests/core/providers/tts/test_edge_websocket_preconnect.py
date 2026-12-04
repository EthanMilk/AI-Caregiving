from types import SimpleNamespace
from unittest.mock import AsyncMock

import aiohttp
import edge_tts
import pytest

from core.providers.tts.edge_transport import EdgeSpeechSocket, EdgeWebsocketPreconnect


def messages(include_terminal):
    header = b"X-RequestId:test\r\nPath:audio\r\nContent-Type:audio/mpeg"
    yield SimpleNamespace(type=aiohttp.WSMsgType.BINARY,
                          data=len(header).to_bytes(2, "big") + header + b"mp3")
    if include_terminal:
        yield SimpleNamespace(type=aiohttp.WSMsgType.TEXT, data="Path:turn.end\r\n\r\n")


class Socket:
    closed = False

    def __init__(self, include_terminal=True):
        self.include_terminal = include_terminal
        self.send_str = AsyncMock()

    async def __aiter__(self):
        for message in messages(self.include_terminal):
            yield message


@pytest.mark.asyncio
@pytest.mark.parametrize("complete", [True, False])
async def test_warm_socket_requires_terminal_message(complete):
    socket = Socket(complete)
    lease = EdgeSpeechSocket(SimpleNamespace(close=AsyncMock()), socket)
    request = edge_tts.Communicate("安全短句。", voice="zh-CN-XiaoyiNeural")
    stream = lease.audio(request)
    assert socket.send_str.await_count == 0
    assert await anext(stream) == b"mp3"
    assert socket.send_str.await_count == 2
    assert "Path:ssml" in socket.send_str.await_args_list[1].args[0]
    with pytest.raises(StopAsyncIteration if complete else ValueError):
        await anext(stream)


@pytest.mark.asyncio
async def test_websocket_upgrade_does_not_send_any_application_message(monkeypatch):
    import asyncio

    socket = Socket()
    session = SimpleNamespace(ws_connect=AsyncMock(return_value=socket), close=AsyncMock())
    monkeypatch.setattr(aiohttp, "ClientSession", lambda **kwargs: session)
    warm = EdgeWebsocketPreconnect()
    task = asyncio.create_task(warm.prepare())
    try:
        for _ in range(20):
            if warm.ready is not None:
                break
            await asyncio.sleep(0)
        lease = warm.take()
        assert isinstance(lease, EdgeSpeechSocket)
        session.ws_connect.assert_awaited_once()
        socket.send_str.assert_not_called()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    session.close.assert_not_called()
    await lease.close()
    session.close.assert_awaited_once()
