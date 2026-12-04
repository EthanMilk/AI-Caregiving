"""A full recording volume must not disable recognition that uses no files."""
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from core.providers.asr.base import ASRProviderBase


class Recognizer(ASRProviderBase):
    def __init__(self, *, file_input=False, temporary=False, retain=False):
        self.file_input=file_input
        self.temporary=temporary
        self.delete_audio_file=not retain
        self.output_dir='unavailable-recording-volume'
        self.calls=[]

    def requires_file(self):
        return self.file_input

    def prefers_temp_file(self):
        return self.temporary

    async def speech_to_text(self, frames, session_id, artifacts=None):
        self.calls.append((frames,session_id,artifacts))
        return {'content':'完整转写','language':'zh'},None


@pytest.mark.asyncio
@pytest.mark.parametrize('error',[False,True])
async def test_memory_recognition_has_no_dependency_on_free_space_or_directory(monkeypatch,error):
    backend=Recognizer()
    del backend.output_dir
    usage=Mock(side_effect=OSError('unavailable volume')) if error else Mock(return_value=SimpleNamespace(free=0))
    monkeypatch.setattr('core.providers.asr.base.shutil.disk_usage',usage)
    backend.save_audio_to_file=Mock(side_effect=AssertionError('memory recognition wrote a file'))
    backend.build_temp_file=Mock(side_effect=AssertionError('memory recognition wrote a file'))
    frames=[b'\x01\x00'*16000,b'\x02\x00'*8000]
    result,path=await backend.speech_to_text_wrapper(frames,'session')
    assert result['content']=='完整转写' and path is None
    assert len(backend.calls)==1
    assert backend.calls[0][0] is frames
    artifacts=backend.calls[0][2]
    assert artifacts.pcm_bytes==b''.join(frames)
    assert artifacts.file_path is None and artifacts.temp_path is None
    usage.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('options',[{'file_input':True},{'retain':True}])
async def test_required_output_file_still_fails_before_decoding_on_full_volume(monkeypatch,options):
    backend=Recognizer(**options)
    usage=Mock(return_value=SimpleNamespace(free=0))
    monkeypatch.setattr('core.providers.asr.base.shutil.disk_usage',usage)
    backend.save_audio_to_file=Mock(side_effect=AssertionError('write attempted on full volume'))
    assert await backend.speech_to_text_wrapper([bytes(32000)],'session')==(None,None)
    assert not backend.calls
    usage.assert_called_once_with(backend.output_dir)


@pytest.mark.asyncio
async def test_temporary_file_checks_actual_temporary_volume(monkeypatch,tmp_path):
    backend=Recognizer(file_input=True,temporary=True)
    monkeypatch.setattr('core.providers.asr.base.tempfile.gettempdir',lambda:str(tmp_path))
    usage=Mock(side_effect=lambda directory:SimpleNamespace(free=999999 if directory==str(tmp_path) else 0))
    monkeypatch.setattr('core.providers.asr.base.shutil.disk_usage',usage)
    audio=tmp_path/'temporary.wav'
    def build(pcm):
        audio.write_bytes(pcm)
        return str(audio)
    backend.build_temp_file=build
    result,path=await backend.speech_to_text_wrapper([bytes(32000)],'session')
    assert result['content']=='完整转写' and path is None
    assert backend.calls[0][2].temp_path==str(audio)
    assert not audio.exists()
    usage.assert_called_once_with(str(tmp_path))


@pytest.mark.asyncio
async def test_temporary_plus_retention_checks_both_required_volumes(monkeypatch,tmp_path):
    backend=Recognizer(file_input=True,temporary=True,retain=True)
    monkeypatch.setattr('core.providers.asr.base.tempfile.gettempdir',lambda:str(tmp_path))
    usage=Mock(side_effect=lambda directory:SimpleNamespace(free=999999 if directory==str(tmp_path) else 0))
    monkeypatch.setattr('core.providers.asr.base.shutil.disk_usage',usage)
    backend.build_temp_file=Mock(side_effect=AssertionError('partial preparation should not start'))
    assert await backend.speech_to_text_wrapper([bytes(32000)],'session')==(None,None)
    assert not backend.calls
    assert backend.output_dir in [call.args[0] for call in usage.call_args_list]
