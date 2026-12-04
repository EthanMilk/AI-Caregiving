import asyncio
import json
import io
import wave
import threading
from pathlib import Path
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from core.handle import educationHandle as edu
from core.handle import receiveAudioHandle as receive, petHandle as pet


@pytest.fixture(autouse=True)
def no_operating_system_speech_in_unit_tests(monkeypatch):
    monkeypatch.setattr(edu.local_english,'word_audio',AsyncMock(return_value=(None,'')))


def test_unprepared_word_can_spell_letters_without_inventing_phonics(tmp_path, monkeypatch):
    monkeypatch.setattr(edu.tempfile, 'gettempdir', lambda: str(tmp_path))
    path = edu.pronunciation_file('astronomy', 'spell')
    assert path and Path(path).is_relative_to(tmp_path)
    with wave.open(path, 'rb') as sound:
        assert (sound.getnchannels(), sound.getsampwidth()) == (1, 2)
        assert 2 < sound.getnframes() / sound.getframerate() < 10
    assert edu.pronunciation_file('astronomy', 'spell') == path
    assert edu.pronunciation_file('astronomy', 'phonics') is None
    assert edu.pronunciation_file('../secret', 'spell') is None


def test_every_letter_has_a_local_letter_name_and_spelling_clip():
    for letter in 'abcdefghijklmnopqrstuvwxyz':
        word = edu.pronunciation_file(letter, 'word')
        spelling = edu.pronunciation_file(letter, 'spell')
        assert word and spelling
        for path in (word, spelling):
            with wave.open(path, 'rb') as clip:
                assert clip.getnchannels() == 1 and clip.getsampwidth() == 2
                assert .1 < clip.getnframes() / clip.getframerate() < 5


@pytest.mark.parametrize('foods', [[], [{'id': 'unknown', 'quantity': 1}],
    [{'id': ['apple'], 'quantity': 1}], [{'id': 'apple', 'quantity': True}],
    [{'id': 'apple', 'quantity': -1}], [{'id': 'apple', 'quantity': 1000000}],
    [{'id': 'apple', 'quantity': 1.5}], [{'id': 'apple', 'quantity': 1}] * 2])
def test_food_cards_reject_unbounded_counts_unknown_ids_and_duplicates(foods):
    assert edu.bounded_card({'foods': foods}) == {}


def test_food_cards_forward_only_ids_and_counts_not_remote_images_or_actions():
    value = edu.bounded_card({'foods': [{'id': 'apple', 'quantity': 0,
        'image': 'https://untrusted.test/image', 'action': 'erase'}], 'pages': ['fallback']})
    assert value['foods'] == [{'id': 'apple', 'quantity': 0}]
    assert value['pages'] == ['fallback']


@pytest.mark.asyncio
async def test_public_dictionary_audio_uses_bounded_validated_private_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(edu.tempfile, 'gettempdir', lambda: str(tmp_path))
    raw = (edu.ASSET_ROOT / 'letter-w.wav').read_bytes()
    class Response:
        status_code = 200
        headers = {'content-type': 'audio/wav'}
        async def aiter_bytes(self, **kwargs):
            yield raw
    class Client:
        def __init__(self, **kwargs):
            assert kwargs['follow_redirects'] is False and kwargs['trust_env'] is False
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        @asynccontextmanager
        async def stream(self, method, url):
            yield Response()
    monkeypatch.setattr(edu.httpx, 'AsyncClient', Client)
    url = 'https://api.dictionaryapi.dev/media/pronunciations/en/test.wav'
    path = await edu.online_pronunciation_file(url)
    assert path and Path(path).is_relative_to(tmp_path)
    assert Path(path).read_bytes() == raw
    assert await edu.online_pronunciation_file(url) == path
    assert await edu.online_pronunciation_file('http://127.0.0.1/secret.wav') is None
    assert await edu.online_pronunciation_file('https://evilwikimedia.org/secret.wav') is None
    assert await edu.online_pronunciation_file('https://api.dictionaryapi.dev/test.exe') is None


def long_word_audio():
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as sound:
        sound.setnchannels(1); sound.setsampwidth(2); sound.setframerate(8000)
        sound.writeframes(b'\0' * (11 * 8000 * 2))
    return buffer.getvalue()


@pytest.mark.asyncio
@pytest.mark.parametrize('code,mime,payload',[(302,'audio/wav',b'RIFF'),(200,'text/html',b'RIFF'),(200,'audio/wav',b'x'*524289),(200,'audio/wav',b'not audio'),(200,'audio/wav',b'RIFFbad'),(200,'audio/wav',long_word_audio())],ids=['redirect','wrong-type','oversized','not-audio','invalid-wave','too-long'])
async def test_dictionary_audio_rejects_redirects_wrong_content_and_oversized_data(tmp_path, monkeypatch, code, mime, payload):
    monkeypatch.setattr(edu.tempfile, 'gettempdir', lambda: str(tmp_path))
    class Response:
        status_code = code
        headers = {'content-type': mime}
        async def aiter_bytes(self, **kwargs): yield payload
    class Client:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        @asynccontextmanager
        async def stream(self, *args): yield Response()
    monkeypatch.setattr(edu.httpx, 'AsyncClient', Client)
    assert await edu.online_pronunciation_file('https://api.dictionaryapi.dev/test.wav') is None
    assert not list(tmp_path.rglob('word-*.wav'))


def conn(**updates):
    values=dict(read_config_from_api=True,need_bind=False,education_mode={},device_id='30:ed:a0:2b:76:d0',
                config={'manager-api':{'url':'http://127.0.0.1:8004/xiaozhi','secret':'test-only'}},logger=MagicMock())
    values.update(updates);return SimpleNamespace(**values)


@pytest.mark.asyncio
@pytest.mark.parametrize('approval,notice', [
    ({'allowed':False,'reply':'这次内容暂时无法核对，请稍后再试。'},'这次内容暂时无法核对，请稍后再试。'),
    ({'allowed':False,'reply':'这部分内容不适合现在的互动。'},'这部分内容不适合现在的互动。'),
    ({'allowed':False},'这段内容不在当前设置的范围内，可以换一本书或换个安全的例子。'),
    ({'allowed':False,'reply':None},'这段内容不在当前设置的范围内，可以换一本书或换个安全的例子。'),
])
async def test_learning_review_outage_is_not_reported_as_forbidden_content(monkeypatch,approval,notice):
    from core.utils import child_safety
    mode={'kind':'lesson','runId':'retained-run','stepIndex':1}
    c=conn(education_mode=mode,last_education_card={'id':'previous-card'})
    request=AsyncMock(return_value={'handled':True,'reply':'正常课程讲解','mode':mode,
        'card':{'id':'new-card','title':'当前题目','text':'讲解'}})
    rpc=AsyncMock();trace=AsyncMock()
    monkeypatch.setattr(edu,'_request',request);monkeypatch.setattr(edu,'_rpc',rpc)
    monkeypatch.setattr(child_safety,'review',AsyncMock(return_value=approval))
    monkeypatch.setattr(edu.learning_trace,'record',trace)
    policy=await edu.prepare_education_turn(c,'讲简单一点','AUDIO')
    assert policy['forcedReply']==notice and not policy['record']
    assert c.education_mode is mode and c.last_education_card is None
    rpc.assert_awaited_once_with(c,'self.education.clear_card',{})
    request.assert_awaited_once()
    assert trace.call_args.args[4]=='CONTENT_REVIEW_DENIED'


@pytest.mark.asyncio
async def test_late_review_failure_cannot_reply_after_learning_context_changes(monkeypatch):
    from core.utils import child_safety
    c=conn(education_mode={'kind':'lesson','runId':'previous-run'})
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value={'handled':True,'reply':'讲解','mode':c.education_mode}))
    monkeypatch.setattr(edu,'_rpc',AsyncMock())
    monkeypatch.setattr(child_safety,'review',AsyncMock(return_value={'allowed':False,'reply':'暂时无法核对'}))
    async def context_changed(*args):c.education_generation+=1
    monkeypatch.setattr(edu.learning_trace,'record',AsyncMock(side_effect=context_changed))
    policy=await edu.prepare_education_turn(c,'讲简单一点','AUDIO')
    assert policy['superseded'] and 'forcedReply' not in policy


@pytest.mark.asyncio
async def test_revoked_reading_text_cannot_become_later_game_knowledge(monkeypatch):
    from core.utils import child_safety
    c=conn(pet_settings={'bound':True,'childId':'adult-test','version':'v'})
    request=AsyncMock(return_value={'handled':True,'reply':'这是一段尚未显示的私有阅读原文',
        'mode':{'kind':'read','bookId':'withdrawn'},'readingAccess':{'bookId':'withdrawn'}})
    monkeypatch.setattr(edu,'_request',request)
    monkeypatch.setattr(edu,'_reading_request',AsyncMock(return_value={'allowed':False}))
    monkeypatch.setattr(edu,'_rpc',AsyncMock())
    monkeypatch.setattr(child_safety,'review',AsyncMock(return_value={'allowed':True}))
    policy=await edu.prepare_education_turn(c,'继续阅读','AUDIO')
    assert policy['forcedReply']=='这本书已不在当前书架上。'
    assert child_safety.knowledge_reference(c)=='' and child_safety.context(c)==[]


@pytest.mark.asyncio
@pytest.mark.parametrize('kind',['book-confirm','library','read','dictionary','lesson','story'])
async def test_stop_after_playback_does_not_become_a_book_title_or_saved_answer(monkeypatch,kind):
    mode={'kind':kind}
    card={'id':'current-page'}
    c=conn(education_mode=mode,last_education_card=card,client_is_speaking=False)
    request=AsyncMock();rpc=AsyncMock()
    monkeypatch.setattr(edu,'_request',request);monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(c,'停止播报。','AUDIO')
    assert policy['silent'] and policy['preservePlayback'] and not policy['record']
    assert c.education_mode is mode and c.last_education_card is card
    request.assert_not_awaited();rpc.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['不要停止播报','停止播报是什么意思','我的答案是停止播报'])
async def test_learning_pause_does_not_swallow_negation_questions_or_explicit_answers(monkeypatch,text):
    c=conn(education_mode={'kind':'lesson','runId':'current'})
    request=AsyncMock(return_value={'handled':True,'mode':c.education_mode,'reply':'正常回答'})
    monkeypatch.setattr(edu,'_request',request)
    policy=await edu.prepare_education_turn(c,text,'AUDIO')
    request.assert_awaited_once()
    assert not policy.get('silent') and policy['forcedReply']=='正常回答'


@pytest.mark.asyncio
@pytest.mark.parametrize('kind', ['read','dictionary'])
async def test_unhandled_microphone_turn_keeps_confirmed_page_and_access_watch(monkeypatch,kind):
    mode={'kind':kind,'bookId':'paper-boat'}
    card={'id':'confirmed-page','title':'已读完'}
    access={'bookId':'paper-boat'}
    task=MagicMock()
    c=conn(education_mode=mode,last_education_card=card,reading_access=access,reading_access_task=task)
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value={'handled':False}))
    rpc=AsyncMock();monkeypatch.setattr(edu,'_rpc',rpc)
    assert await edu.prepare_education_turn(c,'一段没有明确操作的转写','AUDIO') is None
    assert c.education_mode is mode and c.last_education_card is card
    assert c.reading_access is access
    rpc.assert_not_awaited()
    task.cancel.assert_not_called()


@pytest.mark.asyncio
async def test_backend_pause_still_clears_preserved_page_and_stops_access_watch(monkeypatch):
    task=MagicMock();task.done.return_value=False
    mode={'kind':'read','bookId':'paper-boat'}
    c=conn(education_mode=mode,last_education_card={'id':'visible'},
           reading_access={'bookId':'paper-boat'},reading_access_task=task)
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value={'handled':False,'pauseEducation':True}))
    rpc=AsyncMock();monkeypatch.setattr(edu,'_rpc',rpc)
    assert await edu.prepare_education_turn(c,'暂停当前内容','AUDIO') is None
    rpc.assert_awaited_once_with(c,'self.education.clear_card',{})
    assert c.last_education_card is None and c.reading_access is None and c.education_mode=={}
    task.cancel.assert_called_once()


@pytest.mark.asyncio
async def test_explicit_exit_still_dismisses_reading_page(monkeypatch):
    c=conn(education_mode={'kind':'read','bookId':'paper-boat'},last_education_card={'id':'visible'})
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value={
        'handled':True,'mode':{},'reply':'回到聊天。'}))
    rpc=AsyncMock();monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(c,'返回聊天','AUDIO')
    assert policy['educationReply'] and c.education_mode=={} and c.last_education_card is None
    rpc.assert_awaited_once_with(c,'self.education.clear_card',{})


@pytest.mark.asyncio
async def test_ordinary_chat_and_emotional_learning_context_do_not_enter_learning(monkeypatch):
    request=AsyncMock();monkeypatch.setattr(edu,'_request',request)
    for text in ['今天有点累，陪我聊聊','我最近学习压力很大','讲一个故事','我想知道你的名字','我的名字怎么写','你叫什么名字','我不想猜谜语','猜谜语的意思是什么',
            '不要给我出一个谜语','给我出一个谜语是什么意思','他说给我出一个谜语']:
        assert await edu.prepare_education_turn(conn(),text) is None
    request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['请猜个谜语吧。','给我出一个谜语。','请出个谜语','请帮我出一个谜语吧', '开始互动故事', '玩角色扮演',
    '给我讲一个长一点的互动故事。', '请给我讲个互动故事吧。', '讲一个短一点的互动故事好吗？'])
async def test_explicit_activity_request_enters_learning_from_idle(monkeypatch, text):
    request = AsyncMock(return_value={'handled': True, 'reply': '猜一种日用品。', 'mode': {'kind': 'lesson'}})
    monkeypatch.setattr(edu, '_request', request)
    policy = await edu.prepare_education_turn(conn(), text)
    assert request.call_args.args[2]['text'] == text
    assert policy['educationReply']


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['不要给我讲一个长一点的互动故事',
    '我不想讲个互动故事', '给我讲一个长一点的互动故事是什么意思'])
async def test_story_mentions_and_negations_are_not_start_requests(monkeypatch,text):
    request=AsyncMock();monkeypatch.setattr(edu,'_request',request)
    assert await edu.prepare_education_turn(conn(),text) is None
    request.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['英语单词苹果怎么说？','英语单词，苹果，怎么说？',
    '请帮我英文单词苹果如何拼写？','英语猫怎么拼读呢？'])
async def test_named_english_meaning_request_enters_learning_without_rewriting_the_transcript(monkeypatch,text):
    request=AsyncMock(return_value={'handled':True,'reply':'请听英语读音。','mode':{'kind':'dictionary','query':'apple'}})
    monkeypatch.setattr(edu,'_request',request)
    policy=await edu.prepare_education_turn(conn(),text,'AUDIO')
    assert request.call_args.args[2]['text']==text
    assert policy['educationReply']


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['不要英语单词苹果怎么说','我不想英语单词苹果怎么读',
    '英语单词苹果怎么说然后关机','英语课今天讲什么'])
async def test_named_english_prefix_does_not_turn_negations_or_unrelated_chat_into_a_lookup(monkeypatch,text):
    request=AsyncMock();monkeypatch.setattr(edu,'_request',request)
    assert await edu.prepare_education_turn(conn(),text,'AUDIO') is None
    request.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(('source', 'text', 'expected'), [
    ('AUDIO', '打开书觉。', '打开书架'),
    ('AUDIO', '打开书降。', '打开书架'),
    ('AUDIO', '继续阅读。', '继续阅读。'),
    ('AUDIO', '不要打开书觉。', None),
    ('TEXT', '打开书觉。', None),
])
async def test_cold_session_routes_shelf_commands_and_only_corrects_voice_aliases(monkeypatch, source, text, expected):
    request = AsyncMock(return_value={'handled': True, 'reply': '阅读回复', 'mode': {'kind': 'read'}})
    trace = AsyncMock()
    monkeypatch.setattr(edu, '_request', request)
    monkeypatch.setattr(edu.learning_trace, 'record', trace)

    policy = await edu.prepare_education_turn(conn(), text, source=source)

    if expected is None:
        request.assert_not_awaited()
        assert policy is None
    else:
        body = request.call_args.args[2]
        assert (body['text'], body['mode']) == (expected, {})
        assert policy['inputText'] == expected
        assert trace.call_args.args[1] == text


@pytest.mark.parametrize('phrase,action', [
    ('打开书架吧', 'shelf'),
    ('请问书架上有哪些书？', 'shelf'),
    ('我想听雨天的小书', 'title'),
    ('继续看书', 'resume'),
    ('不要回到上一段', 'cancelled'),
    ('请别退出阅读', 'cancelled'),
    ('不要读这本书', 'rejectBook'),
    ('打开书架，读第一本', 'shelfSelect'),
    ('打开书架然后读第一本', 'shelfSelect'),
    ('我不要读这本书', 'rejectBook'),
    ('下一组书', 'nextGroup'),
    ('读第四本', 'ordinal'),
    ('把这一段再读一遍', 'replay'),
    ('不要下一段，继续读这一段', 'replay'),
    ('打开书架，读第四本', 'shelfSelect'),
    ('不是这本，请读唐诗小读本', 'title'),
    ('刚才那段讲的什么', 'explain'),
    ('解释一下这个', 'readingQuestion'),
    ('读《为什么会下雨》', 'title'),
    ('往下读', 'next'),
])
def test_shared_natural_reading_commands(phrase, action):
    assert edu.reading_intent(phrase) == action


@pytest.mark.asyncio
async def test_negated_reading_command_does_not_abort_or_navigate(monkeypatch):
    c = conn(client_is_speaking=True, education_mode={'kind': 'read'})
    abort = AsyncMock()
    monkeypatch.setattr(receive, 'handleAbortMessage', abort)
    await receive.startToChat(c, '不要回到上一段')
    abort.assert_not_awaited()
    assert c.education_mode == {'kind': 'read'}


@pytest.mark.asyncio
async def test_short_playback_fragment_cannot_erase_reading_context(monkeypatch):
    c = conn(client_is_speaking=True, education_mode={'kind':'read'})
    abort = AsyncMock()
    monkeypatch.setattr(receive, 'handleAbortMessage', abort)
    await receive.startToChat(c, '没。', capture=SimpleNamespace(client_is_speaking=True))
    abort.assert_not_awaited()
    assert c.education_mode == {'kind':'read'}


@pytest.mark.asyncio
async def test_short_open_answer_does_not_abort_teacher_or_request_a_new_card(monkeypatch):
    mode={'kind':'lesson','runId':'run','stepIndex':1,'answerMinChars':4}
    c=conn(client_is_speaking=True,education_mode=mode)
    abort=AsyncMock();request=AsyncMock()
    monkeypatch.setattr(receive,'handleAbortMessage',abort)
    monkeypatch.setattr(receive,'prepare_education_turn',request)
    await receive.startToChat(c,'谢。',capture=SimpleNamespace(client_is_speaking=False))
    abort.assert_not_awaited();request.assert_not_awaited()
    assert c.education_mode is mode and c.client_is_speaking


@pytest.mark.parametrize('text', ['停止播报','待机','下一题','继续','提示','不要','为什么','查字','我的答案是圆'])
def test_open_answer_minimum_keeps_complete_controls_refusals_and_explicit_answers(text):
    c=conn(client_is_speaking=True,education_mode={'kind':'lesson','answerMinChars':4})
    assert not edu.incomplete_spoken_lesson_answer(c,text)


@pytest.mark.parametrize('text', ['四','是','红','谢'])
def test_exact_answers_and_answers_after_playback_are_not_silenced(text):
    c=conn(client_is_speaking=True,education_mode={'kind':'lesson','answerMinChars':0})
    assert not edu.incomplete_spoken_lesson_answer(c,text)
    c.education_mode['answerMinChars']=4;c.client_is_speaking=False
    assert not edu.incomplete_spoken_lesson_answer(c,text)


@pytest.mark.asyncio
async def test_single_riddle_fragment_captured_over_playback_cannot_be_saved_after_it_ends(monkeypatch):
    from core.utils.speech_input import capture_playback
    c=conn(client_is_speaking=True,education_mode={'kind':'lesson','asrLanguage':'zh','answerMinChars':2})
    captured=capture_playback(c)
    c.client_is_speaking=False
    abort=AsyncMock();request=AsyncMock()
    monkeypatch.setattr(receive,'handleAbortMessage',abort)
    monkeypatch.setattr(receive,'prepare_education_turn',request)
    await receive.startToChat(c,'我。',capture=captured)
    abort.assert_not_awaited();request.assert_not_awaited()
    assert captured.lesson_answer_min_chars==2


@pytest.mark.parametrize('text',['雨伞','书包','我的答案是伞','停止播报','下一题','提示'])
def test_riddle_minimum_keeps_complete_answers_and_controls(text):
    c=conn(client_is_speaking=True,education_mode={'kind':'lesson','answerMinChars':2})
    assert not edu.incomplete_spoken_lesson_answer(c,text)


def test_single_character_riddle_answer_after_listening_remains_available():
    c=conn(client_is_speaking=False,education_mode={'kind':'lesson','answerMinChars':2})
    assert not edu.incomplete_spoken_lesson_answer(c,'伞')


@pytest.mark.parametrize('text',['嗯。','嗯嗯','呃','额','唔','哦'])
@pytest.mark.asyncio
async def test_open_lesson_hesitation_waits_without_talking_over_following_answer(monkeypatch,text):
    c=conn(client_is_speaking=False,education_mode={'kind':'lesson','answerMinChars':4})
    abort=AsyncMock();request=AsyncMock()
    monkeypatch.setattr(receive,'handleAbortMessage',abort)
    monkeypatch.setattr(receive,'prepare_education_turn',request)
    await receive.startToChat(c,text,capture=SimpleNamespace(client_is_speaking=False))
    abort.assert_not_awaited();request.assert_not_awaited()
    assert c.education_mode=={'kind':'lesson','answerMinChars':4}


@pytest.mark.parametrize('text',['好','好的','四','零','负三','雨伞','我的答案是嗯','嗯这个数不能为零','不要停止播报','下一题'])
def test_lesson_hesitation_filter_keeps_real_answers_and_controls(text):
    assert not edu.learning_acknowledgement(conn(education_mode={'kind':'lesson','answerMinChars':4}),text)


def test_exact_lesson_keeps_hesitation_like_answers():
    assert not edu.learning_acknowledgement(conn(education_mode={'kind':'lesson','answerMinChars':0}),'哦')


@pytest.mark.asyncio
async def test_reading_delivery_commits_only_the_current_authorized_sentence(monkeypatch):
    access = {'bookId': 'test'}
    c = conn(education_mode={'kind': 'read', 'revision': 3}, reading_access=access, sentence_id='current',
             audio_flow_control={'sentence_id': 'current', 'packet_count': 8},
             reading_delivery={'sentence': 'current', 'position': {'revision': 3}, 'access': access})
    request = AsyncMock(return_value={'saved': True, 'revision': 4})
    monkeypatch.setattr(edu, '_request', request)
    await edu.finish_reading_delivery(c, 'obsolete')
    request.assert_not_awaited()
    await edu.finish_reading_delivery(c, 'current')
    assert c.education_mode['revision'] == 4
    assert c.reading_delivery is None


@pytest.mark.asyncio
async def test_reading_completion_requires_matching_device_playback_receipt(monkeypatch):
    access = {'bookId': 'book'}
    c = conn(client_abort=False, education_mode={'kind': 'read'}, reading_access=access, sentence_id='turn',
             audio_flow_control={'sentence_id': 'turn', 'packet_count': 8})
    position = {'index': 2, 'last': True}
    card = {'id': 'current-card', 'pages': ['前一屏', '最后一屏'], 'readingSync': True}
    async def status(*_):
        c.education_display_receipt = {'cardId': 'old-card', 'readingSync': True, 'readingPage': 1, 'audioState': 'completed'}
        return True
    request = AsyncMock(return_value={'saved': True, 'revision': 4})
    monkeypatch.setattr(edu, '_rpc', status)
    monkeypatch.setattr(edu, '_reading_request', request)
    c.reading_delivery = {'sentence': 'turn', 'position': position, 'access': access, 'card': card}
    await edu.finish_reading_delivery(c, 'turn')
    request.assert_not_awaited()
    async def completed(*_):
        await status()
        c.education_display_receipt['cardId'] = card['id']
        return True
    monkeypatch.setattr(edu, '_rpc', completed)
    c.reading_delivery = {'sentence': 'turn', 'position': position, 'access': access, 'card': card}
    await edu.finish_reading_delivery(c, 'turn')
    request.assert_awaited_once_with(c, 'reading-position', {'index': 2, 'last': True, 'completed': True})


@pytest.mark.asyncio
async def test_withdrawn_book_stops_audio_and_clears_the_reading_card(monkeypatch):
    from core.handle import abortHandle, sendAudioHandle
    access = {'bookId': 'test'}
    c = conn(education_mode={'kind': 'read'}, reading_access=access, last_education_card={'id': 'visible'})
    abort, rpc, display = AsyncMock(), AsyncMock(), AsyncMock()
    monkeypatch.setattr(abortHandle, 'handleAbortMessage', abort)
    monkeypatch.setattr(sendAudioHandle, 'send_display_message', display)
    monkeypatch.setattr(edu, '_request', AsyncMock(return_value={'allowed': False}))
    monkeypatch.setattr(edu, '_rpc', rpc)
    await edu._watch_reading_access(c, access)
    abort.assert_awaited_once_with(c)
    rpc.assert_awaited_once_with(c, 'self.education.clear_card', {})
    display.assert_awaited_once()
    assert c.reading_access is None and c.education_mode == {} and c.last_education_card is None


@pytest.mark.asyncio
async def test_one_temporary_access_failure_keeps_current_playback(monkeypatch):
    import asyncio
    from core.handle import abortHandle
    access = {'bookId': 'test'}
    c = conn(education_mode={'kind': 'read'}, reading_access=access)
    abort = AsyncMock()
    monkeypatch.setattr(abortHandle, 'handleAbortMessage', abort)

    async def request(*args):
        if request.attempts == 0:
            request.attempts += 1
            raise asyncio.TimeoutError
        c.reading_access = None  # The user finishes before the next poll.
        return {'allowed': True}

    request.attempts = 0
    monkeypatch.setattr(edu, '_reading_request', request)
    await edu._watch_reading_access(c, access)
    abort.assert_not_awaited()


@pytest.mark.asyncio
async def test_leaving_game_cannot_restore_cached_reading_text(monkeypatch):
    from core.handle import petHandle
    mode = {'kind': 'read', 'bookId': 'withdrawn'}
    c = conn(pet_card_active=True, pet_saved_card={'id':'withdrawn','reading':True}, pet_saved_mode=mode)
    rpc = AsyncMock()
    monkeypatch.setattr(edu, '_rpc', rpc)
    await petHandle.restore_card(c)
    rpc.assert_awaited_once_with(c, 'self.education.clear_card', {})
    assert c.pet_saved_card is None and c.education_mode == {} and c.education_suspended_mode == mode


@pytest.mark.asyncio
async def test_played_bookmark_retries_with_the_same_operation_id(monkeypatch):
    access = {'bookId':'book'}
    position = {'index':1,'revision':'7','operationId':'a'*32}
    c = conn(education_mode={'kind':'read','revision':'7'}, reading_access=access, sentence_id='turn',
             audio_flow_control={'sentence_id':'turn','packet_count':8},
             reading_delivery={'sentence':'turn','position':position,'access':access})
    request = AsyncMock(side_effect=[asyncio.TimeoutError, {'saved':True,'revision':'8'}])
    monkeypatch.setattr(edu, '_reading_request', request)
    await edu.finish_reading_delivery(c, 'turn')
    assert request.await_count == 2
    assert request.await_args_list[0] == request.await_args_list[1]
    assert c.education_mode['revision'] == '8'


@pytest.mark.asyncio
async def test_character_reading_question_uses_learning_context_and_keeps_step_view(monkeypatch):
    request=AsyncMock(return_value={'handled':True,'reply':'按当前明字展示','mode':{'kind':'dictionary','query':'明'},
        'inputText':'明字的读写（当前查字）','card':{'id':'test','pages':['明'],'strokeView':'steps'}})
    monkeypatch.setattr(edu,'_request',request);rpc=AsyncMock(return_value=True);monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(conn(),'名字怎么读')
    assert policy['inputText']=='明字的读写（当前查字）'
    assert json.loads(rpc.call_args.args[2]['card'])['strokeView']=='steps'
    assert request.call_args.args[2]['text']=='名字怎么读'


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['名字怎么拼写？','明字怎么拼写？','的名字怎么拼写？','我说日月明。','我说的是日月明。','不是，我说的是明天的明。'])
async def test_spelling_corrections_reach_dictionary_without_rewriting_original_asr(monkeypatch,text):
    request=AsyncMock(return_value={'handled':True,'reply':'请看明字的笔顺。','mode':{'kind':'dictionary','query':'明'},
        'card':{'id':'ming-correction','pages':['明']}})
    monkeypatch.setattr(edu,'_request',request);monkeypatch.setattr(edu,'_rpc',AsyncMock(return_value=True))
    result=await edu.prepare_education_turn(conn(),text)
    assert result['educationReply']
    assert request.call_args.args[2]['text']==text


@pytest.mark.asyncio
async def test_standalone_and_unbound_devices_cannot_enter_managed_learning(monkeypatch):
    request=AsyncMock();monkeypatch.setattr(edu,'_request',request)
    for c in [conn(read_config_from_api=False),conn(need_bind=True)]:
        assert await edu.prepare_education_turn(c,'开始学习') is None
    request.assert_not_called()


@pytest.mark.asyncio
async def test_first_speaker_labelled_utterance_still_enters_dictionary(monkeypatch):
    request=AsyncMock(return_value={'handled':True,'reply':'明字的笔顺','mode':{'kind':'dictionary','query':'明'}})
    monkeypatch.setattr(edu,'_request',request)
    policy=await edu.prepare_education_turn(conn(),json.dumps({'speaker':'adult-test-speaker','content':'查一下明'},ensure_ascii=False))
    assert policy['educationReply'] and policy['forcedReply']=='明字的笔顺'
    assert policy['inputText']=='查一下明'
    assert request.call_args.args[2]['text']=='查一下明'
    assert 'speaker' not in request.call_args.args[2]


@pytest.mark.asyncio
async def test_bound_learning_is_separate_from_observation_and_records_render_ack(monkeypatch):
    c=conn();result={'handled':True,'reply':'请看这个字。','mode':{'kind':'lesson','runId':'a'*32},
        'card':{'id':'b'*32,'title':'明','pages':['看一看明字。'],'medians':[[[100,200],[200,300]]],
                'runId':'a'*32,'stepIndex':0}}
    request=AsyncMock(side_effect=[result,None]);monkeypatch.setattr(edu,'_request',request)
    rpc=AsyncMock(return_value=True);monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(c,'开始学习')
    assert policy['educationReply'] and not policy['record'] and policy['forcedReply']=='请看这个字。'
    assert c.monitor_protected and c.chat_history_conf==0
    assert request.call_args_list[0].args[2]['source']=='AUDIO'
    assert request.call_args_list[1].args[1]=='displayed'
    card=json.loads(rpc.call_args.args[2]['card']);assert card['strokeData']=='100:200,200:300'
    assert 'runId' not in card and 'medians' not in card


@pytest.mark.asyncio
async def test_stale_result_after_interruption_cannot_render_or_speak(monkeypatch):
    c=conn()
    async def request(*args):
        c.education_generation+=1
        return {'handled':True,'reply':'旧任务','mode':{'kind':'read'},'card':{'id':'old','pages':['旧内容']}}
    monkeypatch.setattr(edu,'_request',request);rpc=AsyncMock();monkeypatch.setattr(edu,'_rpc',rpc)
    policy=await edu.prepare_education_turn(c,'开始学习')
    assert policy['silent'] and not policy['record'];rpc.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('next_text', ['现在音量是多少', '待机吧', '今天聊点别的'])
async def test_new_hardware_or_chat_turn_invalidates_pending_learning(monkeypatch, next_text):
    c = conn()
    entered, release = asyncio.Event(), asyncio.Event()
    async def request(*args):
        entered.set()
        await release.wait()
        return {'handled': True, 'reply': '旧课程', 'mode': {'kind': 'lesson'},
                'card': {'id': 'old', 'pages': ['旧题目']}}
    monkeypatch.setattr(edu, '_request', request)
    rpc = AsyncMock(); monkeypatch.setattr(edu, '_rpc', rpc)
    old = asyncio.create_task(edu.prepare_education_turn(c, '开始学习'))
    await entered.wait()
    assert await edu.prepare_education_turn(c, next_text) is None
    release.set()
    policy = await old
    assert policy.get('silent') and 'forcedReply' not in policy
    assert not c.education_mode
    rpc.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('closed', [False, True])
async def test_stale_learning_failure_cannot_interrupt_a_new_turn_or_closed_connection(monkeypatch, closed):
    c = conn(stop_event=threading.Event())
    async def request(*args):
        if closed:
            c.stop_event.set()
        else:
            c.education_generation += 1
        raise TimeoutError('old request')
    monkeypatch.setattr(edu, '_request', request)
    policy = await edu.prepare_education_turn(c, '开始学习')
    assert policy.get('silent') and 'forcedReply' not in policy


@pytest.mark.asyncio
async def test_interrupted_screen_confirmation_cannot_acknowledge_an_old_lesson(monkeypatch):
    c = conn()
    request = AsyncMock(return_value={'handled': True, 'reply': '旧题目',
        'mode': {'kind': 'lesson'}, 'card': {'id': 'old', 'runId': 'a'*32, 'stepIndex': 0}})
    monkeypatch.setattr(edu, '_request', request)
    async def rpc(*args):
        c.education_generation += 1
        return True
    monkeypatch.setattr(edu, '_rpc', rpc)
    policy = await edu.prepare_education_turn(c, '开始学习')
    assert policy.get('silent')
    assert request.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize('route, text, result', [
    ('HANDLED', '查一下明', {'handled': True, 'reply': '旧讲解', 'mode': {'kind': 'dictionary'}}),
    ('UNHANDLED', '查一下明', {'handled': False}),
    ('NOT_LEARNING_INTENT', '今天聊点别的', None),
    ('HARDWARE', '待机吧', None),
])
async def test_trace_io_cannot_resurrect_a_superseded_turn(monkeypatch, route, text, result):
    c = conn(education_mode={'kind': 'lesson'} if route == 'HARDWARE' else {})
    async def record(*args):
        assert args[4] == route
        c.education_generation += 1
    monkeypatch.setattr(edu.learning_trace, 'record', record)
    monkeypatch.setattr(edu, '_request', AsyncMock(return_value=result))
    policy = await edu.prepare_education_turn(c, text)
    assert policy.get('superseded') and policy['silent'] and 'forcedReply' not in policy


@pytest.mark.asyncio
async def test_interruption_during_shared_pronunciation_never_queues_old_audio(monkeypatch):
    c=conn(education_mode={'kind':'dictionary','query':'window'})
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value={'handled':True,'reply':'英语示范','mode':c.education_mode,
        'pronunciation':{'word':'window','kind':'word','url':'https://api.dictionaryapi.dev/test.mp3'}}))
    monkeypatch.setattr(edu,'pronunciation_file',lambda *args:None)
    async def download(*args):
        c.education_generation+=1
        return 'old-pronunciation.wav',None
    monkeypatch.setattr(edu,'shared_pronunciation',download)
    policy=await edu.prepare_education_turn(c,'听单词发音')
    assert policy['silent'] and 'educationAudioFile' not in policy


@pytest.mark.asyncio
async def test_failure_does_not_fall_back_into_shared_or_observation_chat(monkeypatch):
    monkeypatch.setattr(edu,'_request',AsyncMock(side_effect=TimeoutError()))
    policy=await edu.prepare_education_turn(conn(),'查一下明')
    assert policy['protected'] and not policy['record'] and policy['educationReply']


@pytest.mark.asyncio
async def test_hardware_commands_remain_fast_and_use_existing_authorization(monkeypatch):
    request=AsyncMock();rpc=AsyncMock();monkeypatch.setattr(edu,'_request',request);monkeypatch.setattr(edu,'_rpc',rpc)
    for text in ['音量调高一点','屏幕亮度调到百分之二十','打开摄像头','播放深色开心','待机吧']:
        c=conn(education_mode={'kind':'lesson'})
        assert await edu.prepare_education_turn(c,text) is None
    request.assert_not_called();rpc.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('utterance',['看笔顺过程图','重播笔顺','加入复习','听拼读'])
async def test_dictionary_followups_reach_the_server_after_reconnect(monkeypatch,utterance):
    request=AsyncMock(return_value={'handled':True,'reply':'接着刚才的查字','mode':{'kind':'dictionary','query':'明'}})
    monkeypatch.setattr(edu,'_request',request)
    policy=await edu.prepare_education_turn(conn(),utterance)
    assert policy['educationReply'] and policy['forcedReply']=='接着刚才的查字'
    assert request.await_args.args[2]['mode']=={}


@pytest.mark.parametrize('stroke',[[[[0,0,0]]],[[[99999,0]]],[[['one',0]]],[[[float('nan'),0]]]])
def test_malformed_geometry_is_rejected(stroke):
    assert edu.bounded_card({'medians':stroke})=={}


def test_cards_do_not_forward_arbitrary_fields_and_remain_bounded():
    result=edu.bounded_card({'id':'x','pages':['一'*100]*8,'secret':'never-forward','actions':['wipe'],
                              'medians':[[[i,i] for i in range(128)]]})
    assert 'secret' not in result and 'actions' not in result
    assert len(result['pages'])==8 and len(result['pages'][0])==100
    assert len(result['strokeData'].split(','))<=48


@pytest.mark.parametrize('word,kind',[('../outside','word'),('cat','../../outside'),('file:///x','spell')])
def test_pronunciation_assets_cannot_escape_the_fixed_directory(word,kind):
    assert edu.pronunciation_file(word,kind) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('source', ['AUDIO','TEXT'])
async def test_english_acoustic_candidate_is_separate_from_original_speech(monkeypatch,source):
    request=AsyncMock(return_value={'handled':True,'reply':'请确认','mode':{'kind':'dictionary','awaitingEnglish':True}})
    monkeypatch.setattr(edu,'_request',request)
    await edu.prepare_education_turn(conn(),'查单词看。',source=source,
        recognition={'englishCandidate':{'word':'cat','confidence':.86}})
    body=request.call_args.args[2]
    assert body['text']=='查单词看。'
    assert ('englishCandidate' in body)==(source=='AUDIO')


def test_word_confirmation_is_not_swallowed_as_a_dictionary_backchannel():
    c=conn(education_mode={'kind':'dictionary','awaitingEnglish':True,'englishCandidate':'cat'})
    assert not edu.learning_acknowledgement(c,'好的')
    card=edu.bounded_card({'word':'ship','language':'en','meaningZh':'船','englishMode':'phonics','englishLesson':True})
    assert card['word']=='ship' and card['englishMode']=='phonics' and card['englishLesson'] is True
    assert 'englishMode' not in edu.bounded_card({'englishMode':'execute'})


@pytest.mark.asyncio
@pytest.mark.parametrize('word', ['cat', 'dog', 'banana', 'rabbit', 'elephant', 'window'])
async def test_single_known_english_word_reaches_dictionary_without_a_lookup_prefix(monkeypatch, word):
    request=AsyncMock(return_value={'handled':True,'reply':'猫','mode':{'kind':'dictionary','query':'cat'}})
    monkeypatch.setattr(edu,'_request',request)
    result=await edu.prepare_education_turn(conn(),word+'。')
    assert result['educationReply'] and request.call_args.args[2]['text']==word+'。'
    request.reset_mock()
    assert await edu.prepare_education_turn(conn(),'hello') is None


@pytest.mark.asyncio
async def test_uncertain_english_is_forwarded_for_clarification_without_rewriting_the_utterance(monkeypatch):
    request=AsyncMock(return_value={'handled':True,'reply':'请再说一下英文单词','mode':{'kind':'dictionary','awaitingEnglish':True}})
    monkeypatch.setattr(edu,'_request',request)
    policy=await edu.prepare_education_turn(conn(),'Fug.',recognition={'englishUncertain':True})
    assert request.call_args.args[2]['englishUncertain'] is True
    assert request.call_args.args[2]['text']=='Fug.' and policy['record'] is False
    request.reset_mock()
    await edu.prepare_education_turn(conn(),'Fug.',source='TEXT',recognition={'englishUncertain':True})
    assert 'englishUncertain' not in request.call_args.args[2]


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['cat猫单词怎么拼写？','帮我把ship这个英文单词拼读一下','cat猫。','CAT，猫'])
async def test_mixed_natural_spelling_questions_reach_learning_without_rewriting(monkeypatch,text):
    request=AsyncMock(return_value={'handled':True,'reply':'请听英语示范','mode':{'kind':'dictionary','query':'cat'}})
    monkeypatch.setattr(edu,'_request',request)
    assert (await edu.prepare_education_turn(conn(),text))['educationReply']
    assert request.call_args.args[2]['text']==text


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['狗的英语怎么写？', '狗的狗的英英语怎么写？', '狗狗怎么拼读？', '狗狗怎么拼毒？', '书的英文怎么读？', '书的单词怎么说？', '不是是狗的单词怎么拼写？', '猫的英语单词怎么写？', '狗用英语怎么说呢？', '有图示吗？', '有没有图？', '显示拼读图'])
async def test_chinese_meaning_questions_reach_dictionary_with_the_original_transcript(monkeypatch, text):
    request=AsyncMock(return_value={'handled':True,'reply':'请听英语示范','mode':{'kind':'dictionary','query':'dog'},
        'card':{'id':'dog-test','word':'dog','language':'en','englishMode':'spell','pages':['D-O-G']}})
    rpc=AsyncMock(return_value=True)
    monkeypatch.setattr(edu,'_request',request);monkeypatch.setattr(edu,'_rpc',rpc)
    result=await edu.prepare_education_turn(conn(),text)
    assert result['educationReply'] and request.call_args.args[2]['text']==text
    displayed=json.loads(rpc.call_args.args[2]['card'])
    assert displayed['word']=='dog' and displayed['language']=='en'
    assert displayed['englishMode']=='spell' and not displayed.get('strokeData')


@pytest.mark.asyncio
async def test_only_a_current_acknowledged_card_can_be_restored_later(monkeypatch):
    result={'handled':True,'reply':'狗的拼写','mode':{'kind':'dictionary','query':'dog'},
        'card':{'id':'new-dog','word':'dog','language':'en','pages':['D-O-G']}}
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value=result))
    for accepted in [False, True]:
        c=conn(last_education_card={'id':'old-cat','pages':['C-A-T']})
        monkeypatch.setattr(edu,'_rpc',AsyncMock(return_value=accepted))
        policy=await edu.prepare_education_turn(c,'dog')
        assert bool(c.last_education_card)==accepted
        if accepted: assert c.last_education_card['id']=='new-dog'
        else: assert '没有确认显示' in policy['forcedReply']
    c=conn(last_education_card={'id':'newer-book','pages':['B-O-O-K']})
    async def superseded(*args):
        c.education_generation+=1
        return True
    monkeypatch.setattr(edu,'_rpc',superseded)
    assert (await edu.prepare_education_turn(c,'dog'))['superseded']
    assert c.last_education_card['id']=='newer-book'


@pytest.mark.asyncio
async def test_short_chinese_transcript_needs_a_valid_audio_candidate_to_enter_lookup(monkeypatch):
    request=AsyncMock(return_value={'handled':True,'reply':'请确认','mode':{'kind':'dictionary','awaitingEnglish':True}})
    monkeypatch.setattr(edu,'_request',request)
    candidate={'englishCandidate':{'word':'cat','confidence':.86}}
    assert (await edu.prepare_education_turn(conn(),'看。',recognition=candidate))['educationReply']
    assert request.call_args.args[2]['text']=='看。'
    scoped={'englishCandidate':{'word':'cat','confidence':.92,'scope':'short'}}
    assert (await edu.prepare_education_turn(conn(),'看。',recognition=scoped))['educationReply']
    assert request.call_args.args[2]['englishCandidate']==scoped['englishCandidate']
    for source,metadata in [('TEXT',candidate),('AUDIO',{'englishCandidate':{'word':'cat','confidence':True}}),('AUDIO',{'englishCandidate':{'word':'cat','confidence':.6}}),('AUDIO',{'englishCandidate':{'word':'unknown','confidence':1}})]:
        request.reset_mock()
        assert await edu.prepare_education_turn(conn(),'看。',source=source,recognition=metadata) is None
        request.assert_not_awaited()
    request.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('text',['听听读','请再拼读一遍吧','这个单词怎么拼写','它怎么读'])
async def test_contextual_audio_controls_reach_the_manager_after_reconnect(monkeypatch,text):
    request=AsyncMock(return_value={'handled':True,'reply':'英语示范','mode':{'kind':'dictionary','query':'cat'}})
    monkeypatch.setattr(edu,'_request',request)
    assert (await edu.prepare_education_turn(conn(),text))['educationReply']
    assert request.call_args.args[2]['text']==text


@pytest.mark.asyncio
@pytest.mark.parametrize('source,proof,expected',[('AUDIO',{'engine':'qwen3_asr','word':'cat'},True),('TEXT',{'engine':'qwen3_asr','word':'cat'},False),('AUDIO',{'engine':'qwen3_asr','word':'dog'},False),('AUDIO',{'engine':'remote_guess','word':'cat'},False)])
async def test_only_matching_bilingual_evidence_is_forwarded_on_real_audio_path(monkeypatch,source,proof,expected):
    request=AsyncMock(return_value={'handled':True,'reply':'猫','mode':{'kind':'dictionary','query':'cat'}})
    monkeypatch.setattr(edu,'_request',request)
    metadata={'englishCandidate':{'word':'cat','confidence':.99,'verification':proof}}
    await edu.prepare_education_turn(conn(),'查单词看',source=source,recognition=metadata)
    forwarded=request.call_args.args[2].get('englishCandidate',{})
    assert ('verification' in forwarded)==expected
    assert request.call_args.args[2]['text']=='查单词看'


@pytest.mark.asyncio
async def test_a_weak_independently_matched_word_keeps_its_confirmation_requirement_and_raw_transcript(monkeypatch):
    request=AsyncMock(return_value={'handled':True,'reply':'你要查狗吗','mode':{'kind':'dictionary','awaitingEnglish':True,'englishCandidate':'dog'}})
    monkeypatch.setattr(edu,'_request',request)
    candidate={'word':'dog','confidence':.3763,'scope':'short','requiresConfirmation':True,
               'verification':{'engine':'qwen3_asr','word':'dog'}}
    result=await edu.prepare_education_turn(conn(),'道割。',recognition={'englishCandidate':candidate})
    assert result['educationReply']
    body=request.call_args.args[2];assert body['text']=='道割。' and body['englishCandidate']==candidate


@pytest.mark.asyncio
@pytest.mark.parametrize('lesson,verified,expected',[(False,True,True),(True,True,False),(False,False,False)])
async def test_acoustic_dictionary_hint_reaches_parent_gate_without_reclassifying_a_lesson_answer(monkeypatch,lesson,verified,expected):
    gate=AsyncMock(return_value={'superseded':True});monkeypatch.setattr(pet,'prepare_pet_turn',gate)
    monkeypatch.setattr(receive,'diagnostic',lambda *args:None)
    c=conn(client_is_speaking=False,education_mode={'kind':'lesson'} if lesson else {})
    candidate={'word':'dog','confidence':.3763,'requiresConfirmation':True}
    if verified:candidate['verification']={'engine':'qwen3_asr','word':'dog'}
    await receive.startToChat(c,json.dumps({'content':'道割。','englishCandidate':candidate},ensure_ascii=False))
    assert bool(gate.call_args.kwargs.get('dictionary_intent'))==expected
    assert gate.call_args.args[1]=='道割。'


@pytest.mark.asyncio
async def test_unprepared_word_uses_shared_english_audio_without_windows_or_online_fallback(monkeypatch):
    result={'handled':True,'reply':'请听英语示范音','mode':{'kind':'dictionary','query':'banana'},
        'pronunciation':{'word':'banana','kind':'word','url':'https://api.dictionaryapi.dev/unavailable.mp3'}}
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value=result))
    local=AsyncMock(return_value=('private-fixture.wav','en-US'));monkeypatch.setattr(edu.local_english,'word_audio',local)
    shared=AsyncMock(return_value=('private-fixture.wav',{'locale':'en-GB'}));monkeypatch.setattr(edu,'shared_pronunciation',shared)
    online=AsyncMock();monkeypatch.setattr(edu,'online_pronunciation_file',online)
    policy=await edu.prepare_education_turn(conn(),'banana怎么读')
    assert policy['educationAudioFile']=='private-fixture.wav' and policy['englishDemoLocale']=='en-GB'
    assert policy['educationAudioText']=='banana';online.assert_not_awaited();local.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize('spoken,kind,word', [('听拼写。','spell','apple'),
    ('听拼读。','phonics','apple'),('听发音。','word','apple'),('听拼音。','pinyin','ming2')])
async def test_followup_audio_starts_native_demo_without_repeating_definition(monkeypatch,spoken,kind,word):
    c=conn(education_mode={'kind':'dictionary','query':'apple' if kind!='pinyin' else '明'})
    result={'handled':True,'reply':'先重复一遍释义，再播放示范。',
        'mode':c.education_mode,'card':{'id':'a'*32,'title':'apple','pages':['图示']},
        'pronunciation':{'word':word,'kind':kind}}
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value=result))
    monkeypatch.setattr(edu,'_rpc',AsyncMock(return_value=True))
    cue={'word':word,'kind':kind,'locale':'zh-CN' if kind=='pinyin' else 'en-GB',
         'durationMs':1000,'steps':[{'phase':'blend','index':0,'startMs':0,'endMs':1000}]}
    monkeypatch.setattr(edu,'shared_pronunciation',AsyncMock(return_value=('fixture.wav',cue)))
    policy=await edu.prepare_education_turn(c,spoken)
    assert policy['educationNativeOnly'] and policy['forcedReply']==''
    assert policy['educationAudioFile']=='fixture.wav'
    assert policy['educationAudioCue']['cardId']=='a'*32


@pytest.mark.asyncio
async def test_interrupted_local_english_generation_never_speaks_or_fetches_an_old_word(monkeypatch):
    c=conn()
    result={'handled':True,'reply':'英语示范','mode':{'kind':'dictionary','query':'rabbit'},
        'pronunciation':{'word':'rabbit','kind':'word','url':'https://api.dictionaryapi.dev/old.mp3'}}
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value=result))
    async def completed_late(connection,audio):
        c.education_generation+=1
        return 'old-fixture.wav',None
    monkeypatch.setattr(edu,'shared_pronunciation',completed_late)
    online=AsyncMock();monkeypatch.setattr(edu,'online_pronunciation_file',online)
    assert (await edu.prepare_education_turn(c,'rabbit怎么读'))['superseded'];online.assert_not_awaited()


@pytest.mark.asyncio
async def test_unknown_letter_strings_do_not_get_an_unsupported_synthesized_word_demo(monkeypatch):
    result={'handled':True,'reply':'英语示范','mode':{'kind':'dictionary','query':'zzzxqv'},
        'pronunciation':{'word':'zzzxqv','kind':'word','url':'','knownWord':False}}
    monkeypatch.setattr(edu,'_request',AsyncMock(return_value=result))
    local=AsyncMock();monkeypatch.setattr(edu.local_english,'word_audio',local)
    monkeypatch.setattr(edu,'online_pronunciation_file',AsyncMock(return_value=None))
    policy=await edu.prepare_education_turn(conn(),'zzzxqv怎么读')
    local.assert_not_awaited();assert 'educationAudioFile' not in policy


@pytest.mark.asyncio
async def test_open_bilingual_candidate_is_forwarded_without_becoming_a_high_confidence_word(monkeypatch):
    request=AsyncMock(return_value={'handled':True,'reply':'想查banana吗','mode':{'kind':'dictionary','awaitingEnglish':True,'englishCandidate':'banana'}})
    monkeypatch.setattr(edu,'_request',request)
    candidate={'word':'banana','provenance':'BILINGUAL_OPEN','requiresConfirmation':True,'verification':{'engine':'qwen3_asr','word':'banana'}}
    await edu.prepare_education_turn(conn(),'查单词本案。',recognition={'englishCandidate':candidate})
    forwarded=request.call_args.args[2]
    assert forwarded['englishCandidate']==candidate and forwarded['text']=='查单词本案。'


def test_native_legal_question_keeps_its_trailing_dimensions_after_actual_sanitizer():
    question='问题：'+'甲'*95+'已知长为6厘米宽为4厘米，周长是多少？'
    assert len(question)==117 and len(question.encode('utf8'))==347
    result=edu.bounded_card({'id':'question','pages':[question]})
    assert result['pages']==[question]
    assert result['pages'][0].endswith('已知长为6厘米宽为4厘米，周长是多少？')


@pytest.mark.parametrize('page',['x'*400,'界'*133,'😀'*100,'界'*132+'😀'])
def test_complete_native_page_uses_utf8_capacity_without_losing_valid_characters(page):
    assert len(page.encode('utf8'))<=400
    assert edu.bounded_card({'id':'question','pages':[page]})['pages']==[page]


@pytest.mark.parametrize('pages', [['x'*401],['界'*134],['😀'*101],['\ud800'],['before\0condition'],['next']*9])
def test_unrepresentable_native_pages_are_rejected_instead_of_silently_losing_conditions(pages):
    assert edu.bounded_card({'id':'question','pages':pages})=={}


def test_eight_complete_pages_keep_the_reading_navigation_index():
    pages=[str(index)+'界'*130 for index in range(8)]
    result=edu.bounded_card({'id':'read','pages':pages,'reading':True,'startScreen':7})
    assert result['pages']==pages and result['reading'] is True and result['startScreen']==7


@pytest.mark.asyncio
async def test_unrepresentable_lesson_card_clears_stale_screen_and_announces_full_content_access(monkeypatch):
    from core.utils import child_safety
    mode={'kind':'lesson','runId':'retained-run','stepIndex':1}
    c=conn(education_mode=mode,last_education_card={'id':'old-question'})
    request=AsyncMock(return_value={'handled':True,'reply':'当前题目','mode':mode,
        'card':{'id':'new-question','title':'当前题目','pages':['界'*134]}})
    rpc=AsyncMock();trace=AsyncMock()
    monkeypatch.setattr(edu,'_request',request);monkeypatch.setattr(edu,'_rpc',rpc)
    monkeypatch.setattr(child_safety,'review',AsyncMock(return_value={'allowed':True}))
    monkeypatch.setattr(edu.learning_trace,'record',trace)
    policy=await edu.prepare_education_turn(c,'讲简单一点','AUDIO')
    assert '无法在设备完整显示' in policy['forcedReply'] and '学习中心' in policy['forcedReply']
    assert c.education_mode==mode and c.last_education_card is None
    rpc.assert_awaited_once_with(c,'self.education.clear_card',{})
    assert request.await_count==1


@pytest.mark.asyncio
@pytest.mark.parametrize('grade,answers', [
    (3, ['16', '24', '我的答案是边长二厘米的正方形周长八厘米。']),
    (8, ['5', '10', '我的答案是直角边六和八，斜边是十。']),
    (11, ['3', '40', '我的答案是三、六、十二的公比是二，下一项是二十四。']),
])
async def test_new_and_review_complete_through_handler_with_original_text(monkeypatch, grade, answers):
    """Handler contract only: in-memory API, permission review and LCD doubles.

    This does not exercise ASR, model grading, a database, an actual speaker or
    a device. The stateful API rejects missing/stale modes and advancing an
    unanswered question, so the test checks the real handler's whole exchange.
    """
    from copy import deepcopy
    from core.utils import child_safety

    c = conn()
    runs, turns, display_acks = {}, [], []

    def lesson_response(run, simple=False):
        step = run['cursor']
        question = f'{grade}年级验证课程第{step + 1}题'
        return {'handled': True, 'reply': '简单讲解' if simple else question,
                'mode': {'kind': 'lesson', 'runId': run['id'], 'stepIndex': step},
                'card': {'id': f"{run['id']}-{step}", 'runId': run['id'],
                         'stepIndex': step, 'title': '当前问题', 'pages': [question]}}

    async def request(_conn, endpoint, body):
        if endpoint == 'displayed':
            run = runs[body['runId']]
            assert run['status'] == 'ACTIVE' and body['stepIndex'] == run['cursor']
            display_acks.append((run['id'], run['cursor']))
            return {'saved': True}
        assert endpoint == 'turn' and body['source'] == 'TEXT'
        text = body['text']
        turns.append(text)
        if text in {'开始学习', '开始复习'}:
            purpose = 'NEW' if text == '开始学习' else 'REVIEW'
            if purpose == 'REVIEW':
                assert runs['a' * 32]['status'] == 'COMPLETED'
            run_id = ('a' if purpose == 'NEW' else 'b') * 32
            assert run_id not in runs
            runs[run_id] = {'id': run_id, 'purpose': purpose, 'cursor': 0,
                            'status': 'ACTIVE', 'answers': []}
            return lesson_response(runs[run_id])
        if text == '请帮我继续今天的复习吧':
            assert body['mode'] == {}
            run = runs['b' * 32]
            assert run['status'] == 'ACTIVE'
            return lesson_response(run)
        mode = body['mode']
        run = runs[mode['runId']]
        assert run['status'] == 'ACTIVE' and mode['stepIndex'] == run['cursor']
        if text == '讲简单一点':
            assert run['answers'] == []
            return lesson_response(run, simple=True)
        if text == '下一题':
            assert len(run['answers']) == run['cursor'] + 1
            run['cursor'] += 1
            if run['cursor'] == len(answers):
                run['status'] = 'COMPLETED'
                return {'handled': True, 'reply': '本次课程完成，回答已保留。', 'mode': {}}
            return lesson_response(run)
        assert text == answers[run['cursor']]
        assert len(run['answers']) == run['cursor']
        run['answers'].append({'content': text, 'source': body['source']})
        return {'handled': True, 'reply': '回答已保存。', 'mode': dict(mode)}

    monkeypatch.setattr(edu, '_request', AsyncMock(side_effect=request))
    monkeypatch.setattr(edu, '_rpc', AsyncMock(return_value=True))
    monkeypatch.setattr(child_safety, 'review', AsyncMock(return_value={'allowed': True}))
    monkeypatch.setattr(edu.learning_trace, 'record', AsyncMock())

    async def turn(text):
        policy = await edu.prepare_education_turn(c, text, source='TEXT')
        assert policy and policy['educationReply'] and not policy['record']
        assert policy['inputText'] == text
        assert not policy.get('superseded')
        return policy

    for purpose, start in [('NEW', '开始学习'), ('REVIEW', '开始复习')]:
        await turn(start)
        run_id = c.education_mode['runId']
        await turn('讲简单一点')
        assert c.last_education_card['pages'] == [f'{grade}年级验证课程第1题']
        for index, answer in enumerate(answers):
            await turn(answer)
            assert c.education_mode['stepIndex'] == index
            if purpose == 'REVIEW' and index == 0:
                # A new connection has no local mode; an explicit resume must
                # reach the API without generating another review run.
                c.education_mode = {}
                await turn('请帮我继续今天的复习吧')
                assert c.education_mode['runId'] == run_id
            await turn('下一题')
        assert c.education_mode == {} and c.last_education_card is None
        assert runs[run_id]['status'] == 'COMPLETED'
        if purpose == 'NEW':
            original_new = deepcopy(runs[run_id])
    assert len(runs) == 2 and runs['a' * 32] == original_new
    assert [[item['content'] for item in run['answers']] for run in runs.values()] == [answers, answers]
    assert all(item['source'] == 'TEXT' for run in runs.values() for item in run['answers'])
    assert turns.count('开始学习') == turns.count('开始复习') == 1
    assert len(display_acks) == 9
