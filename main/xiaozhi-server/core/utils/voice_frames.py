"""Negotiated S31 WebSocket v1 audio, per-connection and in 16 kHz capture time."""
import struct

CAPTURE = struct.Struct("!2sBBII")


def accepts_short_frames(conn, hello, params, features):
    return (not getattr(conn, "conn_from_mqtt_gateway", False)
            and hello.get("transport") == "websocket" and type(hello.get("version")) is int
            and hello["version"] == 1 and features.get("opus20_v1") is True
            and isinstance(params, dict) and params.get("format") == "opus"
            and params.get("sample_rate") == 16000 and params.get("channels") == 1
            and params.get("frame_duration") == 60)


def packet_ms(packet):
    """RFC 6716 section 3.1, for the durations supported by the device decoder."""
    if not packet:
        raise ValueError("empty Opus packet")
    config, code = packet[0] >> 3, packet[0] & 3
    ticks = ((4, 8, 16, 24)[config & 3] if config < 12 else
             (4, 8)[config & 1] if config < 16 else (1, 2, 4, 8)[config & 3])
    count = (1 if code == 0 else 2 if code < 3 else (packet[1] & 63) if len(packet) > 1 else 0)
    duration = ticks * count * 5
    if duration % 2 or duration // 2 not in (5, 10, 20, 40, 60, 80, 100, 120):
        raise ValueError("unsupported Opus duration")
    return duration // 2


def capture_packet(conn, message):
    from core.utils.audio_input import resync_capture
    try:
        if not CAPTURE.size < len(message) <= CAPTURE.size + 1275:
            raise ValueError("capture size")
        magic, duration, reserved, sequence, end = CAPTURE.unpack_from(message)
        if magic != b"XC" or reserved:
            raise ValueError("capture header")
        if sequence == 0 and end == 0:
            return None
        packet = message[CAPTURE.size:]
        if not sequence or duration != 20 or packet_ms(packet) != 20:
            raise ValueError("capture duration")
        last = getattr(conn, "capture_wire_position", None)
        conn.capture_wire_position = (sequence, end)
        if last is not None and (sequence != (((last[0] + 1) & 0xffffffff) or 1)
                                 or end != (last[1] + 320) & 0xffffffff):
            raise ValueError("capture discontinuity")
        return packet, end
    except ValueError:
        if not getattr(conn, "audio_input_resyncing", False):
            resync_capture(conn)
        return None
