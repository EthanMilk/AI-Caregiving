from types import SimpleNamespace
import pytest
from core.providers.asr.fun_local import ASRProvider
from core.utils.learning_event_review import mistagged_learning_control
from core.utils.speech_input import capture_playback
from core.utils.speech_decision import decide_input


def context(kind='lesson',speaking=False,query=''):
    return capture_playback(SimpleNamespace(client_is_speaking=speaking,
        education_mode={'kind':kind,'query':query,'asrLanguage':'zh','answerMinChars':4},interruption_mode='asr'))


@pytest.mark.parametrize('event',['Cough','Breath','Noise','Sneeze'])
def test_recorded_next_question_text_is_eligible_for_independent_event_review(event):
    original={'content':'下一题。','event':event,'language':'zh'}
    assert mistagged_learning_control(original,context())
    assert not mistagged_learning_control(original,context(speaking=True))
    assert not mistagged_learning_control(original,context(kind=''))


@pytest.mark.parametrize('text,event',[
    ('下一题','BGM'),('下一题','Music'),('下一题','Singing'),('下一题','Laughter'),
    ('不要下一题','Cough'),('下一题是什么意思','Cough'),('“下一题”','Cough'),
    ('咳咳','Cough'),('我','Cough'),('把音量调到一百','Cough')])
def test_music_boundaries_fragments_and_hardware_requests_keep_their_existing_filter(text,event):
    assert not mistagged_learning_control({'content':text,'event':event},context())


@pytest.mark.parametrize('query,text',[('apple','听拼写'),('apple','听拼读'),('今','听拼音')])
def test_complete_dictionary_controls_keep_their_frozen_context(query,text):
    assert mistagged_learning_control({'content':text,'event':'Cough'},context('dictionary',query=query))


@pytest.mark.asyncio
@pytest.mark.parametrize('second,third,status,confirmed',[
    ('下一题。','下一题','SPEECH',True),('下一题','下一集','SPEECH',False),
    ('下一题','不要下一题','SPEECH',False),('下一题','下一题','BUSY',False)])
async def test_only_two_matching_whole_audio_readers_may_change_event_not_words(second,third,status,confirmed):
    provider=object.__new__(ASRProvider);provider.language='zh'
    one=lambda _:None;two=lambda _:None
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=one))
    provider._chinese_learning=SimpleNamespace(read_speech=two)
    pcm=bytes(133120);calls=[]
    async def read(operation,audio,timeout):
        assert audio is pcm and timeout==2.5;calls.append(operation)
        return {'status':'SPEECH' if operation is one else status,'text':second if operation is one else third}
    provider._optional_native=read
    original={'content':'下一题。','language':'zh','event':'Cough'}
    result=await provider._review_mistagged_learning_control(pcm,original,context())
    assert calls==[one,two] and original['event']=='Cough'
    assert result['content']==original['content']
    assert result['event']==('Speech' if confirmed else 'Cough')
    assert decide_input(result,context(),'zh').action==('ACCEPT' if confirmed else 'IGNORE')
    assert result['_learningAcousticDiagnostic']['unprompted']


@pytest.mark.asyncio
async def test_missing_independent_reader_does_not_override_cough_tag():
    provider=object.__new__(ASRProvider)
    result=await provider._review_mistagged_learning_control(bytes(133120),{'content':'下一题','event':'Cough'},context())
    assert result['event']=='Cough' and decide_input(result,context()).action=='IGNORE'
