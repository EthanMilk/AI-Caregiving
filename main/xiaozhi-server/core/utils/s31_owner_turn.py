"""A wake opens capture. The selected mode authorizes only the current utterance."""
from dataclasses import dataclass
from hashlib import sha256
import hmac
import time


@dataclass(frozen=True)
class VoiceTurn:
    segment: str
    profile: str
    revision: str
    generation: int
    version: int
    voiceprint: bool

    def receipt(self, secret, device, session, content):
        end = int(time.time()) + 25
        digest = sha256(content.encode('utf-8')).hexdigest()
        values = ('s31-voice-turn-v2', device.lower(), session, self.segment, self.profile, self.revision,
                  str(self.voiceprint).lower(), str(self.version), digest, str(end))
        signature = hmac.digest(secret.encode('utf-8'), '\n'.join(values).encode('utf-8'), 'sha256').hex()
        return {'profile':self.profile, 'revision':self.revision, 'version':self.version,
                'voiceprint':self.voiceprint, 'expires':end, 'signature':signature}


def applies(conn):
    from core.utils.s31_owner_voiceprint import TARGET_DEVICE, requires_owner_voice
    return str(getattr(conn, 'device_id', '')).lower() == TARGET_DEVICE and requires_owner_voice(conn)


def open_for_wake(conn):
    # A new wake can never approve an earlier ambiguous question.
    if getattr(conn,'s31_question_challenge',None) is not None:
        from core.utils.s31_question_challenge import cancel
        cancel(conn)
    # The board greeting and the following question may overlap.
    conn.s31_wake_capture_until = time.monotonic() + 15


def window_open(conn, duration=0):
    now = time.monotonic()
    began = now - min(max(0., duration), 30.)
    return max(getattr(conn, 's31_wake_capture_until', 0.),
               getattr(conn, 's31_owner_active_until', 0.)) >= began


def accept_words(conn):
    conn.s31_owner_active_until = time.monotonic() + max(1, int(conn.config.get('close_connection_no_voice_time', 120)))
    conn.last_activity_time = time.time() * 1000
    conn.last_voice_activity_time = conn.last_activity_time

