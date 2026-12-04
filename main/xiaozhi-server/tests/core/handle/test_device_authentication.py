import asyncio
import hashlib
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
import pytest

from core.auth import AuthManager, AuthenticationError
from core.websocket_server import WebSocketServer


def target():
    server=object.__new__(WebSocketServer)
    server.auth_enable=True;server.allowed_devices={"30:ed:a0:2b:76:d0"}
    server.config={"manager-api":{"url":"http://127.0.0.1:8004/xiaozhi","secret":"synthetic-service-key"}}
    server.auth=AuthManager("synthetic-hmac-key")
    token=server.auth.generate_token("test-client","30:ed:a0:2b:76:d0")
    headers={"device-id":"30:ed:a0:2b:76:d0","client-id":"test-client","authorization":"Bearer "+token,
             "device-challenge":"signed-opaque-challenge","device-proof":"a"*64}
    return server,SimpleNamespace(request=SimpleNamespace(headers=headers)),token


@pytest.mark.asyncio
async def test_public_mac_whitelist_and_old_bearer_token_do_not_bypass_device_proof():
    server,ws,_=target();ws.request.headers.pop("device-proof")
    with patch("core.websocket_server.httpx.AsyncClient") as factory:
        with pytest.raises(AuthenticationError):await server._handle_auth(ws)
        factory.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("status,verified",[(200,True),(403,False),(503,False)])
async def test_proof_is_bound_to_bearer_and_service_failure_is_closed(status,verified):
    server,ws,token=target();post=AsyncMock(return_value=SimpleNamespace(status_code=status,json=lambda:{"verified":verified,"revision":"b"*64}))
    with patch("core.websocket_server.httpx.AsyncClient") as factory:
        factory.return_value.__aenter__.return_value.post=post
        if verified:assert await server._handle_auth(ws)==(ws.request.headers["device-id"],"b"*64)
        else:
            with pytest.raises(AuthenticationError):await server._handle_auth(ws)
        body=post.call_args.kwargs["json"]
        assert body["bodyHash"]==hashlib.sha256(token.encode()).hexdigest()
        assert "synthetic-service-key" not in str(body)


def test_future_dated_tokens_are_rejected():
    manager=AuthManager("synthetic")
    with patch("core.auth.time.time",return_value=10000):token=manager.generate_token("client","device")
    with patch("core.auth.time.time",return_value=9000):assert not manager.verify_token(token,"client","device")


@pytest.mark.asyncio
async def test_revalidation_retires_only_the_connection_that_was_checked():
    from core.utils.device_control import DeviceControl
    server, ws, _ = target()
    mac = ws.request.headers["device-id"]
    control = DeviceControl(server.config)
    old = SimpleNamespace(device_id=mac, stop_event=asyncio.Event(), close=AsyncMock(),
                          credential_check=AsyncMock(return_value=False))
    request = SimpleNamespace(match_info={"mac": mac},
                              headers={"Authorization": "Bearer synthetic-service-key"})
    control.register(old)
    await control.revalidate(request)
    await asyncio.gather(*control.retiring_tasks)
    assert old.stop_event.is_set() and old.diagnostic_close_reason == "AUTH_REVOKED"
    old.close.assert_awaited_once()
    fresh = SimpleNamespace(device_id=mac, stop_event=asyncio.Event(),
                            credential_check=AsyncMock(return_value=True))
    control.register(fresh)
    await control.revalidate(request)
    assert not fresh.stop_event.is_set()
