import asyncio
from types import SimpleNamespace
import pytest
from core.utils.lesson_control_review import agreed_lesson_control,reviewable_lesson_control,lesson_control_action
from core.providers.asr.fun_local import ASRProvider

PCM=b'\x00\x02\x00\xfe'*16000
def reads(a,b=None):return [{'status':'SPEECH','text':a},{'status':'SPEECH','text':a if b is None else b}]
def context(**kw):return SimpleNamespace(learning_kind='lesson',client_is_speaking=False,dictionary_query='',**kw)

@pytest.mark.parametrize('text,action',[('下一题','next'),('请帮我下一题吧。','next'),('请继续上课','next'),('请帮我们继续学习吧','resume'),('开始今天的课','start'),('讲简单点','simple'),('请帮我讲简单一点吧','simple'),('请帮我简单。','simple'),('讲简单一些','simple'),('重新回答','revise'),('开始复习','review'),('继续复习','reviewResume'),('请帮我继续今天的复习吧','reviewResume'),('接着复习','reviewResume')])
def test_existing_and_natural_course_controls(text,action):assert lesson_control_action(text)==action


@pytest.mark.parametrize('text',['不要继续复习','继续复习吗','他说“继续复习”','我的答案是继续复习'])
def test_review_resume_agreement_never_erases_a_boundary(text):
    assert lesson_control_action(text) is None
    result=agreed_lesson_control(text,reads('继续复习'),PCM)
    assert result is None or result['status']!='CONFIRMED'

@pytest.mark.parametrize('first,heard',[('下一集','下一题'),('请帮我们下一集吧。','请帮我下一题吧。'),('下题','下一题'),('。','下一题')])
def test_only_two_unprompted_whole_reads_can_supply_a_near_control(first,heard):
    result=agreed_lesson_control(first,reads(heard),PCM)
    assert result=={'status':'CONFIRMED','text':heard}

@pytest.mark.parametrize('first',['不要下一题','别下一题','我不想下一题','下一题吗','他说“下一题”','只下一题','下一题才行','我的答案是我','我的答案是三','16','明天我要去上课'])
def test_never_erase_boundaries_or_turn_answers_and_narrative_into_commands(first):
    result=agreed_lesson_control(first,reads('下一题'),PCM)
    assert result is None or result['status']!='CONFIRMED'

def test_disagreement_busy_and_silence_never_advance():
    assert agreed_lesson_control('下一集',reads('下一题','重新回答'),PCM)=={'status':'UNRESOLVED'}
    assert agreed_lesson_control('下一集',[{'status':'BUSY'},reads('下一题')[0]],PCM)=={'status':'UNRESOLVED'}
    assert agreed_lesson_control('下一集',[{'status':'BUSY'},{'status':'UNAVAILABLE'}],PCM)=={'status':'UNRESOLVED'}
    assert agreed_lesson_control('。',reads('下一题'),bytes(len(PCM))) is None
    assert agreed_lesson_control('。',reads('下一题'),b'\x00\x02'*32000) is None
    assert agreed_lesson_control('下一题',reads('重新回答'),PCM)=={'status':'CONFLICT'}
    assert agreed_lesson_control('下一题',reads('请下一题'),PCM)=={'status':'AGREED'}
    assert agreed_lesson_control('下一题',reads('不要下一题','下一题'),PCM)=={'status':'UNRESOLVED'}
    assert agreed_lesson_control('请帮我们下一集吧',reads('请帮我们下一期吧','请帮我下一集吧'),PCM)=={'status':'UNRESOLVED'}
    assert agreed_lesson_control('简单',reads('简单'),PCM) is None
    assert agreed_lesson_control('下一项是四十',reads('下一项是四十'),PCM) is None


@pytest.mark.asyncio
async def test_unclear_lesson_command_asks_for_course_repetition_without_submitting_an_answer(monkeypatch):
    import threading
    from unittest.mock import AsyncMock,MagicMock
    from core.providers.asr.base import ASRProviderBase
    from core.providers.asr import base
    from core.utils.audio_input import AudioInputUtterance
    from core.utils.diagnostic_audio import diagnostic_audio
    from core.handle import recognitionHint
    class Recognizer(ASRProviderBase):
        async def speech_to_text(self,*args,**kwargs):return '',None
    recognizer=Recognizer()
    recognizer.speech_to_text_wrapper=AsyncMock(return_value=({'content':'下一集','event':'Speech','_learningControlUnclear':True},None))
    mode={'kind':'lesson','runId':'retained-run','stepIndex':2,'asrLanguage':'zh'}
    conn=SimpleNamespace(audio_input_generation=4,recognition_generation=0,voiceprint_provider=None,
        monitor_protected=False,session_id='synthetic',sentence_id='previous',client_is_speaking=False,
        client_abort=False,stop_event=threading.Event(),logger=MagicMock(),diagnostics=MagicMock(),
        interruption_mode='vad',education_mode=mode)
    utterance=AudioInputUtterance([PCM],generation=4)
    hint=AsyncMock();chat=AsyncMock();report=MagicMock()
    monkeypatch.setattr(recognitionHint,'show_learning_hint',hint)
    monkeypatch.setattr(base,'startToChat',chat);monkeypatch.setattr(base,'enqueue_asr_report',report)
    monkeypatch.setattr(base.learning_trace,'record',AsyncMock())
    monkeypatch.setattr(diagnostic_audio,'capture_utterance',AsyncMock())
    await recognizer.handle_voice_stop(conn,utterance)
    hint.assert_awaited_once()
    text=hint.await_args.args[1]
    assert '课程指令' in text and '继续上课' in text and '简单一点' in text and '读音' not in text
    assert conn.education_mode is mode and mode['stepIndex']==2
    chat.assert_not_awaited();report.assert_not_called()

def test_only_current_non_overlay_lesson_is_reviewable():
    p={'content':'下一集','event':'Speech'}
    assert reviewable_lesson_control(p,context())
    for mode in [SimpleNamespace(learning_kind='read',client_is_speaking=False),SimpleNamespace(learning_kind='lesson',client_is_speaking=True),SimpleNamespace(learning_kind='lesson',client_is_speaking=False,dictionary_query='明')]:
        assert not reviewable_lesson_control(p,mode)
    for text in ['我的答案是三','16','不要下一题','下一题吗','cat']:
        assert not reviewable_lesson_control({'content':text,'event':'Speech'},context())

@pytest.mark.asyncio
async def test_provider_passes_identical_pcm_to_two_existing_readers_without_prompts():
    provider=object.__new__(ASRProvider)
    first=lambda pcm:None;second=lambda pcm:None
    provider._english_lookup=SimpleNamespace(verifier=SimpleNamespace(read_speech=first))
    provider._chinese_learning=SimpleNamespace(read_speech=second)
    called=[]
    async def decode(operation,pcm,timeout):
        assert pcm is PCM and timeout==2.5
        called.append(operation);return {'status':'SPEECH','text':'下一题'}
    provider._optional_native=decode
    original={'content':'下一集','event':'Speech'}
    result=await provider._review_lesson_control(PCM,original,context())
    assert called==[first,second] and original['content']=='下一集'
    assert result['content']=='下一题' and result['source']=='UNPROMPTED_LESSON_CONTROL_CONSENSUS'
    assert result['_learningAcousticDiagnostic']['completeOriginalPcm'] is True

@pytest.mark.asyncio
async def test_unavailable_review_retains_original_answer_and_no_dict_overlay_reads():
    provider=object.__new__(ASRProvider)
    async def unavailable(pcm):return [{'status':'UNAVAILABLE'}]
    provider._unprompted_learning_reads=unavailable
    original={'content':'下一集','event':'Speech'}
    result=await provider._review_lesson_control(PCM,original,context())
    assert result['content']==original['content'] and result['_learningControlUnclear'] is True
    async def forbidden(*a):pytest.fail('An answer must never go to command repair')
    provider._unprompted_learning_reads=forbidden
    answer={'content':'我的答案是我','event':'Speech'}
    assert await provider._review_lesson_control(PCM,answer,context()) is answer
