"""Visible, temporary clarification without changing learning progress or history."""
import asyncio
import json
import uuid


async def show_learning_hint(conn, text):
    from core.handle.sendAudioHandle import send_display_message
    await send_display_message(conn, text)
    # Some devices intentionally hide user/STT text while a learning card is
    # open. Use their existing confirmed card path for this system response.
    if (not getattr(conn, 'read_config_from_api', False)
            or getattr(conn, 'need_bind', True)
            or getattr(conn, 'mcp_client', None) is None):
        return
    from core.handle.educationHandle import _rpc, _current, bounded_card
    previous_task = getattr(conn, 'recognition_hint_task', None)
    if previous_task is not None and not previous_task.done():
        previous_task.cancel()
    generation = getattr(conn, 'education_generation', 0)
    input_generation = getattr(conn, 'audio_input_generation', 0)
    previous_card = getattr(conn, 'last_education_card', None)
    mode = getattr(conn, 'education_mode', {})

    def current():
        return (_current(conn, generation)
                and getattr(conn, 'audio_input_generation', 0) == input_generation
                and getattr(conn, 'last_education_card', None) is previous_card
                and getattr(conn, 'education_mode', {}) == mode)

    hint = bounded_card({'id': 'clarify-' + uuid.uuid4().hex,
                         'title': '请再说一次', 'pages': [text], 'autoCloseMs': 20000})
    if not current() or not await _rpc(conn, 'self.education.show_card',
                                     {'card': json.dumps(hint, ensure_ascii=False)}):
        return
    # Keep the original course/dictionary/reading state and restore only the
    # still-current card. A new response or disconnect cancels this authority.
    if not current():
        return
    if (not previous_card or mode.get('kind') not in {'dictionary', 'lesson', 'story'}
            or previous_card.get('reading')):
        return hint

    async def restore():
        try:
            await asyncio.sleep(20)
            if current():
                await _rpc(conn, 'self.education.show_card',
                           {'card': json.dumps(previous_card, ensure_ascii=False)})
        except asyncio.CancelledError:
            raise
        except Exception:
            conn.logger.bind(tag=__name__).warning('Clarification card restore did not complete')

    conn.recognition_hint_task = asyncio.create_task(restore())
    return hint
