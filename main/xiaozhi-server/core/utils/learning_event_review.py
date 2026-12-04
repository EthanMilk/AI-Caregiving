"""Review a mistagged learning control without changing its recognized words."""
import re
from core.utils.learning_command_review import compact
from core.utils.english_lookup import english_audio_kind
from core.utils.learning_intents import learning_action, reading_intent
from core.utils.lesson_control_review import lesson_control_action

RECOVERABLE_EVENTS=frozenset({'Noise','Cough','Breath','Sneeze'})
LESSON_CONTROL=re.compile(r'(?:请)?(?:下一题|下一步|上一题|上一步|继续|继续上课|继续学习|重新回答|识别错了|听错了|提示|提示一下|给个提示|给点提示|慢一点)(?:吧)?')


def mistagged_learning_control(parsed, playback):
    if (not isinstance(parsed,dict) or parsed.get('event') not in RECOVERABLE_EVENTS
            or playback is None or getattr(playback,'client_is_speaking',True)):
        return False
    value=compact(parsed.get('content',''))
    kind=getattr(playback,'learning_kind','')
    if (kind=='lesson' or getattr(playback,'lesson_language','')=='zh') and (LESSON_CONTROL.fullmatch(value) or lesson_control_action(value)):
        return True
    if getattr(playback,'dictionary_query',''):
        return bool(english_audio_kind(value) or learning_action('pinyin',value))
    if kind=='read':
        return reading_intent(value) in {'next','previous','replay','replayLast','pause','resume','restart','nextScreen','previousScreen'}
    return False


def unchanged_control_agreement(primary, reviews):
    return bool(len(reviews)==2 and all(isinstance(row,dict) and row.get('status')=='SPEECH'
        and compact(row.get('text',''))==compact(primary) for row in reviews))
