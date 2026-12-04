import json
from types import SimpleNamespace
import pytest
from core.utils.learning_trace import LearningTrace

MAC='30:ed:a0:2b:76:d0'
CAPTURE='a'*32
def arm(path, **updates):
    body={'capture_id':CAPTURE,'device_id':MAC,'armed_at':999.,'expires_at':1100.,'max_events':2}
    body.update(updates);(path/'arm.json').write_text(json.dumps(body),encoding='utf-8')
def conn(**updates):
    body=dict(device_id=MAC,read_config_from_api=True,need_bind=False)
    body.update(updates);return SimpleNamespace(**body)

@pytest.mark.asyncio
async def test_disabled_trace_never_touches_disk(tmp_path,monkeypatch):
    probe=LearningTrace();monkeypatch.setattr(probe,'_write',lambda *a:pytest.fail('disabled probe wrote'))
    await probe.record(conn(),'名字怎么写','AUDIO',{},'HANDLED')
    assert not list(tmp_path.iterdir())

@pytest.mark.asyncio
async def test_only_armed_authenticated_device_and_unexpired_window_are_recorded(tmp_path):
    arm(tmp_path);probe=LearningTrace(tmp_path,lambda:1000.)
    for c in [conn(need_bind=True),conn(read_config_from_api=False),conn(device_id='00:00:00:00:00:00')]:
        await probe.record(c,'日月明','AUDIO',{},'HANDLED')
    assert not (tmp_path/(CAPTURE+'.jsonl')).exists()
    arm(tmp_path,expires_at=999.5)
    await probe.record(conn(),'日月明','AUDIO',{},'HANDLED')
    assert not (tmp_path/(CAPTURE+'.jsonl')).exists()

@pytest.mark.asyncio
async def test_raw_and_resolved_text_stay_distinct_and_capture_has_a_hard_limit(tmp_path):
    arm(tmp_path);probe=LearningTrace(tmp_path,lambda:1000.)
    result={'inputText':'明字的读写（当前查字）','mode':{'kind':'dictionary','query':'明'},'card':{'title':'明','medians':[[]]*8}}
    for _ in range(4):await probe.record(conn(),'名字怎么写','AUDIO',{'kind':'dictionary','query':'明'},'HANDLED',result,True)
    lines=(tmp_path/(CAPTURE+'.jsonl')).read_text(encoding='utf-8').splitlines()
    assert len(lines)==2
    event=json.loads(lines[0]);assert event['asrText']=='名字怎么写' and event['resolvedQuery']=='明'
    assert event['strokes']==8 and event['displayed'] and event['source']=='AUDIO'

@pytest.mark.asyncio
async def test_trace_masks_credentials_and_diagnostic_io_errors_never_break_chat(tmp_path):
    arm(tmp_path);probe=LearningTrace(tmp_path,lambda:1000.)
    await probe.record(conn(),'Bearer abcdef sk-'+'a'*32,'AUDIO',{},'UNHANDLED')
    raw=(tmp_path/(CAPTURE+'.jsonl')).read_text(encoding='utf-8')
    assert 'abcdef' not in raw and 'sk-' not in raw
    (tmp_path/'arm.json').write_text('bad json',encoding='utf-8')
    await probe.record(conn(),'名字怎么写','AUDIO',{},'UNHANDLED')


@pytest.mark.asyncio
async def test_optional_playback_readback_is_private_bounded_and_redacted(tmp_path):
    arm(tmp_path); probe = LearningTrace(tmp_path, lambda: 1000.)
    await probe.record(conn(), '停一下', 'AUDIO', {}, 'PLAYBACK_ACOUSTIC', {'playbackAcoustic': {
        'status': 'ACOUSTIC_STOP', 'primaryText': 'x' * 200,
        'reviewText': 'Bearer secret sk-' + 'a' * 32, 'pcm': 'private audio'}})
    event = json.loads((tmp_path/(CAPTURE+'.jsonl')).read_text(encoding='utf-8'))
    assert len(event['playbackAcoustic']['primaryText']) == 120
    assert event['playbackAcoustic']['reviewText'] == '[REDACTED] [REDACTED]'
    assert set(event['playbackAcoustic']) == {'status', 'primaryText', 'reviewText'}


@pytest.mark.asyncio
async def test_armed_english_diagnostics_are_bounded_and_do_not_store_arbitrary_provider_fields(tmp_path):
    arm(tmp_path);probe=LearningTrace(tmp_path,lambda:1000.)
    await probe.record(conn(),'看。','AUDIO',{},'ENGLISH_ACOUSTIC',{'englishAcoustic':{
        'scope':'short','status':'CANDIDATE','word':'cat','confidence':.86,'pcm':'private raw audio'}})
    event=json.loads((tmp_path/(CAPTURE+'.jsonl')).read_text(encoding='utf-8'))
    assert event['englishAcoustic']=={'scope':'short','status':'CANDIDATE','word':'cat','confidence':.86}
    assert 'private raw audio' not in str(event)


@pytest.mark.asyncio
async def test_card_identity_is_distinct_from_speech_and_previous_rpc_success_is_not_reused(tmp_path):
    arm(tmp_path);probe=LearningTrace(tmp_path,lambda:1000.)
    c=conn(education_rpc_status='CONFIRMED')
    result={'mode':{'query':'dog'},'card':{'id':'dog-card','word':'dog','language':'en','englishMode':'phonics'}}
    await probe.record(c,'狗的单词怎么说','AUDIO',{},'HANDLED',result,True)
    await probe.record(c,'未处理的请求','AUDIO',{},'UNHANDLED',{})
    shown,unhandled=[json.loads(row) for row in (tmp_path/(CAPTURE+'.jsonl')).read_text(encoding='utf-8').splitlines()]
    assert shown['asrText']=='狗的单词怎么说' and shown['cardWord']=='dog'
    assert shown['cardMode']=='phonics' and shown['cardId']=='dog-card' and shown['rpc']=='CONFIRMED'
    assert unhandled['rpc']=='' and not unhandled['displayed']
