"""Display a voice setup prompt using the S31's acknowledged LCD renderer."""

import asyncio
import json
import secrets

from aiohttp import web


_SHOW = "self.education.show_card"
_STATUS = "self.education.get_card_status"
_CLEAR = "self.education.clear_card"
_TIMEOUT = 5.0


class SetupScreen:
    def __init__(self, conn):
        self.conn = conn
        self.card_id = "s31-voice-" + secrets.token_hex(10)
        self.may_be_visible = False

    async def _call(self, name, arguments, remaining):
        control = self.conn.server.device_control
        response = await asyncio.wait_for(
            control.rpc(self.conn, "tools/call", {"name": name, "arguments": arguments}),
            remaining,
        )
        if not isinstance(response, dict) or response.get("isError"):
            return None
        for item in response.get("content", []):
            if isinstance(item, dict) and item.get("type") == "text":
                return json.loads(item.get("text", ""))
        return None

    async def present(self, title, body, visible_ms):
        """Return only non-sensitive receipt fields after this exact card is on the LCD."""
        loop = asyncio.get_running_loop()
        end = loop.time() + _TIMEOUT
        try:
            client = getattr(self.conn, "mcp_client", None)
            while client is None or not await client.is_ready():
                if self.conn.stop_event.is_set() or loop.time() >= end:
                    return None
                await asyncio.sleep(.05)
                client = getattr(self.conn, "mcp_client", None)
            previous = await self._call(_STATUS, {}, max(0, end - loop.time()))
            if not isinstance(previous, dict) or previous.get("accepted") is not False:
                return None
            card = {"id": self.card_id, "title": title, "strokeData": "", "pages": [body],
                    "autoCloseMs": visible_ms}
            self.may_be_visible = True
            status = await self._call(_SHOW, {"card": json.dumps(card, ensure_ascii=False)},
                                      max(0, end - loop.time()))
            while isinstance(status, dict) and status.get("cardId") == self.card_id and status.get("accepted") is True:
                revision = status.get("cardRevision")
                presented = status.get("presentedRevision")
                flushes = status.get("lcdFlushCount")
                if (status.get("lcdReady") is True and status.get("visualKind") == "text"
                        and status.get("coveredByPet") is False and type(revision) is int and revision > 0
                        and type(presented) is int and presented >= revision and type(flushes) is int and flushes > 0):
                    return {"cardId": self.card_id, "cardRevision": revision,
                            "presentedRevision": presented, "lcdFlushCount": flushes}
                remaining = end - loop.time()
                if remaining <= 0 or self.conn.stop_event.is_set():
                    break
                await asyncio.sleep(min(.08, remaining))
                status = await self._call(_STATUS, {}, max(0, end - loop.time()))
        except (asyncio.TimeoutError, OSError, ValueError, TypeError, AttributeError, web.HTTPException):
            pass
        return None

    async def clear(self):
        # A timed-out show may have reached the device. Check ownership before clearing it.
        if not self.may_be_visible or self.conn.stop_event.is_set():
            return
        try:
            status = await self._call(_STATUS, {}, 1.5)
            if isinstance(status, dict) and status.get("cardId") == self.card_id:
                await self._call(_CLEAR, {}, 1.5)
        except (asyncio.TimeoutError, OSError, ValueError, TypeError, AttributeError, web.HTTPException):
            pass
        finally:
            self.may_be_visible = False
