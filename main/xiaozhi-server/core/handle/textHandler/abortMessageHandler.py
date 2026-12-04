from typing import Dict, Any

from core.handle.abortHandle import handleAbortMessage
from core.handle.textMessageHandler import TextMessageHandler
from core.handle.textMessageType import TextMessageType


class AbortTextMessageHandler(TextMessageHandler):
    """Abort消息处理器"""

    @property
    def message_type(self) -> TextMessageType:
        return TextMessageType.ABORT

    async def handle(self, conn, msg_json: Dict[str, Any]) -> None:
        if msg_json.get("reason") == "wake_word_detected":
            from core.utils.s31_first_setup import restart_take_after_wake

            if restart_take_after_wake(conn):
                return
        await handleAbortMessage(conn)
