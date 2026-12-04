import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import threading
import tracemalloc

import pytest
from core.utils.asr_preview import probe_asr_preview, ready_preview
from core.utils.audio_input import detach_utterance
from core.utils.speech_input import remember_playback


def connection(text="现在的音量是多少。", playing=False):
    return SimpleNamespace(asr=SimpleNamespace(recognize_preview=AsyncMock(return_value={"content":text,"event":"Speech"})),
        client_listen_mode="realtime",client_have_voice=True,client_voice_stop=False,last_is_voice=False,
        client_is_speaking=playing,interruption_mode="asr",vad_silence_samples=5632,
        asr_audio=[b"\1\0"*16000],audio_input_generation=1,asr_utterance_generation=2,
        stop_event=threading.Event(),session_id="session",sentence_id="story",logger=MagicMock())


@pytest.mark.asyncio
async def test_pending_short_stop_owns_shared_model_before_broader_preview():
    from core.utils.fast_stop import probe_short_stop
    conn = connection(playing=True)
    conn.client_abort = False
    entered, release = asyncio.Event(), asyncio.Event()
    async def short(*_):
        entered.set()
        await release.wait()  # The auxiliary decoder has not returned yet.
        conn.asr.recognize_preview.assert_not_awaited()
        return {'content': '停止播报。', 'event': 'Speech', 'language': 'zh'}
    conn.asr.recognize_stop_probe = AsyncMock(side_effect=short)
    original = list(conn.asr_audio)
    with patch('core.utils.fast_stop.handleAbortMessage', new_callable=AsyncMock) as abort:
        probe_short_stop(conn, False)
        probe_asr_preview(conn, False)
        await asyncio.wait_for(entered.wait(), 1)
        assert conn.asr_preview.task is None
        release.set()
        await conn.short_stop_probe.task
        abort.assert_awaited_once_with(conn)
    assert conn.asr_audio == original and not conn.client_voice_stop


@pytest.mark.asyncio
async def test_failed_short_stop_defers_without_consuming_broader_preview_attempt():
    from core.utils.fast_stop import probe_short_stop
    conn = connection(playing=True)
    conn.client_abort = False
    conn.asr.recognize_stop_probe = AsyncMock(return_value=None)
    probe_short_stop(conn, False)
    probe_asr_preview(conn, False)
    assert conn.asr_preview.attempts == 0 and conn.asr_preview.task is None
    await conn.short_stop_probe.task
    probe_asr_preview(conn, False)
    await conn.asr_preview.task
    conn.asr.recognize_preview.assert_awaited_once()
    assert ready_preview(conn)['content'] == '现在的音量是多少。'


@pytest.mark.asyncio
async def test_preview_never_publishes_or_ends_a_partial_pause_and_reuses_only_stable_result():
    conn=connection(playing=True);probe_asr_preview(conn,False);await conn.asr_preview.task
    assert ready_preview(conn)["content"]=="现在的音量是多少。"
    assert not conn.client_voice_stop
    for _ in range(20):probe_asr_preview(conn,False)
    assert conn.asr.recognize_preview.await_count==1
    probe_asr_preview(conn,True)
    assert ready_preview(conn) is None
    assert conn.asr_audio  # A pause does not submit or erase the whole sentence.
    probe_asr_preview(conn,False);await conn.asr_preview.task
    assert detach_utterance(conn,conn.asr_audio).preview["content"]=="现在的音量是多少。"


@pytest.mark.asyncio
async def test_independent_standby_preview_never_executes_or_ends_a_partial_sentence():
    conn=connection('待机',True)
    conn.asr.recognize_preview.return_value={'content':'待机','event':'Speech','source':'LOCAL_STANDBY'}
    with patch('core.handle.abortHandle.handleAbortMessage',new_callable=AsyncMock) as abort:
        probe_asr_preview(conn,False)
        await conn.asr_preview.task
        abort.assert_not_awaited()
    assert ready_preview(conn)['source']=='LOCAL_STANDBY'
    assert not conn.client_voice_stop
    probe_asr_preview(conn,True)  # "待机是什么意思" can continue before endpointing.
    assert ready_preview(conn) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("change",["voice","capture","utterance"])
async def test_old_preview_cannot_replace_new_speech_or_abort_it(change):
    conn=connection("停一下。",True);entered=asyncio.Event();release=asyncio.Event()
    async def recognize(*_):entered.set();await release.wait();return {"content":"停一下。"}
    conn.asr.recognize_preview.side_effect=recognize
    with patch("core.handle.abortHandle.handleAbortMessage",new_callable=AsyncMock) as abort:
        probe_asr_preview(conn,False);await entered.wait()
        if change=="voice":probe_asr_preview(conn,True)
        elif change=="capture":conn.audio_input_generation+=1
        else:conn.asr_utterance_generation+=1
        release.set();await conn.asr_preview.task
        abort.assert_not_awaited();assert ready_preview(conn) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("text,stop",[("停一下。",True),("停一下，现在音量是多少？",True),
    ("不要停下来。",False),("他对朋友说停一下。",False),("听一下。",True),("顶一下",True),("一个。",False)])
async def test_explicit_stop_or_contextual_pause_aborts_before_final_endpoint(text,stop):
    conn=connection(text,True)
    with patch("core.handle.abortHandle.handleAbortMessage",new_callable=AsyncMock) as abort:
        probe_asr_preview(conn,False);await conn.asr_preview.task
        assert abort.await_count==int(stop)
    assert not conn.client_voice_stop


@pytest.mark.asyncio
async def test_story_echo_and_partial_long_suffix_are_not_saved_as_whole_user_input():
    conn=connection("小兔子说停一下。",True);remember_playback(conn,"小兔子说停一下。")
    with patch("core.handle.abortHandle.handleAbortMessage",new_callable=AsyncMock) as abort:
        probe_asr_preview(conn,False);await conn.asr_preview.task;abort.assert_not_awaited()
    conn=connection("停一下。",True);conn.asr_audio*=20
    with patch("core.handle.abortHandle.handleAbortMessage",new_callable=AsyncMock):
        probe_asr_preview(conn,False);await conn.asr_preview.task
    assert len(conn.asr.recognize_preview.call_args.args[0])==160000
    assert ready_preview(conn) is None


@pytest.mark.asyncio
async def test_long_capture_preview_only_copies_its_bounded_suffix():
    conn=connection('停一下。',True)
    conn.asr_audio=[b'\1\0'*8000]*400
    tracemalloc.start()
    try:
        probe_asr_preview(conn,False)
        _,peak=tracemalloc.get_traced_memory()
        await conn.asr_preview.task
    finally:
        tracemalloc.stop()
    assert peak<600000
    assert len(conn.asr.recognize_preview.call_args.args[0])==160000
    assert ready_preview(conn) is None
