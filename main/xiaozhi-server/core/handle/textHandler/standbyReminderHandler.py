"""A device-authenticated standby reminder is system output, never a child's utterance."""
import asyncio
import json
import re

from core.handle.textMessageHandler import TextMessageHandler
from core.handle.textMessageType import TextMessageType
from core.handle.petHandle import request, reply_policy, reminder_idle, start_reminder_playback

REJECTION_SEND_TIMEOUT = 1


def activity(conn):
    return tuple(getattr(conn, name, 0) for name in (
        'monitor_generation', 'audio_input_generation', 'pet_input_generation',
        'last_voice_activity_time'))


class StandbyReminderHandler(TextMessageHandler):
    @property
    def message_type(self):
        return TextMessageType.STANDBY_REMINDER

    async def handle(self, conn, message):
        reminder_id = message.get('id')
        if not isinstance(reminder_id, str) or not re.fullmatch(r'[a-f0-9]{32}', reminder_id):
            return
        if getattr(conn, 'standby_reminder_busy', False):
            return
        conn.standby_reminder_busy = True
        conn.standby_reminder_task = asyncio.create_task(self._deliver(conn, reminder_id, activity(conn)))

    async def _deliver(self, conn, reminder_id, original_activity):
        def current():
            return (not conn.stop_event.is_set() and activity(conn) == original_activity
                    and not getattr(conn, 'need_bind', False))

        try:
            # Model/provider setup may still be completing after the protocol hello.
            for _ in range(40):
                if not current() or getattr(conn, 'client_have_voice', False) or getattr(conn, 'client_is_speaking', False):
                    raise ValueError('REMINDER_BUSY')
                if getattr(conn, 'tts', None) is not None:
                    break
                await asyncio.sleep(.1)
            if not current() or not reminder_idle(conn):
                raise ValueError('REMINDER_UNAVAILABLE')
            status = await request(conn, 'reminder', {'mac': conn.device_id, 'id': reminder_id})
            item = status.get('reminder', {})
            if (not current() or not reminder_idle(conn) or not status.get('allowed')
                    or item.get('id') != reminder_id or not item.get('reply')):
                raise ValueError('REMINDER_REVOKED')
            from core.handle.monitorHandle import chat_with_monitor
            from core.utils.turn_dispatcher import submit_monitor_turn
            conn.pet_settings = status
            conn.client_abort = False
            conn.monitor_generation = getattr(conn, 'monitor_generation', 0) + 1
            policy = {**reply_policy(item['reply']), 'childId': status['childId'],
                      'version': status['version'] if status.get('standalone') else status.get('monitorVersion'),
                      'preserveContext': True}
            if not await start_reminder_playback(conn):
                raise ValueError('REMINDER_INTERRUPTED')
            submit_monitor_turn(conn, chat_with_monitor, policy, conn.monitor_generation)
        except asyncio.CancelledError:
            raise
        except Exception:
            if not conn.stop_event.is_set():
                try:
                    await asyncio.wait_for(conn.websocket.send(json.dumps({'type': 'standby_reminder', 'state': 'rejected', 'id': reminder_id})), timeout=REJECTION_SEND_TIMEOUT)
                except Exception:
                    pass  # A closed transport must not leave an unobserved task exception.
        finally:
            conn.standby_reminder_busy = False
            if getattr(conn, 'standby_reminder_task', None) is asyncio.current_task():
                conn.standby_reminder_task = None
