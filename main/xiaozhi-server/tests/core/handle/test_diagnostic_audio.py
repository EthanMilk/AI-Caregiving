import asyncio
import json
from types import SimpleNamespace
import wave
import pytest
from core.utils.diagnostic_audio import DiagnosticAudio

MAC='30:ed:a0:2b:76:d0'
KEY='b'*32
def setup(tmp_path, **changes):
    folder=tmp_path/'acoustic-input';folder.mkdir(exist_ok=True)
    body={'capture_id':KEY,'device_id':MAC,'armed_at':999.,'expires_at':1030.,'sample_ms':1000,'synthetic_input_test':True}
    body.update(changes);(folder/'arm.json').write_text(json.dumps(body),encoding='utf-8')
    return folder
def connection(**changes):
    return SimpleNamespace(**(dict(device_id=MAC,read_config_from_api=True,need_bind=False)|changes))


@pytest.mark.asyncio
async def test_queued_recording_ending_before_the_arm_is_not_saved_or_counted(tmp_path):
    folder=setup(tmp_path,capture_final_asr=True,max_final_captures=2)
    probe=DiagnosticAudio(tmp_path,lambda:1000)
    await probe.capture_utterance(connection(),b'\x01\x00'*16000,
        {'clock':'SERVER_RECEIVED_PCM_ENDPOINT','startedAt':997.,'endedAt':998.,'durationMs':1000.})
    assert not list(folder.glob('*.wav')) and not probe.utterances_consumed


@pytest.mark.asyncio
async def test_saved_complete_recording_retains_endpoint_time_not_decoder_start(tmp_path):
    folder=setup(tmp_path,capture_final_asr=True,max_final_captures=2)
    probe=DiagnosticAudio(tmp_path,lambda:1005)
    window={'clock':'SERVER_RECEIVED_PCM_ENDPOINT','startedAt':999.,'endedAt':1000.,'durationMs':1000.}
    pcm=b'\x01\x00'*16000
    await probe.capture_utterance(connection(),pcm,window)
    metadata=json.loads((folder/(KEY+'-asr.json')).read_text('utf8'))
    assert metadata['captureWindow']==window and metadata['ended_at']==1005
    with wave.open(str(folder/(KEY+'-asr.wav')),'rb') as audio:
        assert audio.readframes(audio.getnframes())==pcm

@pytest.mark.asyncio
async def test_default_and_unarmed_sessions_never_retain_pcm(tmp_path):
    for probe in [DiagnosticAudio(),DiagnosticAudio(tmp_path,lambda:1000)]:
        probe.observe(connection(),b'\0'*8192)
        assert probe.active is None and not probe.pending
    assert not list(tmp_path.iterdir())

@pytest.mark.asyncio
@pytest.mark.parametrize('changes',[{'synthetic_input_test':False},{'expires_at':1100.},{'expires_at':999.5},{'sample_ms':6001},{'capture_id':'../escape'}])
async def test_capture_requires_explicit_bounded_operator_control(tmp_path,changes):
    folder=setup(tmp_path,**changes);probe=DiagnosticAudio(tmp_path,lambda:1000)
    probe.observe(connection(),b'\0'*8192)
    assert probe.active is None and not list(folder.glob('*.wav'))

@pytest.mark.asyncio
async def test_other_or_unbound_devices_cannot_enter_capture(tmp_path):
    setup(tmp_path);probe=DiagnosticAudio(tmp_path,lambda:1000)
    for conn in [connection(device_id='00:00:00:00:00:00'),connection(need_bind=True),connection(read_config_from_api=False)]:
        probe.observe(conn,b'\0'*8192)
    assert probe.active is None

@pytest.mark.asyncio
async def test_one_capture_has_hard_pcm_and_writer_task_limits(tmp_path):
    folder=setup(tmp_path);probe=DiagnosticAudio(tmp_path,lambda:1000)
    for _ in range(100):probe.observe(connection(),b'\1\0'*4096)
    assert len(probe.pending)==1 and probe.active is None
    await asyncio.gather(*probe.pending);await asyncio.sleep(0)
    assert not probe.pending
    with wave.open(str(folder/(KEY+'.wav')),'rb') as f:
        assert (f.getframerate(),f.getnchannels(),f.getsampwidth(),f.getnframes())==(16000,1,2,16000)
    probe.observe(connection(),b'\0'*8192)
    assert not probe.pending and probe.active is None


@pytest.mark.asyncio
async def test_final_utterance_tap_requires_its_own_opt_in_and_saves_exact_pcm_once(tmp_path):
    folder=setup(tmp_path);probe=DiagnosticAudio(tmp_path,lambda:1000)
    pcm=b'\x10\x01'*24000
    await probe.capture_utterance(connection(),pcm)
    assert not list(folder.glob('*.wav'))
    setup(tmp_path,capture_final_asr=True)
    # Raw-stream collection may already be complete; the ASR file has a distinct suffix.
    probe.consumed.append(KEY)
    await probe.capture_utterance(connection(),pcm)
    await probe.capture_utterance(connection(),b'\0'*len(pcm))
    with wave.open(str(folder/(KEY+'-asr.wav')),'rb') as f:
        assert f.getframerate()==16000 and f.readframes(f.getnframes())==pcm
    assert len(list(folder.glob('*.wav')))==1


@pytest.mark.asyncio
@pytest.mark.parametrize('change',[
    {'expires_at':999.5},{'expires_at':1060.},{'synthetic_input_test':False},
    {'device_id':'00:00:00:00:00:00'},{'capture_id':'../invalid'},
    {'armed_at':float('nan')},
])
async def test_final_utterance_cannot_escape_expiry_identity_or_explicit_test_control(tmp_path,change):
    folder=setup(tmp_path,capture_final_asr=True,**change)
    probe=DiagnosticAudio(tmp_path,lambda:1000)
    await probe.capture_utterance(connection(),b'\0'*32000)
    assert not list(folder.glob('*.wav'))


@pytest.mark.asyncio
async def test_final_utterance_is_not_truncated_and_unbound_sessions_are_excluded(tmp_path):
    folder=setup(tmp_path,capture_final_asr=True);probe=DiagnosticAudio(tmp_path,lambda:1000)
    for pcm in [b'\0'*192002,b'\0'*5758,b'\0'*32001]:
        await probe.capture_utterance(connection(),pcm)
    for conn in [connection(need_bind=True),connection(read_config_from_api=False)]:
        await probe.capture_utterance(conn,b'\0'*32000)
    assert not list(folder.glob('*.wav'))


@pytest.mark.asyncio
async def test_multiple_endpoints_are_explicit_bounded_and_timestamped(tmp_path):
    folder=setup(tmp_path,capture_final_asr=True,max_final_captures=4)
    probe=DiagnosticAudio(tmp_path,lambda:1000)
    await asyncio.gather(*(probe.capture_utterance(connection(),bytes([i,0])*16000) for i in range(8)))
    files=list(folder.glob('*.wav'))
    assert len(files)==4
    for path in files:
        meta=json.loads(path.with_suffix('.json').read_text())
        assert meta['ended_at']==1000 and meta['duration_ms']==1000 and meta['complete_pcm']
    assert {json.loads(p.read_text())['sequence'] for p in folder.glob('*-asr*.json')}=={1,2,3,4}


@pytest.mark.asyncio
@pytest.mark.parametrize('maximum',[0,5,True,'4',float('nan')])
async def test_invalid_endpoint_count_cannot_expand_diagnostic_capture(tmp_path,maximum):
    folder=setup(tmp_path,capture_final_asr=True,max_final_captures=maximum)
    probe=DiagnosticAudio(tmp_path,lambda:1000)
    await probe.capture_utterance(connection(),b'\0'*32000)
    assert not list(folder.glob('*.wav'))


@pytest.mark.asyncio
async def test_long_complete_utterance_needs_explicit_bounded_duration_and_is_never_clipped(tmp_path):
    folder=setup(tmp_path,capture_final_asr=True,max_final_captures=4)
    probe=DiagnosticAudio(tmp_path,lambda:1000)
    pcm=b'\x10\x01'*240000
    await probe.capture_utterance(connection(),pcm)
    assert not list(folder.glob('*.wav'))
    setup(tmp_path,capture_final_asr=True,max_final_captures=4,max_final_sample_ms=15000)
    await probe.capture_utterance(connection(),pcm+b'\0\0')
    assert not list(folder.glob('*.wav'))
    await probe.capture_utterance(connection(),pcm)
    with wave.open(str(folder/(KEY+'-asr.wav')),'rb') as f:
        assert f.readframes(f.getnframes())==pcm


@pytest.mark.asyncio
@pytest.mark.parametrize('duration',[True,'15000',0,15001,float('nan')])
async def test_invalid_complete_utterance_duration_is_rejected(tmp_path,duration):
    folder=setup(tmp_path,capture_final_asr=True,max_final_sample_ms=duration)
    probe=DiagnosticAudio(tmp_path,lambda:1000)
    await probe.capture_utterance(connection(),b'\0'*32000)
    assert not list(folder.glob('*.wav'))
