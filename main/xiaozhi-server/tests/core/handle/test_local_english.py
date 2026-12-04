import asyncio
from pathlib import Path
import subprocess
import threading
import wave

import pytest
from core.utils import local_english as voice


def clip(path):
    with wave.open(str(path),'wb') as sound:
        sound.setnchannels(1);sound.setsampwidth(2);sound.setframerate(16000)
        sound.writeframes(b'\0'*16000)


@pytest.mark.asyncio
async def test_english_word_audio_is_bounded_cached_and_has_no_extra_model_dependency(tmp_path,monkeypatch):
    monkeypatch.setattr(voice,'_WINDOWS',True);monkeypatch.setattr(voice.tempfile,'gettempdir',lambda:str(tmp_path))
    calls=[]
    def render(word,path):
        calls.append(word);clip(path);return 'en-US'
    monkeypatch.setattr(voice,'_render',render)
    first,locale=await voice.word_audio('banana');second,_=await voice.word_audio('banana')
    assert locale=='en-US' and first==second and calls==['banana']
    assert Path(first).is_relative_to(tmp_path) and voice._valid_wave(Path(first))
    assert not list(tmp_path.rglob('building-*.wav'))


@pytest.mark.asyncio
@pytest.mark.parametrize('word',['../outside','DOG','cat;shutdown','a'*17,None])
async def test_word_audio_rejects_non_words_before_starting_a_process(word,monkeypatch):
    monkeypatch.setattr(voice,'_WINDOWS',True)
    monkeypatch.setattr(voice,'_render',lambda *args:pytest.fail('unsafe word started speech'))
    assert await voice.word_audio(word)==(None,'')


@pytest.mark.asyncio
async def test_busy_and_non_windows_hosts_fall_back_without_queuing_a_speech_process(tmp_path,monkeypatch):
    monkeypatch.setattr(voice,'_WINDOWS',True);monkeypatch.setattr(voice.tempfile,'gettempdir',lambda:str(tmp_path))
    monkeypatch.setattr(voice,'_render',lambda *args:pytest.fail('unexpected process'))
    voice._slot.acquire()
    try:assert await voice.word_audio('rabbit')==(None,'')
    finally:voice._slot.release()
    monkeypatch.setattr(voice,'_WINDOWS',False)
    assert await voice.word_audio('rabbit')==(None,'')


@pytest.mark.asyncio
async def test_speech_failure_releases_the_slot_and_removes_partial_files(tmp_path,monkeypatch):
    monkeypatch.setattr(voice,'_WINDOWS',True);monkeypatch.setattr(voice.tempfile,'gettempdir',lambda:str(tmp_path))
    def fail(*args):raise subprocess.TimeoutExpired('fixture',5)
    monkeypatch.setattr(voice,'_render',fail)
    assert await voice.word_audio('rabbit')==(None,'')
    assert voice._slot.acquire(blocking=False);voice._slot.release()
    assert not list(tmp_path.rglob('building-*.wav'))


@pytest.mark.asyncio
async def test_speech_generation_yields_the_event_loop_and_finishes_on_a_worker(tmp_path,monkeypatch):
    monkeypatch.setattr(voice,'_WINDOWS',True);monkeypatch.setattr(voice.tempfile,'gettempdir',lambda:str(tmp_path))
    entered=threading.Event();release=threading.Event()
    def render(word,path):
        entered.set();assert release.wait(5);clip(path);return 'en-GB'
    monkeypatch.setattr(voice,'_render',render)
    task=asyncio.create_task(voice.word_audio('rabbit'))
    await asyncio.to_thread(entered.wait,5)
    assert entered.is_set() and not task.done()
    release.set();path,locale=await task
    assert path and locale=='en-GB'
