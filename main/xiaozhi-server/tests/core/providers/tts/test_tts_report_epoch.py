import asyncio
import queue
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from core.providers.tts.base import TTSProviderBase, _SpeechQueue
from core.providers.tts.dto.dto import SentenceType


def test_old_dequeued_audio_cannot_pollute_new_reply_reports_or_output_quota():
    stopped=threading.Event()
    class Inbox(queue.Queue):
        def get(self, **kwargs):
            if self.empty():stopped.set();raise queue.Empty()
            return queue.Queue.get(self,block=False)
    inbox=Inbox()
    for item in [(SentenceType.FIRST,None,'旧故事','old'),
                 (SentenceType.MIDDLE,b'old-opus',None,'old'),
                 (SentenceType.FIRST,None,'新回复','new'),
                 (SentenceType.MIDDLE,b'new-opus',None,'new'),
                 (SentenceType.LAST,[],None,'new')]:inbox.put(item)
    conn=SimpleNamespace(stop_event=stopped,client_abort=False,sentence_id='new',max_output_size=100,
                         headers={'device-id':'test'},loop=None)
    tts=SimpleNamespace(conn=conn,tts_audio_queue=inbox,report_on_last=False)
    def complete(coroutine, loop):coroutine.close();return SimpleNamespace(result=lambda:None)
    with patch('core.providers.tts.base.asyncio.run_coroutine_threadsafe',side_effect=complete), \
         patch('core.providers.tts.base.enqueue_tts_report') as report, \
         patch('core.providers.tts.base.add_device_output') as quota:
        TTSProviderBase._audio_play_priority_thread(tts)
    assert [(call.args[1],call.args[2]) for call in report.call_args_list]==[('新回复',[b'new-opus'])]
    quota.assert_called_once_with('test',len('新回复'))
@pytest.mark.asyncio
async def test_full_audio_queue_never_blocks_event_loop_or_drops_existing_packets():
    connection = SimpleNamespace(sentence_id="current", client_abort=False, stop_event=asyncio.Event())
    provider = SimpleNamespace(conn=connection, _speech_queue_overflow=Mock())
    audio_queue = _SpeechQueue(provider, 1, audio=True)
    item = (None, b"original", None, "current")
    audio_queue.put(item)
    audio_queue.put((None, b"overflow", None, "current"))
    with pytest.raises(queue.Full):
        audio_queue.put_nowait(item)
    assert audio_queue.get_nowait() == item
    provider._speech_queue_overflow.assert_called_once_with(connection, "current")

