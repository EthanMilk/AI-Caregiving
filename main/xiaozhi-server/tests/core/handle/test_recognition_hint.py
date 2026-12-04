import asyncio
import json
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.handle.recognitionHint import show_learning_hint


@pytest.mark.asyncio
@pytest.mark.parametrize('changed', ['none', 'input', 'education', 'card', 'closed'])
async def test_visible_hint_preserves_progress_and_never_restores_over_new_work(monkeypatch, changed):
    from core.handle import educationHandle as edu, sendAudioHandle as audio
    card = {'id': 'original', 'title': '原题', 'pages': ['当前题目']}
    mode = {'kind': 'lesson', 'runId': 'run', 'stepIndex': 2}
    c = SimpleNamespace(read_config_from_api=True, need_bind=False, mcp_client=object(),
        education_generation=1, audio_input_generation=1, last_education_card=card,
        education_mode=mode, stop_event=threading.Event(), logger=MagicMock())
    display = AsyncMock()
    calls = AsyncMock(return_value=True)
    monkeypatch.setattr(audio, 'send_display_message', display)
    monkeypatch.setattr(edu, '_rpc', calls)
    entered, release = asyncio.Event(), asyncio.Event()

    async def delay(seconds):
        assert seconds == 20
        entered.set()
        await release.wait()

    monkeypatch.setattr('core.handle.recognitionHint.asyncio.sleep', delay)
    await show_learning_hint(c, '没听清要查的字词，请再说一次。')
    await entered.wait()
    hint = json.loads(calls.await_args_list[0].args[2]['card'])
    assert hint['title'] == '请再说一次' and hint['autoCloseMs'] == 20000
    assert c.education_mode is mode and mode['stepIndex'] == 2
    assert c.last_education_card is card
    if changed == 'input': c.audio_input_generation += 1
    if changed == 'education': c.education_generation += 1
    if changed == 'card': c.last_education_card = {'id': 'new'}
    if changed == 'closed': c.stop_event.set()
    release.set()
    await c.recognition_hint_task
    assert calls.await_count == (2 if changed == 'none' else 1)
    if changed == 'none':
        assert json.loads(calls.await_args.args[2]['card']) == card


@pytest.mark.asyncio
@pytest.mark.parametrize('accepted', [True, False])
async def test_no_original_card_or_failed_display_has_no_restore_job(monkeypatch, accepted):
    from core.handle import educationHandle as edu, sendAudioHandle as audio
    c = SimpleNamespace(read_config_from_api=True, need_bind=False, mcp_client=object(),
        education_mode={}, websocket=SimpleNamespace(send=AsyncMock()), session_id='test')
    monkeypatch.setattr(audio, 'send_display_message', AsyncMock())
    monkeypatch.setattr(edu, '_rpc', AsyncMock(return_value=accepted))
    await show_learning_hint(c, '请再说一次')
    assert not hasattr(c, 'recognition_hint_task')
    assert c.education_mode == {}
