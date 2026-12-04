import base64
import copy
import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import wave

import pytest

from core.utils import education_audio
from core.utils.education_audio import cache_demo, EnglishAudioText
from core.utils.speech_input import capture_playback, playback_echo, remember_playback
from core.handle.sendAudioHandle import send_tts_message


def demo():
    stream = io.BytesIO()
    with wave.open(stream, 'wb') as sound:
        sound.setnchannels(1); sound.setsampwidth(2); sound.setframerate(16000)
        sound.writeframes(b'\0' * 32000)
    cue = {'word':'cat','kind':'word','durationMs':1000,
           'steps':[{'phase':'blend','index':0,'startMs':0,'endMs':1000}]}
    return {'mime':'audio/wav','data':base64.b64encode(stream.getvalue()).decode(),'cue':cue}


def test_shared_demo_requires_matching_word_timing_and_valid_pcm(tmp_path, monkeypatch):
    monkeypatch.setattr(education_audio.tempfile, 'gettempdir', lambda: str(tmp_path))
    value = demo(); path, cue = cache_demo(value, 'cat', 'word')
    assert Path(path).is_file() and cue['locale']=='en-GB'
    assert cache_demo(value, 'dog', 'word')==(None,None)
    for change in [{'durationMs':1}, {'steps':[{'phase':'spell','index':99,'startMs':0,'endMs':1000}]},
                   {'steps':[{'phase':'blend','index':0,'startMs':-1,'endMs':1000}]}, {'kind':'execute'}]:
        invalid = copy.deepcopy(value);invalid['cue'].update(change)
        assert cache_demo(invalid, 'cat', 'word')==(None,None)
    value['data'] = 'not base64';assert cache_demo(value, 'cat', 'word')==(None,None)


def test_full_cache_never_removes_an_audio_file_that_can_still_be_queued(tmp_path, monkeypatch):
    monkeypatch.setattr(education_audio.tempfile,'gettempdir',lambda:str(tmp_path))
    paths=[];value=demo();original=base64.b64decode(value['data'])
    for index in range(64):
        value['data']=base64.b64encode(original[:-2]+index.to_bytes(2,'little')).decode()
        path,_=cache_demo(value,'cat','word');assert path;paths.append(Path(path))
    value['data']=base64.b64encode(original[:-2]+b'\xff\x01').decode()
    assert cache_demo(value,'cat','word')==(None,None)
    assert all(path.exists() for path in paths)
    os.utime(paths[0],(1,1))
    path,_=cache_demo(value,'cat','word')
    assert path and not paths[0].exists() and len(list(Path(path).parent.glob('*.wav')))==64


def test_every_prepared_demo_manifest_matches_the_actual_wave_and_step_order():
    root = Path(__file__).resolve().parents[3] / 'config/assets/education'
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    for name, metadata in manifest['files'].items():
        raw = (root / (name+'.wav')).read_bytes()
        assert hashlib.sha256(raw).hexdigest()==metadata['sha256']
        with wave.open(io.BytesIO(raw), 'rb') as sound:
            assert round(sound.getnframes()*1000/sound.getframerate())==metadata['durationMs']
        if name.startswith(('spell-', 'phonics-')):
            kind,word=name.split('-',1)
            cue=education_audio.valid_cue({**metadata,'word':word,'kind':kind})
            assert cue is not None and cue['steps'][0]['startMs']==0
            assert cue['steps'][-1]['endMs']==cue['durationMs']


def test_demo_echo_is_blocked_during_playback_but_confirmed_follow_read_is_not():
    conn=SimpleNamespace(interruption_mode='asr',client_is_speaking=True,sentence_id='english',
        education_mode={'kind':'dictionary','query':'cat'},education_playback_word='cat',
        education_playback_sentence='english',playback_stopped_at=100)
    remember_playback(conn, 'Please say cat.', at=99)
    during=capture_playback(conn, at=100.1)
    assert playback_echo(during, 'cat', at=100.1)
    conn.client_is_speaking=False
    assert playback_echo(capture_playback(conn, at=100.1), 'cat', at=100.1)
    conn.device_listening_after_sentence='english'
    after=capture_playback(conn, at=100.1)
    assert not playback_echo(after, 'cat', at=100.1)
    assert playback_echo(during, 'cat', at=100.1)  # Never update a past recording's reference.
    conn.sentence_id='new-story'
    assert capture_playback(conn).learning_repeat_word==''


def test_unreliable_transcription_of_our_english_clip_cannot_start_a_lookup_loop():
    conn=SimpleNamespace(interruption_mode='asr',client_is_speaking=True,sentence_id='word',
        education_playback_sentence='word',education_playback_word='book')
    reference=capture_playback(conn)
    assert playback_echo(reference,{'content':'Fug.','englishUncertain':True})
    assert playback_echo(reference,{'content':'去','englishCandidate':{'word':'book','confidence':.9}})
    assert not playback_echo(reference,{'content':'停一下','source':'LOCAL_STOP'})
    assert not playback_echo(reference,{'content':'把音量调高一点'})


@pytest.mark.asyncio
@pytest.mark.parametrize('mqtt',[False,True])
async def test_english_segment_metadata_keeps_sentence_identity_and_transport_semantics(mqtt):
    cue={**demo()['cue'],'cardId':'card-cat'}
    conn=SimpleNamespace(sentence_id='current',session_id='test',config={},
        conn_from_mqtt_gateway=mqtt,websocket=SimpleNamespace(send=AsyncMock()))
    text=EnglishAudioText('cat',cue)
    await send_tts_message(conn,'sentence_start',text,sentence_id='old')
    conn.websocket.send.assert_not_called()
    await send_tts_message(conn,'sentence_start',text,sentence_id='current')
    sent=json.loads(conn.websocket.send.call_args.args[0])
    assert sent['education']['cardId']=='card-cat' and sent['text']=='cat'
    assert conn.education_playback_sentence=='current'
