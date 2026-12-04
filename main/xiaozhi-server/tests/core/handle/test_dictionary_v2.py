import asyncio
import base64
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
import wave

import pytest
from core.handle import educationHandle as edu
from core.utils.education_audio import valid_cue, cache_demo, resume_demo
from core.utils.learning_intents import learning_candidate
from core.utils.education_words import valid_word


def test_pinyin_cue_cannot_claim_a_different_tone_or_locale():
    cue={'word':'ming2','kind':'pinyin','durationMs':700,'steps':[{'phase':'blend','index':0,'startMs':0,'endMs':700}]}
    assert valid_cue(cue)['locale']=='zh-CN'
    assert valid_cue(cue,'ming4','pinyin') is None
    assert valid_cue({**cue,'word':'ming0'}) is None
    assert valid_cue({**cue,'kind':'word'}) is None


@pytest.mark.parametrize('word', ['a.m.', 'p.m.', '3d printer', 'résumé'])
def test_extended_words_accept_whole_word_audio_only(word):
    cue = {'word': word, 'kind': 'word', 'locale': 'en-GB', 'durationMs': 500,
           'steps': [{'phase': 'blend', 'index': 0, 'startMs': 0, 'endMs': 500}]}
    assert valid_cue(cue, word, 'word')['word'] == word
    assert valid_cue({**cue, 'kind': 'spell'}) is None


def test_shared_intents_do_not_steal_names_or_hardware_but_accept_natural_learning():
    for text in ('教我写明字','我想查明字怎么写','请用英语读香蕉','下一个字','看拼音图','继续拼写'):
        assert learning_candidate(text),text
    for text in ('我的名字怎么写','不要查字','把音量调到六十','我今天很难过'):
        assert not learning_candidate(text),text
    for word in ("can't",'mother-in-law','ice cream','internationalization'):
        assert valid_word(word)
    for word in ('../../cat','a--b','x'*33,'cat;reboot'):
        assert not valid_word(word)


@pytest.mark.asyncio
@pytest.mark.parametrize('word',['internationalization',"can't",'mother-in-law'])
async def test_cold_session_can_route_supported_long_or_joined_words_to_the_dictionary(monkeypatch,word):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={},
        device_id='test-device',config={},logger=MagicMock())
    request=AsyncMock(return_value={'handled':True,'reply':'请看词典图示',
        'mode':{'kind':'dictionary','query':word}})
    monkeypatch.setattr(edu,'_request',request)
    policy=await edu.prepare_education_turn(c,word)
    assert policy and policy['educationReply']
    assert request.call_args.args[2]['text']==word


def test_display_thumbnail_has_a_fixed_size_and_integrity_check():
    raw=bytes(n%256 for n in range(6272)); checksum=2166136261
    for value in raw:checksum=((checksum^value)*16777619)&0xffffffff
    card={'id':'test','title':'banana','pages':['香蕉'],'word':'banana','visualKind':'english',
          'illustrationData':base64.b64encode(raw).decode(),'illustrationHash':format(checksum,'08x'),
          'phonemes':['b','ə','nɑː','nə'],'graphemePositions':[[0],[1,2],[3,4,5]]}
    bounded=edu.bounded_card(card)
    assert bounded['illustrationData']==card['illustrationData'] and bounded['visualKind']=='english'
    assert edu.bounded_card({**card,'illustrationHash':'00000000'})=={}
    assert edu.bounded_card({**card,'graphemePositions':[[60]]})=={}
    assert len(json.dumps(bounded,ensure_ascii=False).encode())<=16384


def test_resume_uses_a_real_letter_boundary_and_keeps_original_letter_indices(tmp_path,monkeypatch):
    import core.utils.education_audio as audio
    monkeypatch.setattr(audio.tempfile,'gettempdir',lambda:str(tmp_path))
    stream=io.BytesIO()
    with wave.open(stream,'wb') as sound:
        sound.setnchannels(1);sound.setsampwidth(2);sound.setframerate(16000)
        sound.writeframes(b'\x01\x00'*6400+b'\x02\x00'*9600)
    cue={'word':'cat','kind':'spell','durationMs':1000,'steps':[
        {'phase':'spell','index':0,'startMs':0,'endMs':400},
        {'phase':'spell','index':1,'startMs':400,'endMs':700},
        {'phase':'blend','index':0,'startMs':700,'endMs':1000}]}
    path,valid=cache_demo({'mime':'audio/wav','data':base64.b64encode(stream.getvalue()).decode(),'cue':cue},'cat','spell')
    continued,timeline=resume_demo(path,valid,550)
    assert continued and timeline['durationMs']==600
    assert timeline['steps'][0]=={'phase':'spell','index':1,'startMs':0,'endMs':300}
    with wave.open(continued,'rb') as sound:assert sound.readframes(1)==b'\x02\x00'
    assert resume_demo(path,valid,1000)==(None,None)
    assert resume_demo(path,valid,None)==(None,None)


@pytest.mark.asyncio
async def test_structured_render_ack_requires_the_same_card_and_actual_visual():
    c=SimpleNamespace(mcp_client=SimpleNamespace(is_ready=AsyncMock(return_value=True),
        get_next_id=AsyncMock(return_value=1),cleanup_call_result=AsyncMock()),websocket=SimpleNamespace())
    async def register(request_id,future):
        c.future=future
    c.mcp_client.register_call_result_future=register
    async def send(message):
        c.future.set_result({'content':[{'type':'text','text':json.dumps({'accepted':True,'cardId':c.reply_id,'visualKind':'english'})}]})
    c.websocket.send=send
    c.reply_id='old'
    assert not await edu._rpc(c,'self.education.show_card',{'card':'{"id":"new"}'})
    assert c.education_display_receipt=={}
    c.reply_id='new'
    assert await edu._rpc(c,'self.education.show_card',{'card':'{"id":"new"}'})
    assert c.education_display_receipt['visualKind']=='english'


@pytest.mark.asyncio
@pytest.mark.parametrize('next_id,ready,expected', [('new',True,True),('other',True,False),('new',False,False)])
async def test_queued_lcd_frame_must_be_presented_before_show_is_confirmed(next_id,ready,expected,monkeypatch):
    # The shared suite replaces sleep with a no-op. These are real deadline
    # assertions, so use the event loop timer without changing production time.
    async def wall_sleep(delay):
        loop=asyncio.get_running_loop();future=loop.create_future()
        timer=loop.call_later(delay,future.set_result,None)
        try:await future
        finally:timer.cancel()
    monkeypatch.setattr(edu.asyncio,'sleep',wall_sleep)
    ids=iter(range(1,20))
    c=SimpleNamespace(mcp_client=SimpleNamespace(is_ready=AsyncMock(return_value=True),
        get_next_id=AsyncMock(side_effect=lambda:next(ids)),cleanup_call_result=AsyncMock()),websocket=SimpleNamespace())
    pending={};calls=[]
    async def register(request_id,future):pending[request_id]=future
    c.mcp_client.register_call_result_future=register
    async def send(message):
        payload=json.loads(message)['payload'];name=payload['params']['name'];calls.append(name)
        shown=name=='self.education.show_card'
        receipt={'accepted':True,'cardId':'new' if shown else next_id,'visualKind':'stroke',
                 'lcdReady':False if shown else ready,'renderRevision':7,'presentedRevision':6 if shown else 7,
                 'lcdFlushCount':123}
        pending[payload['id']].set_result({'content':[{'type':'text','text':json.dumps(receipt)}]})
    c.websocket.send=send
    result=await edu._rpc(c,'self.education.show_card',{'card':'{"id":"new"}'},
                          _deadline=asyncio.get_running_loop().time()+.12)
    assert result is expected
    assert calls[0]=='self.education.show_card' and 'self.education.get_card_status' in calls
    if expected:
        assert c.education_rpc_status=='CONFIRMED'
        assert c.education_display_receipt['lcdReady'] is True
    elif next_id=='other':assert c.education_rpc_status=='DEVICE_REJECTED'
    else:assert c.education_rpc_status=='RENDER_TIMEOUT'


def test_pinyin_demo_echo_is_limited_to_the_just_played_character():
    from core.utils.speech_input import capture_playback,playback_echo
    c=SimpleNamespace(interruption_mode='asr',client_is_speaking=True,sentence_id='pinyin',
        education_mode={'kind':'dictionary','query':'明'},education_playback_word='ming2',
        education_playback_kind='pinyin',education_pinyin_character='明',
        education_playback_sentence='pinyin',playback_stopped_at=100)
    before=capture_playback(c,at=100.1)
    assert playback_echo(before,'明',at=100.1)
    assert not playback_echo(before,'停一下',at=100.1)
    c.education_pinyin_character='停'
    assert not playback_echo(capture_playback(c,at=100.1),'停',at=100.1)
    c.client_is_speaking=False;c.device_listening_after_sentence='pinyin'
    assert not playback_echo(capture_playback(c,at=100.1),'明',at=100.1)


@pytest.mark.asyncio
async def test_invalid_new_card_clears_the_old_word_instead_of_leaving_a_wrong_picture(monkeypatch):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={},
        device_id='30:ed:a0:2b:76:d0',config={},logger=MagicMock(),
        last_education_card={'id':'old-cat','word':'cat'})
    result={'handled':True,'reply':'请看香蕉图','mode':{'kind':'dictionary','query':'banana'},
        'card':{'id':'new-banana','title':'banana','word':'banana','pages':['香蕉'],
                'illustrationData':'invalid','illustrationHash':'00000000'}}
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value=result))
    rpc=AsyncMock(return_value=True);monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(c,'查单词banana')
    assert c.last_education_card is None
    rpc.assert_awaited_once_with(c,'self.education.clear_card',{})
    assert '图示暂时无法显示' in policy['forcedReply'] and '请看香蕉图' not in policy['forcedReply']


@pytest.mark.asyncio
async def test_old_clear_cannot_send_after_a_new_card_replaces_it():
    c=SimpleNamespace(education_generation=1,education_display_receipt={})
    async def ready():
        c.education_generation=2
        c.education_display_receipt={'cardId':'new-card'}
        return True
    c.mcp_client=SimpleNamespace(is_ready=ready,get_next_id=AsyncMock(return_value=7),
        register_call_result_future=AsyncMock(),cleanup_call_result=AsyncMock())
    c.websocket=SimpleNamespace(send=AsyncMock(side_effect=RuntimeError('must not send stale clear')))
    assert not await edu._rpc(c,'self.education.clear_card',{})
    c.websocket.send.assert_not_awaited()
    assert c.education_display_receipt=={'cardId':'new-card'}


@pytest.mark.asyncio
async def test_old_rpc_failure_cannot_overwrite_new_card_status():
    c=SimpleNamespace(education_generation=1)
    c.mcp_client=SimpleNamespace(is_ready=AsyncMock(return_value=True),get_next_id=AsyncMock(return_value=9),
        register_call_result_future=AsyncMock(),cleanup_call_result=AsyncMock())
    async def send(_):
        c.education_generation=2;c.education_rpc_status='CONFIRMED'
        raise asyncio.TimeoutError()
    c.websocket=SimpleNamespace(send=send)
    assert not await edu._rpc(c,'self.education.clear_card',{})
    assert c.education_rpc_status=='CONFIRMED'
    c.mcp_client.cleanup_call_result.assert_awaited_once_with(9)


@pytest.mark.asyncio
@pytest.mark.parametrize('status',['BUSY','RETRYABLE_ERROR'])
async def test_temporary_phonics_failure_does_not_claim_the_groups_are_missing(monkeypatch,status):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={},
        device_id='test-device',config={},logger=MagicMock())
    async def request(_,endpoint,body):
        if endpoint=='pronunciation':return {'available':False,'status':status}
        return {'handled':True,'reply':'听拼读','mode':{'kind':'dictionary','query':'ship'},
                'pronunciation':{'word':'ship','kind':'phonics'}}
    monkeypatch.setattr(edu,'_request',request)
    monkeypatch.setattr(edu,'pronunciation_file',lambda *args:None)
    reply=await edu.prepare_education_turn(c,'听拼读')
    assert '没有编排' not in reply['forcedReply']
    assert '重试' in reply['forcedReply']


@pytest.mark.asyncio
@pytest.mark.parametrize('status',[None,[],{}])
async def test_malformed_audio_failure_keeps_the_retryable_dictionary_route(monkeypatch,status):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={},
        device_id='test-device',config={},logger=MagicMock())
    async def request(_,endpoint,body):
        if endpoint=='pronunciation':return {'available':False,'status':status}
        return {'handled':True,'reply':'听拼读','mode':{'kind':'dictionary','query':'ship'},
                'pronunciation':{'word':'ship','kind':'phonics'}}
    monkeypatch.setattr(edu,'_request',request)
    monkeypatch.setattr(edu,'pronunciation_file',lambda *args:None)
    policy=await edu.prepare_education_turn(c,'听拼读')
    assert '分组拼读示范音' in policy['forcedReply'] and '重试' in policy['forcedReply']


@pytest.mark.asyncio
@pytest.mark.parametrize('interrupt',[False,True])
async def test_slow_display_receipt_does_not_block_the_whole_lesson_reply(monkeypatch,interrupt):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={},
        device_id='test-device',config={},logger=MagicMock())
    completed=asyncio.Event()
    async def request(_,endpoint,body):
        if endpoint=='displayed':
            try:
                if interrupt:c.education_generation+=1
                await asyncio.Event().wait()
            finally:completed.set()
        return {'handled':True,'reply':'请说一个包含明的词语',
            'mode':{'kind':'lesson'},'card':{'id':'lesson-card','runId':'run-test','stepIndex':0,'pages':['当前题目']}}
    monkeypatch.setattr(edu,'_request',request)
    monkeypatch.setattr(edu,'_rpc',AsyncMock(return_value=True))
    monkeypatch.setattr(edu,'DISPLAY_ACK_TIMEOUT_SECONDS',0.02,raising=False)
    policy=await asyncio.wait_for(edu.prepare_education_turn(c,'开始学习'),timeout=0.5)
    assert completed.is_set()
    if interrupt:assert policy['superseded'] and policy['silent']
    else:assert policy['forcedReply']=='请说一个包含明的词语'


@pytest.mark.asyncio
@pytest.mark.parametrize('clear_confirmed',[True,False])
async def test_failed_dictionary_request_cannot_leave_a_previous_word_as_current(monkeypatch,clear_confirmed):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={'kind':'dictionary','query':'cat'},
        last_education_card={'id':'old-cat','word':'cat'},device_id='test-device',config={},logger=MagicMock())
    monkeypatch.setattr(edu,'_request',AsyncMock(side_effect=ValueError('offline')))
    rpc=AsyncMock(return_value=clear_confirmed);monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(c,'查单词dog')
    rpc.assert_awaited_once_with(c,'self.education.clear_card',{})
    assert c.last_education_card is None and policy['record'] is False
    if not clear_confirmed:assert '未确认' in policy['forcedReply']


@pytest.mark.asyncio
async def test_failed_lookup_cleanup_cannot_erase_the_newer_card(monkeypatch):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={'kind':'dictionary','query':'cat'},
        last_education_card={'id':'old-cat'},device_id='test-device',config={},logger=MagicMock())
    monkeypatch.setattr(edu,'_request',AsyncMock(side_effect=ValueError('offline')))
    async def replace(*args):
        c.education_generation+=1;c.last_education_card={'id':'new-ship'};return True
    monkeypatch.setattr(edu,'_rpc',replace)
    policy=await edu.prepare_education_turn(c,'查单词dog')
    assert policy['superseded'] and c.last_education_card['id']=='new-ship'


@pytest.mark.asyncio
async def test_failed_lesson_request_keeps_the_current_question_and_progress(monkeypatch):
    c=SimpleNamespace(read_config_from_api=True,need_bind=False,education_mode={'kind':'lesson','runId':'run-a'},
        last_education_card={'id':'current-question'},device_id='test-device',config={},logger=MagicMock())
    monkeypatch.setattr(edu,'_request',AsyncMock(side_effect=ValueError('offline')))
    rpc=AsyncMock();monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(c,'我的答案是明天')
    rpc.assert_not_awaited()
    assert c.last_education_card['id']=='current-question' and c.education_mode['runId']=='run-a'
    assert policy['protected'] and policy['record'] is False
