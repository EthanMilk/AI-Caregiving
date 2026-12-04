"""Owner-authorized manager commands over the device's existing MCP connection.

Admin tools are discovered separately, never added to the model's tool cache.
Only the manager's server credential can access this internal HTTP bridge.
"""
import asyncio
import hmac
import json
import re

from aiohttp import web


class DeviceControl:
    def __init__(self, config):
        self.secret = str(config.get("manager-api", {}).get("secret") or "")
        self.connections = {}
        self.locks = {}
        self.retiring_tasks = set()

    def register(self, conn):
        mac = str(conn.device_id or "").lower()
        if re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}", mac):
            old = self.connections.get(mac)
            self.connections[mac] = conn
            if old is not None and old is not conn:
                self.retire(old, 'CONNECTION_LOST')

    def retire(self, conn, reason):
        if conn.stop_event.is_set():
            return
        conn.client_abort = True
        conn.stop_event.set()
        conn.monitor_generation = getattr(conn, 'monitor_generation', 0) + 1
        conn.education_generation = getattr(conn, 'education_generation', 0) + 1
        conn.audio_input_generation = getattr(conn, 'audio_input_generation', 0) + 1
        conn.diagnostic_close_reason = reason
        if callable(getattr(conn, 'close', None)):
            task = asyncio.create_task(conn.close())
            self.retiring_tasks.add(task)

            def retired(done):
                self.retiring_tasks.discard(done)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(retired)

    def unregister(self, conn):
        mac = str(getattr(conn,"device_id","")).lower()
        if self.connections.get(mac) is conn:
            self.connections.pop(mac, None)
            self.locks.pop(mac, None)

    def connection(self, mac):
        conn = self.connections.get(mac.lower())
        if not conn or conn.stop_event.is_set() or not conn.features.get("mcp") or not getattr(conn,"mcp_client",None):
            raise web.HTTPNotFound(text="DEVICE_CONTROL_OFFLINE")
        return conn

    def check_current(self, conn):
        mac = str(getattr(conn, 'device_id', '')).lower()
        if self.connections.get(mac) is not conn or conn.stop_event.is_set():
            raise web.HTTPConflict(text='DEVICE_CONNECTION_CHANGED')

    async def rpc(self, conn, method, params):
        self.check_current(conn)
        client = conn.mcp_client
        if not await client.is_ready():
            raise web.HTTPConflict(text="DEVICE_CONTROL_INITIALIZING")
        request_id = await client.get_next_id()
        future = asyncio.get_running_loop().create_future()
        await client.register_call_result_future(request_id, future)
        try:
            async def exchange():
                self.check_current(conn)
                await conn.websocket.send(json.dumps({"type":"mcp","payload":{
                    "jsonrpc":"2.0","id":request_id,"method":method,"params":params}}))
                return await future
            # A read operation is deliberately bounded; a timed-out write must
            # never be retried on another transport after it may have executed.
            result = await asyncio.wait_for(exchange(), timeout=12)
            self.check_current(conn)
            return result
        except asyncio.TimeoutError:
            raise web.HTTPGatewayTimeout(text="DEVICE_CONTROL_TIMEOUT")
        except web.HTTPException:
            raise
        except Exception:
            raise web.HTTPBadGateway(text="DEVICE_CONTROL_FAILED")
        finally:
            await client.cleanup_call_result(request_id)

    async def tools(self, conn):
        result = []
        cursor = None
        for _ in range(32):
            params = {"withUserTools":True}
            if cursor:
                params["cursor"] = cursor
            page = await self.rpc(conn,"tools/list",params)
            if not isinstance(page,dict) or not isinstance(page.get("tools"),list):
                raise web.HTTPBadGateway(text="DEVICE_CONTROL_INVALID_TOOLS")
            result.extend(page["tools"])
            cursor = page.get("nextCursor")
            if not cursor:
                return result
        raise web.HTTPBadGateway(text="DEVICE_CONTROL_TOO_MANY_PAGES")

    def authorized_mac(self, request):
        provided = request.headers.get("Authorization", "")
        expected = "Bearer " + self.secret
        if not self.secret or not hmac.compare_digest(provided.encode(),expected.encode()):
            raise web.HTTPUnauthorized(text="UNAUTHORIZED")
        mac = request.match_info["mac"].lower()
        if not re.fullmatch(r"[0-9a-f]{2}(?::[0-9a-f]{2}){5}",mac):
            raise web.HTTPBadRequest(text="INVALID_DEVICE")
        return mac

    async def revalidate(self, request):
        mac = self.authorized_mac(request)
        conn = self.connections.get(mac)
        check = getattr(conn, 'credential_check', None)
        if check is not None:
            current = await check()
            if current is None:
                raise web.HTTPServiceUnavailable(text="DEVICE_VERIFICATION_UNAVAILABLE")
            if not current and self.connections.get(mac) is conn:
                self.retire(conn, 'AUTH_REVOKED')
        return web.json_response({})

    async def handle(self, request):
        mac = self.authorized_mac(request)
        conn = self.connection(mac)
        lock = self.locks.setdefault(mac,asyncio.Lock())
        async with lock:
            if self.connections.get(mac) is not conn:
                raise web.HTTPConflict(text="DEVICE_CONNECTION_CHANGED")
            if request.method == "GET":
                from core.utils.audio_input import audio_input_snapshot
                return web.json_response({"tools":await self.tools(conn),"transport":"websocket",
                                          "audioInput":audio_input_snapshot(conn)})
            raw = await request.read()
            if len(raw)>65536:
                raise web.HTTPRequestEntityTooLarge(max_size=65536,actual_size=len(raw))
            try:
                body = json.loads(raw)
            except (ValueError,UnicodeDecodeError):
                raise web.HTTPBadRequest(text="INVALID_TOOL_CALL")
            if not isinstance(body,dict):
                raise web.HTTPBadRequest(text="INVALID_TOOL_CALL")
            name,arguments = body.get("name"),body.get("arguments",{})
            if not isinstance(name,str) or not isinstance(arguments,dict):
                raise web.HTTPBadRequest(text="INVALID_TOOL_CALL")
            # Refresh the admin list, independently of the model's normal tools.
            advertised = await self.tools(conn)
            if name not in {tool.get("name") for tool in advertised}:
                raise web.HTTPBadRequest(text="DEVICE_TOOL_UNAVAILABLE")
            result = await self.rpc(conn,"tools/call",{"name":name,"arguments":arguments})
            if isinstance(result,dict) and result.get("isError"):
                raise web.HTTPBadGateway(text="DEVICE_TOOL_FAILED")
            if isinstance(result,dict) and isinstance(result.get("content"),list):
                for item in result["content"]:
                    if isinstance(item,dict) and item.get("type")=="text":
                        text = item.get("text","")
                        try:
                            result = json.loads(text)
                        except (TypeError,ValueError):
                            result = text
                        break
            return web.json_response({"result":result})
