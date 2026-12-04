import asyncio
import socket
import threading
from unittest.mock import AsyncMock, Mock

import pytest
import websockets

from core.websocket_server import WebSocketServer


def gateway(port):
    server = object.__new__(WebSocketServer)
    server.config = {"server": {"ip": "127.0.0.1", "port": port}}
    server.logger = Mock()
    server.diagnostics = Mock(close=AsyncMock())
    server._initialize_modules = Mock()
    return server


async def test_bind_failure_does_not_start_modules_or_report_ready():
    with socket.socket() as existing:
        existing.bind(("127.0.0.1", 0))
        existing.listen()
        server = gateway(existing.getsockname()[1])
        with pytest.raises(OSError):
            async with server.listen():
                pytest.fail("An occupied port must prevent gateway startup")
        server._initialize_modules.assert_not_called()
        server.diagnostics.start.assert_not_called()


async def test_port_is_held_during_model_load_and_serves_websocket_afterward(unused_tcp_port):
    server = gateway(unused_tcp_port)

    def load_modules():
        with socket.socket() as competing:
            with pytest.raises(OSError):
                competing.bind(("127.0.0.1", unused_tcp_port))

    server._initialize_modules.side_effect = load_modules
    async with server.listen():
        async with websockets.connect(f"ws://127.0.0.1:{unused_tcp_port}/xiaozhi/v1/") as client:
            assert client.response.status_code == 101
            assert "端口正常" in await client.recv()

    server.diagnostics.close.assert_awaited_once()


async def test_model_loading_keeps_event_loop_responsive(unused_tcp_port):
    server = gateway(unused_tcp_port)
    released = threading.Event()

    def load_modules():
        assert released.wait(1), 'Model initialization blocked the event loop'

    server._initialize_modules.side_effect = load_modules
    timer = asyncio.get_running_loop().call_later(.03, released.set)
    try:
        async with server.listen():
            assert released.is_set()
    finally:
        timer.cancel()


def test_managed_startup_loads_openai_adapter_without_default_llm(monkeypatch):
    server = gateway(0)
    server.config.update(read_config_from_api=True, selected_module={"ASR": "ASR_FunASR"})
    load_adapter = Mock()
    monkeypatch.setattr("core.websocket_server.import_module", load_adapter)

    def initialize(*args):
        load_adapter.assert_called_once_with("core.providers.llm.openai.openai")
        return {"asr": "shared-asr"}

    monkeypatch.setattr("core.websocket_server.initialize_modules", initialize)

    WebSocketServer._initialize_modules(server)

    assert server._asr == "shared-asr"
    assert server._llm is None


@pytest.mark.parametrize("connection", [
    "Connection: keep-alive, Upgrade",
    "Connection: keep-alive\r\nConnection: Upgrade",
])
async def test_upgrade_token_can_appear_with_other_connection_tokens(unused_tcp_port, connection):
    server = gateway(unused_tcp_port)
    async with server.listen():
        reader, writer = await asyncio.open_connection("127.0.0.1", unused_tcp_port)
        try:
            writer.write((f"GET /xiaozhi/v1/ HTTP/1.1\r\nHost: localhost\r\n{connection}\r\n"
                          "Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
                          "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n").encode())
            await writer.drain()
            assert b" 101 " in await asyncio.wait_for(reader.readline(), 2)
            await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            frame = await asyncio.wait_for(reader.readexactly(2), 2)
            assert frame[0] == 0x81 and frame[1] < 126
            assert "端口正常" in (await reader.readexactly(frame[1])).decode()
        finally:
            writer.close()
            await writer.wait_closed()
