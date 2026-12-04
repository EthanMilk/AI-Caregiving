import asyncio
import logging
import hashlib
import httpx
import re
from contextlib import asynccontextmanager
from importlib import import_module

import websockets
from config.logger import setup_logging


class SuppressInvalidHandshakeFilter(logging.Filter):
    """过滤掉无效握手错误日志（如HTTPS访问WS端口）"""

    def filter(self, record):
        msg = record.getMessage()
        suppress_keywords = [
            "opening handshake failed",
            "did not receive a valid HTTP request",
            "connection closed while reading HTTP request",
            "line without CRLF",
        ]
        return not any(keyword in msg for keyword in suppress_keywords)


def _setup_websockets_logger():
    """配置 websockets 相关的所有 logger，过滤无效握手错误"""
    filter_instance = SuppressInvalidHandshakeFilter()
    for logger_name in ["websockets", "websockets.server", "websockets.client"]:
        logger = logging.getLogger(logger_name)
        logger.addFilter(filter_instance)


_setup_websockets_logger()


from core.connection import ConnectionHandler
from config.config_loader import get_config_from_api_async
from core.auth import AuthManager, AuthenticationError
from core.utils.modules_initialize import initialize_modules
from core.utils.util import check_vad_update, check_asr_update
from core.utils.device_diagnostics import DeviceDiagnostics
from core.utils.device_control import DeviceControl

TAG = __name__


class WebSocketServer:
    def __init__(self, config: dict):
        self.config = config
        self.logger = setup_logging(config)
        self.diagnostics = DeviceDiagnostics(config, self.logger)
        self.device_control = DeviceControl(config)
        self.config_lock = asyncio.Lock()
        auth_config = config["server"].get("auth", {})
        self.auth_enable = auth_config.get("enabled", False)
        self.allowed_devices = set(auth_config.get("allowed_devices", []))
        self.auth = AuthManager(
            secret_key=config["server"]["auth_key"],
            expire_seconds=auth_config.get("expire_seconds"),
        )

    def _initialize_modules(self):
        if self.config.get("read_config_from_api"):
            # Managed profiles select their providers per device. Load the
            # bundled OpenAI adapter while the listener is still held so the
            # first device starts with the SDK already loaded.
            try:
                import_module("core.providers.llm.openai.openai")
            except ImportError as exc:
                self.logger.bind(tag=TAG).warning(
                    "OpenAI 适配器启动预加载不可用: {}", type(exc).__name__
                )
        modules = initialize_modules(
            self.logger,
            self.config,
            "VAD" in self.config["selected_module"],
            "ASR" in self.config["selected_module"],
            "LLM" in self.config["selected_module"],
            False,
            "Memory" in self.config["selected_module"],
            "Intent" in self.config["selected_module"],
        )
        self._vad = modules["vad"] if "vad" in modules else None
        self._asr = modules["asr"] if "asr" in modules else None
        self._llm = modules["llm"] if "llm" in modules else None
        self._intent = modules["intent"] if "intent" in modules else None
        self._memory = modules["memory"] if "memory" in modules else None

    @asynccontextmanager
    async def listen(self):
        server_config = self.config["server"]
        host = server_config.get("ip", "0.0.0.0")
        port = int(server_config.get("port", 8000))
        tls = None
        if server_config.get("tls"):
            import ssl
            tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls.minimum_version = ssl.TLSVersion.TLSv1_2
            tls.load_cert_chain(server_config["tls"]["certfile"], server_config["tls"]["keyfile"])

        # Hold the port while loading models. Start accepting devices only
        # once their connection handlers can use the initialized modules.
        try:
            server = await websockets.serve(
                self._handle_connection,
                host,
                port,
                process_request=self._http_response,
                ping_interval=None,
                start_serving=False,
                ssl=tls,
            )
        except OSError:
            self.logger.bind(tag=TAG).exception("WebSocket 端口绑定失败 {}:{}", host, port)
            raise

        try:
            await asyncio.to_thread(self._initialize_modules)
            self.diagnostics.start()
            await server.start_serving()
            yield
        finally:
            self.shutting_down = True
            server.close()
            try:
                await server.wait_closed()
            finally:
                await self.diagnostics.close()

    async def _handle_connection(self, websocket: websockets.ServerConnection):
        if not websocket.request.headers.get_all("Device-Id"):
            # 尝试从 URL 的查询参数中获取 device-id
            from urllib.parse import parse_qs, urlparse

            # 从 WebSocket 请求中获取路径
            request_path = websocket.request.path
            if not request_path:
                self.logger.bind(tag=TAG).error("无法获取请求路径")
                await websocket.close()
                return
            parsed_url = urlparse(request_path)
            query_params = parse_qs(parsed_url.query)
            if "device-id" not in query_params:
                await websocket.send("端口正常，如需测试连接，请启动digital-human测试")
                await websocket.close()
                return
            else:
                websocket.request.headers["device-id"] = query_params["device-id"][0]
            if "client-id" in query_params:
                websocket.request.headers["client-id"] = query_params["client-id"][0]
            if "authorization" in query_params:
                websocket.request.headers["authorization"] = query_params[
                    "authorization"
                ][0]

        """处理新连接，每次创建独立的ConnectionHandler"""
        # 先认证，后建立连接
        try:
            credential = await self._handle_auth(websocket)
        except AuthenticationError:
            await websocket.send("认证失败")
            await websocket.close()
            return
        # 创建ConnectionHandler时传入当前server实例
        handler = ConnectionHandler(
            self.config,
            self._vad,
            self._asr,
            self._llm,
            self._memory,
            self._intent,
            self,  # 传入server实例
        )
        watch = None
        if credential is not None:
            mac, revision = credential
            handler.credential_check = lambda: self._credential_current(mac, revision)
            handler.device_credential_revision = revision
            watch = asyncio.create_task(self._watch_credential(handler))
        try:
            await handler.handle_connection(websocket)
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"处理连接时出错: {e}")
        finally:
            if watch is not None:
                watch.cancel()
                await asyncio.gather(watch, return_exceptions=True)
            # 强制关闭连接（如果还没有关闭的话）
            try:
                # 安全地检查WebSocket状态并关闭
                if hasattr(websocket, "closed") and not websocket.closed:
                    await websocket.close()
                elif hasattr(websocket, "state") and websocket.state.name != "CLOSED":
                    await websocket.close()
                else:
                    # 如果没有closed属性，直接尝试关闭
                    await websocket.close()
            except Exception as close_error:
                self.logger.bind(tag=TAG).error(
                    f"服务器端强制关闭连接时出错: {close_error}"
                )

    async def _http_response(self, websocket, request_headers):
        headers = request_headers.headers
        connection_values = headers.get_all("Connection")
        if any(token.strip().lower() == "upgrade"
               for value in connection_values for token in value.split(",")):
            return None
        return websocket.respond(200, "Server is running\n")

    async def _credential_current(self, mac, revision):
        try:
            settings = self.config["manager-api"]
            async with httpx.AsyncClient(timeout=httpx.Timeout(3, connect=1), trust_env=False) as client:
                response = await client.post(
                    settings["url"].rstrip("/") + "/config/device-auth/status",
                    headers={"Authorization": "Bearer " + settings["secret"]},
                    json={"mac": mac, "revision": revision},
                )
            if response.status_code == 200:
                current = response.json().get("current")
                return current if isinstance(current, bool) else None
        except (httpx.HTTPError, ValueError, AttributeError, KeyError):
            pass
        return None

    async def _watch_credential(self, handler):
        consecutive_failures = 0
        while not handler.stop_event.is_set():
            await asyncio.sleep(5)
            current = await handler.credential_check()
            consecutive_failures = consecutive_failures + 1 if current is None else 0
            if current is False or consecutive_failures >= 2:
                reason = "AUTH_REVOKED" if current is False else "AUTH_UNAVAILABLE"
                self.device_control.retire(handler, reason)
                return

    async def update_config(self) -> bool:
        """更新服务器配置并重新初始化组件

        Returns:
            bool: 更新是否成功
        """
        try:
            async with self.config_lock:
                # 重新获取配置（使用异步版本）
                new_config = await get_config_from_api_async(self.config)
                if new_config is None:
                    self.logger.bind(tag=TAG).error("获取新配置失败")
                    return False
                self.logger.bind(tag=TAG).info(f"获取新配置成功")
                # 检查 VAD 和 ASR 类型是否需要更新
                update_vad = check_vad_update(self.config, new_config)
                update_asr = check_asr_update(self.config, new_config)
                self.logger.bind(tag=TAG).info(
                    f"检查VAD和ASR类型是否需要更新: {update_vad} {update_asr}"
                )
                # 更新配置
                self.config = new_config
                # 重新初始化组件
                modules = initialize_modules(
                    self.logger,
                    new_config,
                    update_vad,
                    update_asr,
                    "LLM" in new_config["selected_module"],
                    False,
                    "Memory" in new_config["selected_module"],
                    "Intent" in new_config["selected_module"],
                )

                # 更新组件实例
                if "vad" in modules:
                    self._vad = modules["vad"]
                if "asr" in modules:
                    self._asr = modules["asr"]
                if "llm" in modules:
                    self._llm = modules["llm"]
                if "intent" in modules:
                    self._intent = modules["intent"]
                if "memory" in modules:
                    self._memory = modules["memory"]
                self.logger.bind(tag=TAG).info(f"更新配置任务执行完毕")
                return True
        except Exception as e:
            self.logger.bind(tag=TAG).error(f"更新服务器配置失败: {str(e)}")
            return False

    async def _handle_auth(self, websocket: websockets.ServerConnection):
        # 先认证，后建立连接
        if self.auth_enable:
            request_headers = websocket.request.headers
            if hasattr(request_headers, "get_all"):
                for name in ("device-id", "client-id", "authorization", "device-challenge", "device-proof"):
                    if len(request_headers.get_all(name)) > 1:
                        raise AuthenticationError("Duplicate device authentication header")
            header_items = getattr(request_headers, "raw_items", request_headers.items)
            headers = {name.lower(): value for name, value in header_items()}
            device_id = headers.get("device-id", None)
            client_id = headers.get("client-id", None)
            managed = bool(self.config.get("manager-api", {}).get("url"))
            if not managed and self.allowed_devices and device_id in self.allowed_devices:
                # 如果属于白名单内的设备，不校验token，直接放行
                return
            else:
                # 否则校验token
                token = headers.get("authorization", "")
                if token.startswith("Bearer "):
                    token = token[7:]  # 移除'Bearer '前缀
                else:
                    raise AuthenticationError("Missing or invalid Authorization header")
                # 进行认证
                auth_success = self.auth.verify_token(
                    token, client_id=client_id, username=device_id
                )
                if not auth_success:
                    raise AuthenticationError("Invalid token")
                if managed:
                    settings = self.config["manager-api"]
                    challenge, proof = headers.get("device-challenge"), headers.get("device-proof")
                    if not isinstance(challenge, str) or len(challenge) > 1024 or not re.fullmatch(r"[0-9a-f]{64}", proof or ""):
                        raise AuthenticationError("Device proof required")
                    try:
                        async with httpx.AsyncClient(timeout=httpx.Timeout(3, connect=1), trust_env=False) as client:
                            response = await client.post(settings["url"].rstrip("/")+"/config/device-auth/verify",
                                headers={"Authorization": "Bearer "+settings["secret"]},
                                json={"mac": device_id, "clientId": client_id,
                                      "challenge": challenge,
                                      "proof": proof,
                                      "bodyHash": hashlib.sha256(token.encode()).hexdigest()})
                        data = response.json() if response.status_code == 200 else {}
                        revision = data.get("revision")
                        if (data.get("verified") is not True or not isinstance(revision, str)
                                or not re.fullmatch(r"[0-9a-f]{64}", revision)):
                            raise AuthenticationError("Invalid device proof")
                        return device_id, revision
                    except AuthenticationError:
                        raise
                    except Exception:
                        raise AuthenticationError("Device verification unavailable") from None
