from enum import Enum


class TextMessageType(Enum):
    """消息类型枚举"""
    HELLO = "hello"
    ABORT = "abort"
    LISTEN = "listen"
    IOT = "iot"
    MCP = "mcp"
    SERVER = "server"
    PING = "ping"
    AUDIO_GAP = "audio_gap"
    STANDBY_REMINDER = "standby_reminder"
    TTS_ACK = "tts_ack"
