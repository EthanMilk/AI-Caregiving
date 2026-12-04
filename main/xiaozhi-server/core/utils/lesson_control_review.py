"""Whole-audio agreement for lesson controls, never a child's numeric answer."""
from array import array
import re
import sys
from core.utils.learning_command_review import compact
from core.utils.learning_intents import learning_action, normalize_learning

_ACTIONS = {
    'next': r'(?:下一题|下一步|继续|继续上课|下一课)(?:吧)?',
    'resume': r'继续学习(?:吧|了|啊|呀)?',
    'start': r'(?:先)?开始(?:今天的课程?|学习|上课)(?:吧|了|啊|呀)?',
    'review': r'开始(?:今天的)?复习(?:吧|了)?',
    'simple': r'(?:(?:再)?(?:讲|说|解释)简单(?:一点|点|一些|些)?|(?:再)?简单(?:一点|点|一些|些))(?:吧|了)?',
    'hint': r'(?:给我)?(?:提示|提示一下|给个提示|给点提示)(?:吧)?',
    'example': r'(?:举个例子|换个例子)(?:吧)?',
    'scaffold': r'(?:分步讲|分步讲解|分步骤讲|拆成步骤|一步一步讲)(?:吧)?',
    'revise': r'(?:重新回答|识别错了|听错了)(?:吧)?',
}
_BOUNDARY = re.compile(r'不|没|无|未|非|别|莫|勿|取消|停止|暂停|[“”‘’「」『』"\x27]|什么|为何|为什么|怎么|吗|[?？]')
_ANSWER = re.compile(r'^(?:我的答案|我回答|答案是|等于)|^[0-9零〇一二三四五六七八九十百千万亿两正负点分之比又/%.％+−-]+$')


def lesson_control_action(text):
    value=normalize_learning(compact(text))
    if learning_action('reviewResume', text):
        return 'reviewResume'
    if (re.fullmatch(r'简单(?:吧|了)?',value)
            and re.match(r'^(?:请|帮我|帮我们|麻烦)',str(text).strip())):
        return 'simple'
    return next((name for name,pattern in _ACTIONS.items() if re.fullmatch(pattern,value)),None)


def lesson_context(playback):
    return bool(playback is not None and not getattr(playback,'client_is_speaking',True)
        and getattr(playback,'learning_kind','')=='lesson'
        and not getattr(playback,'dictionary_query',''))


def reviewable_lesson_control(parsed,playback):
    if not lesson_context(playback) or (parsed is not None and not isinstance(parsed,dict)):
        return False
    parsed=parsed or {}
    if parsed.get('event','') not in ('','Speech','Speech_Noise'):
        return False
    original=str(parsed.get('content',''));value=compact(original)
    return bool(len(value)<=20 and (not value or re.search(r'[\u3400-\u9fff]',value))
        and not _ANSWER.search(value) and not _BOUNDARY.search(original))


def _surface(text):
    return re.sub(r'(?:吧|了|啊|呀)$','',normalize_learning(compact(text)))


def _one_edit(left,right):
    if abs(len(left)-len(right))>1:
        return False
    if len(left)==len(right):
        return sum(a!=b for a,b in zip(left,right))<=1
    shorter,longer=(left,right) if len(left)<len(right) else (right,left)
    return any(shorter==longer[:i]+longer[i+1:] for i in range(len(longer)))


def _voiced_pcm(pcm):
    if not isinstance(pcm,bytes) or len(pcm)%2 or not 5760<=len(pcm)<=480000:
        return False
    samples=array('h');samples.frombytes(pcm)
    if sys.byteorder!='little':samples.byteswap()
    # Only eligibility for an empty primary transcript. Every original sample
    # still goes to both unprompted decoders; no gain, resampling or cropping.
    total=sum(samples);n=len(samples)
    return max(samples)-min(samples)>=320 and sum(x*x for x in samples)*n-total*total>=32*32*n*n


def unclear_lesson_request(primary):
    value=_surface(primary)
    return bool(not lesson_control_action(primary) and not _ANSWER.search(compact(primary))
        and not _BOUNDARY.search(str(primary)) and re.fullmatch(r'下一[\u3400-\u9fff]{1,2}',value))


def agreed_lesson_control(primary,reviews,pcm):
    """Return an independently heard complete control, or a disagreement.

    Transparent courtesy markers may differ. Negations, numeric answers,
    quotations and unexplained extra clauses can never disappear.
    """
    unclear_request=unclear_lesson_request(primary)
    if len(reviews)!=2 or any(not isinstance(r,dict) for r in reviews):
        return {'status':'UNRESOLVED'} if unclear_request else None
    texts=[str(r.get('text','')) if r.get('status')=='SPEECH' else '' for r in reviews]
    kinds=[lesson_control_action(text) for text in texts]
    if _BOUNDARY.search(str(primary)):
        return None
    original_kind=lesson_control_action(primary)
    first=_surface(primary)
    if _ANSWER.search(compact(primary)):
        return None
    if any(_BOUNDARY.search(text) for text in texts):
        return {'status':'UNRESOLVED'} if original_kind or any(kinds) else None
    if not kinds[0] or kinds[0]!=kinds[1] or _surface(texts[0])!=_surface(texts[1]):
        # One reader cannot authorize a new command. If it conflicts with an
        # already unclear near-command, request repetition instead of saving
        # that fragment as an open-question answer. Answers stay untouched.
        heard=[text for text,kind in zip(texts,kinds) if kind]
        if not original_kind and heard and ((not first and _voiced_pcm(pcm)) or
                (first and (re.search(r'下一|上课|学习|简单|提示|重新|例子|步骤|复习',first)
                            or any(_one_edit(first,_surface(text)) for text in heard)))):
            return {'status':'UNRESOLVED'}
        return {'status':'UNRESOLVED'} if unclear_request else None
    if original_kind:
        return {'status':'AGREED' if original_kind==kinds[0] else 'CONFLICT'}
    second=_surface(texts[0])
    if not first:
        return {'status':'CONFIRMED','text':texts[0]} if _voiced_pcm(pcm) else None
    # An unexplained extra onset/tail must not be removed (e.g. 只下一题).
    if len(first)>len(second) and (first.startswith(second) or first.endswith(second)):
        return {'status':'UNRESOLVED'}
    if _one_edit(first,second):
        return {'status':'CONFIRMED','text':texts[0]}
    if re.search(r'下一|上课|学习|简单|提示|重新|例子|步骤|复习',first):
        return {'status':'UNRESOLVED'}
    return None
