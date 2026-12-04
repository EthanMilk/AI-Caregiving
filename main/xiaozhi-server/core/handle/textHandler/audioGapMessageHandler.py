"""Negotiated capture-loss boundary; never execute a truncated utterance."""
import json

from core.handle.textMessageHandler import TextMessageHandler
from core.handle.textMessageType import TextMessageType
from core.utils.audio_input import resync_capture


class AudioGapTextMessageHandler(TextMessageHandler):
    @property
    def message_type(self):
        return TextMessageType.AUDIO_GAP

    async def handle(self, conn, msg_json):
        gap = msg_json.get('gap_id')
        if (getattr(conn, 'features', {}).get('audio_continuity') is not True
                or msg_json.get('session_id') != getattr(conn, 'session_id', None)
                or type(gap) is not int or not 1 <= gap <= 0xffffffff):
            return
        previous = getattr(conn, 'audio_capture_gap_id', 0)
        if previous and ((gap - previous) & 0xffffffff) >= 0x80000000:
            return
        if gap != previous:
            # Invalidate running ASR/routing and require one quiet second. The
            # device waits for this ACK before resuming audio on either transport.
            resync_capture(conn)
            # The first frame after this acknowledged boundary starts a new
            # sequence. A repeated ACK must preserve an already resumed stream.
            conn.capture_wire_position = None
            conn.audio_capture_gap_id = gap
            stats = getattr(conn, 'audio_input_stats', None)
            if stats is None:
                stats = conn.audio_input_stats = {'frames': 0, 'pcmBytes': 0, 'voiceFrames': 0}
            stats['captureGaps'] = stats.get('captureGaps', 0) + 1
        await conn.websocket.send(json.dumps({'type': 'audio_gap', 'state': 'accepted',
            'gap_id': gap, 'session_id': conn.session_id}))
