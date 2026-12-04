"""Explicit learning modes, independent of psychological observation and shared chat memory."""
import asyncio
import base64
import json
import hashlib
import io
import os
from pathlib import Path
import re
import tempfile
import uuid
import wave
from urllib.parse import urlsplit

import httpx
from core.utils.education_audio import cache_demo, local_cue, resume_demo
from core.utils.education_words import valid_word, normalize_word, audio_token
from core.utils.learning_intents import learning_candidate, learning_action, normalize_learning, reading_intent
from core.utils.learning_trace import learning_trace
from core.utils import local_english
from core.utils.english_lookup import WORDS as ENGLISH_STUDY_WORDS, SHORT_ENGLISH_CHAT, short_ambiguous_word, english_audio_kind, dictionary_diagram_kind, validated_english_candidate

EXPLICIT = re.compile(
    r"^(?:请)?(?:帮我)?(?:查一下|查查|查字|查词|查询|查|开始今天的课程|开始学习|开始上课|继续学习|"
    r"学习(?:拼音|拼读|语文|数学|英语)|推荐.{0,12}书|阅读|读(?:第|唐诗|纸船|图书馆|把问题|The)|"
    r"(?:(?:英文)?(?:单词|字母))?[a-zA-Z][a-zA-Z'’-]{0,63}(?:的?(?:怎么|如何)(?:拼写|拼读|发音|拼|读)|的?(?:拼写|拼读|发音))|(?:看)?(?:笔顺过程图|笔画过程图|重播笔顺|再看笔顺|"
    r"分步笔顺|逐笔示意)|加入复习|听单词发音|听拼写|听拼读)"
)
BOOKSHELF_ASR_ALIAS = re.compile(r"打开书[觉降](?:吧)?")
ACTIVITY_START = re.compile(r"(?:请)?(?:猜谜语|猜个谜语|玩猜谜语|来个谜语|(?:给我|帮我)?出(?:一)?个谜语)(?:吧)?")
ENGLISH_WITH_MEANING = re.compile(r"^(?:英文)?(?:单词)?([a-zA-Z][a-zA-Z'’-]{0,63})[，, ]*[\u4e00-\u9fff]{1,10}[。！？?!]*$")
ENGLISH_LEARNING_CUE = re.compile(r'怎么.{0,3}(?:拼写|拼读|发音|读|拼|写)|如何.{0,3}(?:拼写|拼读|发音|读)|的(?:拼写|拼读|发音)[。！？?!]*$|听(?:拼写|拼读|发音)|(?:拼写|拼读|发音)(?:一下|一遍)|(?:查|查询|查一下).*(?:单词|字母|英语|英文)')
ENGLISH_MEANING_QUESTION = re.compile(r'^(?:不是[，, ]*是|不是[，, ]*(?:我说的是|我是说)|我说的是|我是说)?(?:请)?(?:帮我)?[\u4e00-\u9fff]{1,16}?(?:(?:(?:的|用)(?:英文|英{1,2}语)(?:单词)?|的单词)(?:怎么|如何)(?:拼写|拼读|拼毒|发音|写|读|说)|(?:怎么|如何)(?:拼写|拼读|拼毒))(?:呢|呀|啊|吧|吗|来着)?[。！？?!]*$')
NAMED_ENGLISH_MEANING_QUESTION = re.compile(
    r'^(?:请)?(?:帮我)?(?:英文|英语)(?:单词)?[，,\s]*[\u4e00-\u9fff]{1,16}?[，,\s]*'
    r'(?:怎么|如何)(?:拼写|拼读|发音|写|读|说)(?:呢|呀|啊|吧|吗|来着)?[。！？?!]*$')
CHARACTER_QUESTION = re.compile(
    r"^(?!我(?:们)?的|你(?:们)?的|他(?:们)?的|她(?:们)?的|孩子的)"
    r"(?:请)?(?:帮我)?(?:(?:[\u4e00-\u9fff]字|这个字|这一个字)(?:怎么|的?(?:笔顺|笔画|拼音))"
    r"|日月[明名鸣](?:的[明名鸣])?(?:字)?(?:怎么|的?(?:笔顺|笔画|拼音))"
    r"|[\u4e00-\u9fff]{2,6}的[\u4e00-\u9fff](?:字)?(?:怎么|的?(?:笔顺|笔画|拼音))"
    r"|的名字(?:怎么|的?(?:笔顺|笔画|拼音)))"
)
CHARACTER_CORRECTION = re.compile(
    r"^(?:(?:不对|不是)[，, ]*)?(?:我说的是|我是说|我说|我要查的是|我查的是|是)"
    r"(?:日月[明名鸣](?:的[明名鸣])?|[\u4e00-\u9fff]{2,6}的[\u4e00-\u9fff])"
    r"(?:字)?(?:怎么(?:写|读|拼写|拼读)|的?(?:笔顺|笔画|拼音))?[。！？?!]*$"
)
HARDWARE = re.compile(r"音量|亮度|摄像头|相机|表情|动画|关机|待机|停止记录|暂停记录|恢复自动|"
    r"^(?:请)?(?:给我)?(?:播放|展示|切换|换成|做个|做一个)(?:浅色|深色)?"
    r"(?:开心|大笑|搞怪|难过|生气|哭泣|爱心|害羞|惊讶|震惊|思考|眨眼|耍酷|放松|美味|亲亲|自信|困倦|傻笑|困惑)")
ASSET_ROOT = Path(__file__).resolve().parents[2] / 'config/assets/education'
DISPLAY_ACK_TIMEOUT_SECONDS = 2.0


def learning_acknowledgement(conn, text, capture=None):
    if getattr(conn, 'education_mode', {}).get('awaitingEnglish'):
        return False
    if (not getattr(conn, 'read_config_from_api', False) or getattr(conn, 'need_bind', True)
            or getattr(conn, 'education_mode', {}).get('kind') not in {'dictionary', 'read', 'lesson'}):
        return False
    if isinstance(text, str) and text.lstrip().startswith('{'):
        try:
            text = json.loads(text).get('content', text)
        except (ValueError, TypeError, AttributeError):
            return False
    value = re.sub(r'[\s，,。.!！?？、]+', '', str(text))
    if getattr(conn,'education_mode',{}).get('kind')=='lesson':
        # An open answer can continue after a hesitation. Speaking a request
        # for a longer answer here talks over its actual beginning. Exact and
        # numeric lessons, and words such as "好", keep their answer routes.
        minimum=getattr(conn,'education_mode',{}).get('answerMinChars',0)
        return bool(type(minimum) is int and 2<=minimum<=8
                    and re.fullmatch(r'[嗯呃额唔]{1,3}|哦',value))
    if value == '没' and getattr(conn, 'education_mode', {}).get('kind') == 'read' and capture is not None:
        at = getattr(capture, 'captured_at', None)
        stopped = getattr(capture, 'playback_stopped_at', None)
        if getattr(capture, 'client_is_speaking', False) or (
                at is not None and stopped is not None and 0 <= at - stopped < .8):
            return True
    return bool(re.fullmatch(r'[嗯呃额唔]{1,3}|哦|好|好的|谢谢|谢谢你|知道了|明白了', value))


def incomplete_spoken_lesson_answer(conn, text, capture=None):
    """Do not interrupt an open-question explanation with an invalid fragment.

    The minimum comes from the authenticated lesson, never an ASR confidence
    guess. Exact/numeric questions and complete commands retain their routes.
    """
    mode=getattr(conn,'education_mode',{})
    minimum=mode.get('answerMinChars',0)
    captured_minimum=getattr(capture,'lesson_answer_min_chars',0)
    if type(captured_minimum) is int and 2<=captured_minimum<=8:
        minimum=max(minimum if type(minimum) is int else 0,captured_minimum)
    if (not getattr(conn,'read_config_from_api',False) or getattr(conn,'need_bind',True)
            or not (getattr(conn,'client_is_speaking',False) or getattr(capture,'client_is_speaking',False))
            or mode.get('kind')!='lesson' or type(minimum) is not int or not 2<=minimum<=8):
        return False
    value=re.sub(r'[\s，,。.!！?？、]+','',str(text))
    if not 0<len(value)<minimum:
        return False
    from core.utils.speech_intents import pause_command,standby_command
    if (pause_command(value) or standby_command(value) or learning_candidate(value)
            or re.search(r'^(?:不|别|勿|没|算了)|谁|哪|怎|为什|什么|为何|吗|么',value)
            or value in {'下一题','下一步','上一题','上一步','继续','下一课','休息','先休息',
                         '退出','结束','提示','重听','重播','重复','慢一点'}):
        return False
    return True


def pronunciation_file(word, kind):
    if not isinstance(word, str) or not valid_word(word) or kind not in {'word', 'spell', 'phonics'}:
        return None
    path = ASSET_ROOT / f'{kind}-{word}.wav'
    if kind == 'word' and len(word) == 1:
        path = ASSET_ROOT / f'letter-{word}.wav'
    if path.is_file():
        return str(path)
    if kind != 'spell':
        return None
    temporary = None
    try:
        # A private, bounded cache of letter names; word/phonics are never guessed.
        cache = Path(tempfile.gettempdir()) / 'xiaozhi-education-spelling'
        cache.mkdir(mode=0o700, exist_ok=True)
        if cache.is_symlink():
            return None
        target = cache / ('spell-' + hashlib.sha256(word.encode('ascii')).hexdigest() + '.wav')
        if target.is_file() and not target.is_symlink():
            return str(target)
        frames, params = [], None
        for letter in word:
            with wave.open(str(ASSET_ROOT / f'letter-{audio_token(letter)}.wav'), 'rb') as clip:
                current = (clip.getnchannels(), clip.getsampwidth(), clip.getframerate())
                if params is None:
                    params = current
                if params != current or current[:2] != (1, 2) or clip.getnframes() > 32768:
                    return None
                frames.extend((clip.readframes(clip.getnframes()), b'\0' * (int(current[2] * .08) * 2)))
        pcm = b''.join(frames)
        if len(pcm) > 900000:
            return None
        with tempfile.NamedTemporaryFile(dir=cache, prefix='building-', suffix='.wav', delete=False) as handle:
            temporary = Path(handle.name)
        with wave.open(str(temporary), 'wb') as output:
            output.setnchannels(params[0]); output.setsampwidth(params[1]); output.setframerate(params[2])
            output.writeframes(pcm)
        os.replace(temporary, target)
        for old in sorted(cache.glob('spell-*.wav'), key=lambda item: item.stat().st_mtime, reverse=True)[64:]:
            if old.parent == cache and re.fullmatch(r'spell-[a-f0-9]{64}\.wav', old.name):
                old.unlink(missing_ok=True)
        return str(target)
    except (OSError, wave.Error):
        return None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def allowed_pronunciation_url(value):
    try:
        if not isinstance(value, str) or len(value) > 2048:
            return False
        url = urlsplit(value)
        host = url.hostname or ''
        return (url.scheme == 'https' and not url.username and not url.password
                and url.port in (None, 443) and not url.fragment
                and (host == 'api.dictionaryapi.dev' or host.endswith('.wikimedia.org')
                     or host.endswith('.gstatic.com')))
    except ValueError:
        return False


async def online_pronunciation_file(url):
    """Bounded public dictionary audio only; redirects and arbitrary hosts are rejected."""
    if not allowed_pronunciation_url(url):
        return None
    temporary = None
    try:
        suffix = Path(urlsplit(url).path).suffix.lower()
        magic = {'.mp3': (b'ID3', b'\xff'), '.wav': (b'RIFF',), '.ogg': (b'OggS',)}
        if suffix not in magic:
            return None
        cache = Path(tempfile.gettempdir()) / 'xiaozhi-education-pronunciation'
        cache.mkdir(mode=0o700, exist_ok=True)
        if cache.is_symlink():
            return None
        target = cache / ('word-' + hashlib.sha256(url.encode()).hexdigest() + suffix)
        if target.is_file() and not target.is_symlink() and target.stat().st_size <= 524288:
            return str(target)
        async with httpx.AsyncClient(timeout=httpx.Timeout(4, connect=2), trust_env=False,
                                     follow_redirects=False) as client:
            async with client.stream('GET', url) as response:
                if response.status_code != 200 or not response.headers.get('content-type', '').startswith('audio/'):
                    return None
                raw = bytearray()
                async for block in response.aiter_bytes(chunk_size=16384):
                    raw.extend(block)
                    if len(raw) > 524288:
                        return None
        if not any(raw.startswith(prefix) for prefix in magic[suffix]):
            return None
        def valid_clip():
            try:
                from pydub import AudioSegment
                clip = AudioSegment.from_file(io.BytesIO(raw), format=suffix[1:])
                return 0 < len(clip) <= 10000 and clip.channels in (1, 2) and 8000 <= clip.frame_rate <= 96000
            except Exception:
                return False
        if not await asyncio.to_thread(valid_clip):
            return None
        with tempfile.NamedTemporaryFile(dir=cache, prefix='building-', suffix=suffix, delete=False) as handle:
            temporary = Path(handle.name); handle.write(raw)
        os.replace(temporary, target)
        for old in sorted(cache.glob('word-*.*'), key=lambda item: item.stat().st_mtime, reverse=True)[64:]:
            if old.parent == cache and re.fullmatch(r'word-[a-f0-9]{64}\.(?:wav|mp3|ogg)', old.name):
                old.unlink(missing_ok=True)
        return str(target)
    except (OSError, httpx.HTTPError, ValueError):
        return None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


async def _request(conn, endpoint, body):
    config = conn.config.get('manager-api', {})
    base, secret = str(config.get('url', '')).rstrip('/'), config.get('secret')
    if not base or not secret:
        raise ValueError('EDUCATION_CONFIGURATION_UNAVAILABLE')
    async with httpx.AsyncClient(timeout=httpx.Timeout(38, connect=1), trust_env=False) as client:
        response = await client.post(base + '/education/runtime/' + endpoint, json=body,
                                     headers={'Authorization': 'Bearer ' + secret})
        response.raise_for_status()
        envelope = response.json()
        if envelope.get('code') != 0:
            raise ValueError('EDUCATION_REQUEST_FAILED')
        return envelope.get('data')


async def _reading_request(conn, endpoint, reading):
    return await asyncio.wait_for(_request(conn, endpoint, {**reading, 'mac': conn.device_id}), 1.5)


async def save_reading_position(conn, position):
    for delay in (0, .25, .75):
        if delay:
            await asyncio.sleep(delay)
        try:
            return await _reading_request(conn, 'reading-position', position)
        except (asyncio.TimeoutError, httpx.TransportError):
            continue
        except httpx.HTTPStatusError as error:
            if error.response.status_code in (408, 429) or error.response.status_code >= 500:
                continue
            return None
        except ValueError:
            return None
    return None


def stop_reading_access(conn):
    conn.reading_access = None
    task = getattr(conn, 'reading_access_task', None)
    if task is not None and not task.done() and task is not asyncio.current_task():
        task.cancel()


async def _watch_reading_access(conn, reading):
    from core.handle.abortHandle import handleAbortMessage
    from core.handle.sendAudioHandle import send_display_message
    transient_failures = 0
    while getattr(conn, 'reading_access', None) is reading:
        denied = False
        try:
            status = await _reading_request(conn, 'reading-access', reading)
            if status.get('allowed') is True:
                transient_failures = 0
                await asyncio.sleep(1)
                continue
            denied = status.get('allowed') is False
        except (asyncio.TimeoutError, httpx.HTTPError, ValueError, AttributeError):
            pass
        if not denied and transient_failures == 0:
            transient_failures += 1
            await asyncio.sleep(0.25)
            continue
        if getattr(conn, 'reading_access', None) is reading:
            mode = getattr(conn, 'education_mode', {})
            conn.reading_access = None
            conn.education_mode = {}
            conn.education_suspended_mode = mode if not denied and mode.get('kind') == 'read' else {}
            conn.last_education_card = None
            saved_mode = getattr(conn, 'pet_saved_mode', {})
            if saved_mode.get('kind') in {'read', 'read-paused', 'library', 'book-confirm', 'book-options'}:
                conn.pet_saved_card = None
                conn.pet_saved_mode = {}
            await handleAbortMessage(conn)
            if getattr(conn, 'reading_access', None) is None:
                await _rpc(conn, 'self.education.clear_card', {})
                if getattr(conn, 'reading_access', None) is None:
                    await send_display_message(conn, '这本书已无法阅读，请重新打开书架。' if denied else
                                               '阅读服务暂时无法确认权限，请稍后说继续阅读。')
        return


async def finish_reading_delivery(conn, sentence_id):
    delivery = getattr(conn, 'reading_delivery', None)
    if not delivery or delivery['sentence'] != sentence_id:
        return
    flow = getattr(conn, 'audio_flow_control', {})
    if (delivery.get('failed') or flow.get('sentence_id') != sentence_id or not flow.get('packet_count')
            or getattr(conn, 'reading_access', None) is not delivery['access']):
        conn.reading_delivery = None
        return
    position = dict(delivery['position'])
    card = delivery.get('card')
    if card and card.get('readingSync'):
        if not await reading_playback_confirmed(conn, card, sentence_id, delivery['access']):
            if getattr(conn, 'reading_delivery', None) is delivery:
                conn.reading_delivery = None
            return
        position['completed'] = position.get('last') is True
    if getattr(conn, 'reading_delivery', None) is not delivery:
        return
    conn.reading_delivery = None
    result = await save_reading_position(conn, position)
    if result is None:
        conn.logger.bind(tag=__name__).warning('Reading bookmark could not be confirmed after playback')
        if conn.sentence_id == sentence_id and not getattr(conn, 'client_abort', False):
            from core.handle.sendAudioHandle import send_display_message
            await send_display_message(conn, '书签同步暂未确认，请稍后继续阅读。')
    if (isinstance(result, dict) and result.get('saved') and conn.sentence_id == sentence_id
            and getattr(conn, 'reading_access', None) is delivery['access']):
        conn.education_mode = {**conn.education_mode, 'revision': result['revision']}


async def reading_playback_confirmed(conn, card, sentence_id, access=None):
    for _ in range(6):
        try:
            confirmed = await asyncio.wait_for(_rpc(conn, 'self.education.get_card_status', {}), timeout=0.6)
        except asyncio.TimeoutError:
            confirmed = False
        if (conn.sentence_id != sentence_id or conn.client_abort
                or (access is not None and getattr(conn, 'reading_access', None) is not access)):
            return False
        receipt = getattr(conn, 'education_display_receipt', {})
        if (confirmed and receipt.get('cardId') == card['id'] and receipt.get('readingSync') is True
                and receipt.get('readingPage') == len(card['pages']) - 1
                and receipt.get('audioState') == 'completed'):
            return True
        await asyncio.sleep(0.2)
    return False


class PronunciationUnavailable(ValueError):
    def __init__(self, status):
        super().__init__('EDUCATION_AUDIO_UNAVAILABLE')
        self.status = status if isinstance(status,str) and status in {'UNAVAILABLE', 'BUSY', 'RETRYABLE_ERROR'} else 'RETRYABLE_ERROR'


async def shared_pronunciation(conn, audio):
    demo = await asyncio.wait_for(_request(conn, 'pronunciation', {'word':audio.get('word'), 'kind':audio.get('kind')}), timeout=5)
    if isinstance(demo, dict) and demo.get('available') is False:
        raise PronunciationUnavailable(demo.get('status'))
    return await asyncio.to_thread(cache_demo, demo, audio.get('word'), audio.get('kind'))


def _current(conn, generation):
    stopped = getattr(conn, 'stop_event', None)
    return (generation == getattr(conn, 'education_generation', 0)
            and not (stopped is not None and stopped.is_set()))


def _superseded():
    # No executor/TTS action: a late old task must not invalidate the new reply.
    return {'protected': True, 'record': False, 'silent': True,
            'educationReply': True, 'superseded': True}


def _acknowledge_pet_card(conn, name, expected_id):
    if name == 'self.education.clear_card' or (name == 'self.education.show_card'
            and expected_id != getattr(conn, 'pet_visible_challenge', '')):
        conn.pet_visible_challenge = ''
        conn.pet_card_active = False


async def clear_before_owner_reply(conn, segment):
    """Order the LCD command before STT on the same socket, without holding audio for its ACK."""
    from core.utils.device_diagnostics import diagnostic
    loop = asyncio.get_running_loop()
    sent = asyncio.Event()
    started = loop.time()
    generation = getattr(conn, 'pet_input_generation', 0)
    previous = getattr(conn, 'owner_clear_task', None)
    if previous is not None and not previous.done():
        previous.cancel()
    async def clear():
        try:
            await _rpc(conn, 'self.education.clear_card', {}, _dispatched=sent, _input_generation=generation)
        finally:
            sent.set()
            diagnostic(conn, 'owner_elapsed', segment, 'screenWaitMs', (loop.time()-started)*1000)
    task = conn.owner_clear_task = asyncio.create_task(clear())
    # Also wakes if canceled before the coroutine gets its first timeslice.
    task.add_done_callback(lambda done: sent.set())
    try:
        await sent.wait()
    except asyncio.CancelledError:
        task.cancel()
        raise


async def _rpc(conn, name, arguments, *, _deadline=None, _dispatched=None, _input_generation=None):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 4 if _deadline is None else _deadline
    generation = getattr(conn,'education_generation',0)
    if not _current(conn,generation):
        return False
    if name in {'self.education.show_card', 'self.education.clear_card'}:
        conn.education_screen_revision = getattr(conn, 'education_screen_revision', 0) + 1
        conn.education_clear_confirmed = False
    screen_revision = getattr(conn, 'education_screen_revision', 0)
    if name in {'self.education.show_card','self.education.get_card_status'}:
        conn.education_display_receipt={}
    client = getattr(conn, 'mcp_client', None)
    if client is None:
        conn.education_rpc_status = 'NO_CLIENT'
        return False
    request_id, registered = None, False
    try:
        ready = await client.is_ready()
        if not _current(conn,generation):
            return False
        if not ready:
            conn.education_rpc_status = 'INITIALIZING'
            return False
        request_id = await client.get_next_id()
        if not _current(conn,generation):
            return False
        future = asyncio.get_running_loop().create_future()
        await client.register_call_result_future(request_id, future)
        registered = True
        if not _current(conn,generation):
            return False
        if _dispatched is not None and (_input_generation != getattr(conn,'pet_input_generation',0)
                or screen_revision != getattr(conn,'education_screen_revision',0)):
            return False
        await conn.websocket.send(json.dumps({'type': 'mcp', 'payload': {
            'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments}}}, ensure_ascii=False))
        if _dispatched is not None:
            _dispatched.set()
        result = await asyncio.wait_for(future, timeout=max(0, deadline-loop.time()))
        if name == 'self.education.clear_card' and screen_revision != getattr(conn,'education_screen_revision',0):
            return False
        if not _current(conn,generation):
            return False
        if not isinstance(result, dict) or result.get('isError'):
            conn.education_rpc_status = 'DEVICE_ERROR'
            return False
        accepted = False
        expected_id = None
        if name == 'self.education.show_card':
            try:
                expected_id = json.loads(arguments['card']).get('id')
            except (ValueError,KeyError,TypeError):
                pass
        for item in result.get('content', []):
            if not isinstance(item,dict) or item.get('type')!='text':
                continue
            if item.get('text')=='true':
                accepted=True
                conn.education_display_receipt={'status':'LEGACY_ACK'}
                continue
            try:
                receipt=json.loads(item.get('text',''))
                if (isinstance(receipt,dict) and receipt.get('accepted') is True
                        and receipt.get('visualKind') in {'english','pinyin','stroke','text','food'}
                        and isinstance(receipt.get('cardId'),str)
                        and (expected_id is None or receipt['cardId']==expected_id)):
                    accepted=True
                    conn.education_display_receipt={key:receipt[key] for key in
                        ('cardId','visualKind','word','kind','audioState','positionMs','durationMs','readingSync','readingPage',
                         'lcdReady','renderRevision','presentedRevision','lcdFlushCount') if key in receipt}
            except (ValueError,TypeError):
                pass
        # A queued frame is not yet on the LCD. Older firmware has no lcdReady
        # field and keeps its existing acknowledgement behavior.
        if (accepted and name == 'self.education.show_card'
                and conn.education_display_receipt.get('lcdReady') is False):
            while loop.time() < deadline:
                await asyncio.sleep(min(.08, max(0, deadline-loop.time())))
                ready = await _rpc(conn, 'self.education.get_card_status', {}, _deadline=deadline)
                if not _current(conn,generation):
                    return False
                current = conn.education_display_receipt
                if ready and current.get('cardId') == expected_id and current.get('lcdReady') is True:
                    conn.education_rpc_status = 'CONFIRMED'
                    _acknowledge_pet_card(conn, name, expected_id)
                    return True
                if ready and current.get('cardId') != expected_id:
                    conn.education_rpc_status = 'DEVICE_REJECTED'
                    return False
                if conn.education_rpc_status in {'DEVICE_ERROR','RPC_ERROR','NO_CLIENT','INITIALIZING'}:
                    return False
            conn.education_rpc_status = 'RENDER_TIMEOUT'
            return False
        conn.education_rpc_status = 'CONFIRMED' if accepted else 'DEVICE_REJECTED'
        if accepted:
            if name == 'self.education.clear_card' and screen_revision == getattr(conn, 'education_screen_revision', 0):
                conn.education_clear_confirmed = True
            _acknowledge_pet_card(conn, name, expected_id)
        return accepted
    except asyncio.TimeoutError:
        if _current(conn,generation):
            conn.education_rpc_status = 'TIMEOUT'
        return False
    except Exception:
        if _current(conn,generation):
            conn.education_rpc_status = 'RPC_ERROR'
        return False
    finally:
        if registered:
            await client.cleanup_call_result(request_id)


def _complete_screen_pages(pages):
    """Keep native-compatible pages whole; reject unrepresentable content."""
    if not isinstance(pages, list):
        return []
    if len(pages) > 8:
        return None
    try:
        values = [str(page) for page in pages]
        return values if all('\0' not in page and len(page.encode('utf-8')) <= 400 for page in values) else None
    except UnicodeError:
        return None


def bounded_card(card):
    """Only screen fields, never answers, book files, credentials or arbitrary actions."""
    if not isinstance(card, dict):
        return {}
    value = {key: str(card.get(key, ''))[:300] for key in
             ('id', 'title', 'text', 'detail', 'pinyin', 'asciiPinyin', 'word', 'language', 'meaningZh')}
    if card.get('englishMode') in {'overview', 'word', 'spell', 'phonics'}:
        value['englishMode'] = card['englishMode']
    if card.get('englishLesson') is True:
        value['englishLesson'] = True
    for key in ('visualKind','chineseMode','character','wordPinyin','teachingNote','teachingType'):
        if isinstance(card.get(key), str):
            value[key] = card[key][:200]
    for key in ('canPhonics','canSpell','canWordAudio','canPinyinAudio','canStroke'):
        if type(card.get(key)) is bool:
            value[key] = card[key]
    for key in ('characterIndex','characterCount'):
        if type(card.get(key)) is int and 0 <= card[key] <= 16:
            value[key] = card[key]
    diagram = card.get('pinyinDiagram')
    if isinstance(diagram, dict):
        value['pinyinDiagram'] = {key:str(diagram[key])[:40] for key in
            ('syllable','base','initial','final','kind','toneLabel','key','note') if isinstance(diagram.get(key), str)}
        if type(diagram.get('tone')) is int and 1 <= diagram['tone'] <= 5:
            value['pinyinDiagram']['tone'] = diagram['tone']
    if isinstance(card.get('phonemes'), list):
        value['phonemes'] = [str(phone)[:16] for phone in card['phonemes'][:16]]
    positions=card.get('graphemePositions')
    if isinstance(positions,list) and len(positions)<=16:
        if any(not isinstance(group,list) or len(group)>32 or
               any(type(n) is not int or not 0<=n<len(value['word']) for n in group) for group in positions):
            return {}
        value['graphemePositions']=positions
    image = card.get('illustrationData')
    if image is not None:
        try:
            raw = base64.b64decode(image, validate=True) if isinstance(image,str) and len(image)==8364 else b''
            checksum = 2166136261
            for byte in raw:
                checksum = ((checksum ^ byte)*16777619) & 0xffffffff
            if len(raw)!=6272 or card.get('illustrationHash') != format(checksum,'08x'):
                return {}
            value.update(illustrationData=image,illustrationHash=card['illustrationHash'])
        except (ValueError,TypeError):
            return {}
    value['title'] = value['title'][:80]
    timeout = card.get('autoCloseMs', 0)
    if type(timeout) is int and 1000 <= timeout <= 120000:
        value['autoCloseMs'] = timeout
    pages = _complete_screen_pages(card.get('pages', []))
    if pages is None:
        return {}
    value['pages'] = pages
    if card.get('reading') is True and value['pages']:
        start = card.get('startScreen', 0)
        if type(start) is int and 0 <= start < len(value['pages']):
            value.update(reading=True, startScreen=start)
    medians = card.get('medians')
    strokes = []
    if isinstance(medians, list) and len(medians) <= 48:
        for stroke in medians:
            if not isinstance(stroke, list) or not 1 <= len(stroke) <= 128:
                return {}
            points = []
            for point in stroke:
                if (not isinstance(point, list) or len(point) != 2
                        or any(type(n) not in (int, float) or not -128 <= n <= 1152 for n in point)):
                    return {}
                points.append([round(point[0]), round(point[1])])
            strokes.append(points[::max(1, (len(points) + 47) // 48)])
    # Pack coordinates to keep cJSON allocation bounded on the microcontroller.
    value['strokeData'] = '|'.join(','.join(f'{x}:{y}' for x, y in stroke) for stroke in strokes)
    phonics = card.get('phonics')
    value['phonics'] = [str(part)[:8] for part in phonics[:16]] if isinstance(phonics, list) else []
    foods = card.get('foods')
    if foods is not None:
        allowed = {'apple', 'strawberry', 'banana', 'watermelon', 'grape', 'pear',
                   'bread', 'cookie', 'pudding', 'cake'}
        if not isinstance(foods, list) or not 1 <= len(foods) <= 10:
            return {}
        seen, items = set(), []
        for item in foods:
            if (not isinstance(item, dict) or not isinstance(item.get('id'), str) or item['id'] not in allowed
                    or item['id'] in seen or type(item.get('quantity')) is not int
                    or not 0 <= item['quantity'] <= 999999):
                return {}
            seen.add(item['id'])
            items.append({'id': item['id'], 'quantity': item['quantity']})
        value['foods'] = items
    if card.get('strokeView') == 'steps':
        value['strokeView'] = 'steps'
    if len(json.dumps(value, ensure_ascii=False).encode('utf-8'))>16384:
        for key in ('illustrationData','illustrationHash'):
            value.pop(key,None)
    return value if len(json.dumps(value, ensure_ascii=False).encode('utf-8')) <= 16384 else {}


async def prepare_education_turn(conn, text, source='AUDIO', recognition=None):
    if not getattr(conn, 'read_config_from_api', False) or getattr(conn, 'need_bind', True):
        return None
    # The first voiceprint-labelled turn retains its wrapper for ordinary chat.
    # Learning intents need the actual utterance, without speaker metadata.
    if isinstance(text, str) and text.lstrip().startswith('{'):
        try:
            envelope = json.loads(text)
            if isinstance(envelope, dict) and isinstance(envelope.get('content'), str):
                text = envelope['content']
        except (ValueError, TypeError):
            pass
    reading_command = normalize_learning(text)
    bookshelf_alias = source == 'AUDIO' and BOOKSHELF_ASR_ALIAS.fullmatch(reading_command)
    if bookshelf_alias:
        reading_command = '打开书架'
    mode = getattr(conn, 'education_mode', {})
    reading_action = reading_intent(reading_command if bookshelf_alias else text)
    if not mode and reading_action in {'resume','next','previous','replay','replayLast','finished',
                                       'nextScreen','previousScreen','nextPage','previousPage','explain','restart'}:
        suspended = getattr(conn, 'education_suspended_mode', {})
        if suspended.get('kind') == 'read' or (reading_action == 'resume' and suspended.get('kind') == 'read-paused'):
            mode = suspended
            conn.education_interrupted = True
    if reading_action == 'readingQuestion' and mode.get('kind') != 'read':
        reading_action = None
    if (mode.get('kind') == 'read' and (reading_action in {'nextScreen','previousScreen','nextPage','previousPage','pause'}
        or (reading_action == 'resume' and getattr(conn, 'education_interrupted', False)))):
        card = getattr(conn, 'last_education_card', None)
        if card and card.get('reading') and await _rpc(conn, 'self.education.get_card_status', {}):
            receipt = getattr(conn, 'education_display_receipt', {})
            if receipt.get('cardId') == card.get('id') and type(receipt.get('readingPage')) is int:
                mode = {**mode, 'screen': receipt['readingPage']}
    if reading_action == 'cancelledTitle' and not mode and '《' not in text:
        reading_action = None
    if reading_action == 'cancelled' or (reading_action == 'cancelledTitle' and mode.get('kind') != 'book-confirm'):
        return {'protected': True, 'record': False, 'silent': True,
                'educationReply': True, 'preservePlayback': True}
    if learning_acknowledgement(conn, text):
        await learning_trace.record(conn, text, source, mode, 'LEARNING_ACKNOWLEDGEMENT')
        return {'protected': True, 'record': False, 'silent': True,
                'educationReply': True, 'preservePlayback': True}
    # Even a hardware or ordinary-chat turn supersedes an awaiting lookup.
    # Publish this before either fast path, including when its mode is empty.
    conn.education_generation = getattr(conn, 'education_generation', 0) + 1
    generation = conn.education_generation
    if not _current(conn, generation):
        return _superseded()
    from core.utils.speech_intents import pause_command
    if mode and pause_command(text, early=True):
        # A confirmed stop remains a playback control if inference finishes
        # just after the last packet. Do not reinterpret it as a book title,
        # a lesson answer, or a request for another spoken prompt.
        await learning_trace.record(conn, text, source, mode, 'PAUSED_EDUCATION')
        return ({'protected':True,'record':False,'silent':True,'educationReply':True,
                 'preservePlayback':True} if _current(conn,generation) else _superseded())
    standalone_word = normalize_word(re.sub(r'[\s。.!！?？]+$', '', str(text)))
    # The authoritative dictionary checks its full local pronunciation lexicon.
    # This routing gate must not restrict cold-session lookups to 22 pictures.
    standalone_english = bool(valid_word(standalone_word) and ' ' not in standalone_word
                              and standalone_word not in SHORT_ENGLISH_CHAT)
    natural_english = bool(ENGLISH_LEARNING_CUE.search(text) and re.search(r"[a-zA-Z][a-zA-Z'’-]{0,63}", text))
    named_word = ENGLISH_WITH_MEANING.fullmatch(text)
    paired_english = bool(named_word and named_word.group(1).lower() in ENGLISH_STUDY_WORDS)
    candidate = recognition.get('englishCandidate') if isinstance(recognition, dict) else None
    short_candidate = (isinstance(candidate, dict) and candidate.get('scope') == 'short' and short_ambiguous_word(text))
    english_candidate = validated_english_candidate(candidate, source)
    english_uncertain = bool(source == 'AUDIO' and isinstance(recognition, dict) and recognition.get('englishUncertain') is True)
    if not mode and not (learning_candidate(text) or reading_action or learning_action('storyStart', text) or ACTIVITY_START.fullmatch(reading_command) or EXPLICIT.search(text) or CHARACTER_QUESTION.search(text) or CHARACTER_CORRECTION.fullmatch(text) or standalone_english or natural_english or paired_english or english_candidate or english_uncertain or english_audio_kind(text) or dictionary_diagram_kind(text) or ENGLISH_MEANING_QUESTION.fullmatch(text) or NAMED_ENGLISH_MEANING_QUESTION.fullmatch(text)):
        await learning_trace.record(conn, text, source, mode, 'NOT_LEARNING_INTENT')
        return None if _current(conn, generation) else _superseded()
    # Preserve the existing, separately authorized hardware path.
    from core.utils.device_control_context import setting_candidate
    lexical_request=learning_candidate(text) and re.search(r'字|词|笔顺|笔画|拼写|拼读|拼音|怎么写',normalize_learning(text))
    if (HARDWARE.search(text) or setting_candidate(text)) and not lexical_request and not re.search(r'停止学习记录|暂停学习记录', text):
        if re.search(r'关机|待机', text) and mode:
            conn.education_mode = {}
            # The device clears the overlay on idle; never delay a hardware command for UI RPC.
        await learning_trace.record(conn, text, source, mode, 'HARDWARE')
        return None if _current(conn, generation) else _superseded()
    body = {'mac': conn.device_id, 'text': (reading_command if bookshelf_alias else text)[:1000], 'eventId': uuid.uuid4().hex,
            'mode': mode, 'source': source, 'interrupted': bool(getattr(conn, 'education_interrupted', False))}
    if english_candidate:
        body['englishCandidate'] = english_candidate
        if short_candidate:
            body['englishCandidate']['scope'] = 'short'
    if english_uncertain:
        body['englishUncertain'] = True
    try:
        result = await _request(conn, 'turn', body)
        if not _current(conn, generation):
            return _superseded()
        if not isinstance(result, dict) or not result.get('handled'):
            pause_requested = isinstance(result, dict) and result.get('pauseEducation')
            # An unrecognized microphone turn does not dismiss a page that was
            # already confirmed on the LCD. Keep its context/access watcher so
            # the child can retry or ask about it. Explicit exits, new handled
            # activities and permission withdrawal retain their normal paths.
            from core.utils.s31_streaming_input import standalone_question
            new_topic = (mode.get('kind') == 'dictionary' and getattr(conn, 's31_quality_session', False)
                         and standalone_question(text))
            keep_page = (not new_topic and source == 'AUDIO' and mode.get('kind') in {'dictionary', 'read'}
                         and bool(getattr(conn, 'last_education_card', None)) and not pause_requested)
            if not keep_page and (mode.get('kind') in {'dictionary', 'read', 'library', 'book-confirm'} or pause_requested) and _current(conn, generation):
                stop_reading_access(conn)
                await _rpc(conn, 'self.education.clear_card', {})
                if not _current(conn, generation):
                    return _superseded()
                conn.education_suspended_mode = mode
                conn.education_mode = {}
                conn.last_education_card = None
            await learning_trace.record(conn, text, source, mode, 'UNHANDLED', result)
            return None if _current(conn, generation) else _superseded()
        from core.handle.petHandle import text_allowed
        candidate_card = result.get('card', {})
        display_text = json.dumps({key: value for key, value in candidate_card.items() if key in {'title','text','pages','detail','meaningZh','definition','reading'}}, ensure_ascii=False) if isinstance(candidate_card, dict) else ''
        from core.utils.child_safety import review as review_content
        combined = str(result.get('reply', '')) + display_text
        approval = await review_content(conn, combined) if text_allowed(conn, combined) else {
            'allowed': False, 'decision': 'BLOCK', 'category': 'DANGER', 'reviewSource': 'LOCAL'}
        if not _current(conn, generation) or approval.get('superseded'):
            return _superseded()
        if approval.get('allowed') is not True:
            stop_reading_access(conn)
            await _rpc(conn, 'self.education.clear_card', {})
            if not _current(conn,generation):
                return _superseded()
            conn.last_education_card = None
            notice = approval.get('reply')
            if not isinstance(notice, str) or not notice.strip():
                notice = '这段内容不在当前设置的范围内，可以换一本书或换个安全的例子。'
            await learning_trace.record(conn, text, source, mode, 'CONTENT_REVIEW_DENIED', {'reply': notice})
            if not _current(conn,generation):
                return _superseded()
            return {'protected': True, 'record': False, 'educationReply': True,
                    'forcedReply': notice, 'reviewRejection': {**approval, 'reply': notice},
                    'reviewDirection': 'OUTPUT'}
        next_mode = result.get('mode')
        next_mode = next_mode if isinstance(next_mode, dict) else {}
        if next_mode.get('kind') == 'book-confirm' and candidate_card.get('id'):
            next_mode['promptReady'] = False
        reading = result.get('readingAccess')
        if isinstance(reading, dict):
            status = await _reading_request(conn, 'reading-access', reading)
            if not _current(conn, generation):
                return _superseded()
            if not isinstance(status, dict) or status.get('allowed') is not True:
                stop_reading_access(conn)
                conn.education_mode = {}
                await _rpc(conn, 'self.education.clear_card', {})
                return {'protected': True, 'record': False, 'educationReply': True,
                        'forcedReply': '这本书已不在当前书架上。'}
            stop_reading_access(conn)
            conn.reading_access = reading
            conn.reading_access_task = asyncio.create_task(_watch_reading_access(conn, reading))
        elif not (next_mode.get('kind') == 'read' and not candidate_card
                  and (getattr(conn, 'reading_access', None) or {}).get('bookId') == next_mode.get('bookId')):
            stop_reading_access(conn)
        from core.utils.child_safety import remember
        remember(conn, text, str(result.get('reply', '')) + display_text[:1000])
        conn.education_mode = next_mode
        if next_mode.get('kind') in {'read', 'library', 'book-confirm'} or reading_action in {'exit', 'rejectBook', 'cancelledTitle'}:
            conn.education_suspended_mode = {}
        conn.education_interrupted = False
        conn.monitor_protected = True
        conn.chat_history_conf = 0
        resume_position=None
        if result.get('resumeDemonstration'):
            previous_card=getattr(conn,'last_education_card',None)
            if await _rpc(conn,'self.education.get_card_status',{}):
                receipt=getattr(conn,'education_display_receipt',{})
                requested=result.get('pronunciation',{})
                if (previous_card and receipt.get('cardId')==previous_card.get('id')
                        and receipt.get('word')==requested.get('word') and receipt.get('kind')==requested.get('kind')
                        and receipt.get('audioState') in {'playing','paused'}):
                    resume_position=receipt.get('positionMs')
        card = bounded_card(result.get('card'))
        invalid_card=isinstance(candidate_card,dict) and bool(candidate_card.get('id')) and not card
        displayed = False
        if (card and card.get('id')) or invalid_card:
            if not hasattr(conn, 'education_display_lock'):
                conn.education_display_lock = asyncio.Lock()
            async with conn.education_display_lock:
                if _current(conn, generation):
                    if invalid_card:
                        await _rpc(conn,'self.education.clear_card',{})
                    else:
                        displayed = await _rpc(conn, 'self.education.show_card', {'card': json.dumps(card, ensure_ascii=False)})
            if not _current(conn, generation):
                return _superseded()
            receipt=getattr(conn,'education_display_receipt',{})
            if displayed and receipt.get('visualKind') and card.get('visualKind') and receipt['visualKind']!=card['visualKind']:
                displayed=False
            conn.last_education_card = card if displayed else None
            conn.logger.bind(tag=__name__).info('Learning screen: confirmed={}; rpc={}; strokes={}; pages={}',
                displayed, getattr(conn, 'education_rpc_status', 'UNKNOWN'), len(result.get('card', {}).get('medians') or []), len(card.get('pages', [])))
            if displayed and result.get('card', {}).get('runId'):
                try:
                    # The card is already rendered. A slow persistence request
                    # must not hold the lesson's spoken explanation for 38s.
                    # Await a bounded operation rather than accumulating background tasks.
                    await asyncio.wait_for(_request(conn, 'displayed', {'mac': conn.device_id,
                        'runId': result['card']['runId'], 'stepIndex': result['card']['stepIndex']}),
                        timeout=DISPLAY_ACK_TIMEOUT_SECONDS)
                except Exception:
                    conn.logger.bind(tag=__name__).warning('Learning display acknowledgement not persisted')
        elif not conn.education_mode or conn.education_mode.get('kind') == 'read-paused':
            await _rpc(conn, 'self.education.clear_card', {})
            conn.last_education_card = None
        if not _current(conn, generation):
            return _superseded()
        reply = str(result.get('reply', ''))[:1200]
        if invalid_card:
            if _complete_screen_pages(candidate_card.get('pages', [])) is None:
                reply='这段内容暂时无法在设备完整显示，请在学习中心查看完整内容。'
            else:
                reply='这次图示暂时无法显示。请重新查询，后台仍可查看词条；可以先听可用的示范音。'
        if card.get('id') and not displayed:
            reply += '这次设备页面没有确认显示，后台仍可查看内容。'
        policy = {'protected': True, 'record': False, 'educationReply': True,
                  'forcedReply': reply, 'inputText': str(result.get('inputText', body['text']))[:1000]}
        if result.get('silent') and displayed:
            policy['silent'] = True
            policy['preservePlayback'] = True
        if next_mode.get('kind') == 'book-confirm' and candidate_card.get('id'):
            policy['bookConfirmation'] = next_mode
        if displayed and card.get('reading') and receipt.get('readingSync') is True and (
                isinstance(reading, dict) or policy.get('bookConfirmation')):
            policy['readingCard'] = {**card, 'readingSync': True}
        if isinstance(reading, dict):
            policy['readingAccess'] = reading
            position = result.get('readingPosition')
            if displayed and isinstance(position, dict):
                if position.get('restart'):
                    saved = await save_reading_position(conn, {**position, 'operationId':uuid.uuid4().hex})
                    if not _current(conn, generation):
                        return _superseded()
                    if isinstance(saved, dict) and saved.get('saved'):
                        next_mode['revision'] = saved['revision']
                        position = {**position, 'revision':saved['revision'], 'restart':False}
                    elif isinstance(saved, dict):
                        stop_reading_access(conn)
                        conn.education_mode = {}
                        conn.last_education_card = None
                        await _rpc(conn, 'self.education.clear_card', {})
                        return {'protected':True,'record':False,'educationReply':True,
                                'forcedReply':'阅读位置已在另一端更新，请重新说从头读或继续阅读。'}
                policy['readingPosition'] = position
        audio = result.get('pronunciation')
        if isinstance(audio, dict):
            path, cue, unavailable = None, None, False
            try:
                path, cue = await shared_pronunciation(conn, audio)
            except PronunciationUnavailable as error:
                unavailable = error.status == 'UNAVAILABLE'
            except (ValueError, httpx.HTTPError, asyncio.TimeoutError):
                pass
            if path is None:
                path = pronunciation_file(audio.get('word'), audio.get('kind'))
                if path:
                    cue = local_cue(ASSET_ROOT, audio.get('word'), audio.get('kind'), path)
            if not _current(conn, generation):
                return _superseded()
            if path:
                if result.get('resumeDemonstration'):
                    continued, continued_cue=await asyncio.to_thread(resume_demo,path,cue,resume_position)
                    if continued:
                        path,cue=continued,continued_cue
                        policy['forcedReply']='接着上次的字母或组合继续听。'
                    else:
                        policy['forcedReply']='没有可确认的暂停位置，这次从头示范。'
                policy['educationAudioFile'] = path
                policy['educationAudioText'] = audio['word']
                if cue:
                    policy['englishDemoLocale'] = cue['locale']
                if cue and displayed and card.get('id'):
                    policy['educationAudioCue'] = {**cue, 'cardId': card['id']}
                    direct_audio = (audio.get('kind') in {'word','spell','phonics'}
                                    and english_audio_kind(text) == audio.get('kind')) or (
                                    audio.get('kind') == 'pinyin' and learning_action('pinyin',text))
                    if direct_audio and not result.get('resumeDemonstration'):
                        # A follow-up audio request starts the prepared file.
                        # Repeating the definition first adds a TTS dependency
                        # and can delay a short demo by an entire synthesis.
                        policy['forcedReply'] = ''
                        policy['educationNativeOnly'] = True
            else:
                policy['forcedReply'] = ('这个词的分组拼读暂时没有编排，可以先听单词发音和字母拼写。'
                                        if audio.get('kind') == 'phonics' and unavailable else
                                        '这次分组拼读示范音暂时没有加载成功，请稍后重试，也可以先听字母拼写。' if audio.get('kind') == 'phonics' else
                                        '这次拼音示范音暂时没有加载成功，可以稍后重试，先看组成和声调图。' if audio.get('kind')=='pinyin' else
                                        '这个示范音暂时没有取到，可以先听字母拼写，或看屏幕上的发音资料。')
        await learning_trace.record(conn, text, source, mode, 'HANDLED', result, displayed)
        return policy if _current(conn, generation) else _superseded()
    except Exception as error:
        if not _current(conn, generation):
            return _superseded()
        status = getattr(getattr(error, 'response', None), 'status_code', None)
        conn.logger.bind(tag=__name__).warning('Learning request did not complete: type={}; http={}; no fallback to shared child history', type(error).__name__, status)
        reply = '学习服务这次没有完成请求，进度已经保留。请稍后再试。'
        if mode.get('kind') == 'dictionary' and getattr(conn,'last_education_card',None):
            if not hasattr(conn,'education_display_lock'):
                conn.education_display_lock = asyncio.Lock()
            cleared = False
            try:
                async with conn.education_display_lock:
                    if _current(conn,generation):
                        cleared = await _rpc(conn,'self.education.clear_card',{})
            except Exception:
                pass
            if not _current(conn,generation):
                return _superseded()
            conn.last_education_card = None
            if not cleared:
                reply += '设备旧页面也未确认清除，暂时不要将旧图当成本次查询结果。'
        return {'protected': True, 'record': False, 'educationReply': True,
                'forcedReply': reply}
