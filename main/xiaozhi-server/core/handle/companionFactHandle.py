"""Show an already-authorized factual reply through the existing LCD receipts."""
import json
import uuid
from core.handle.educationHandle import _rpc, bounded_card
from core.utils.companion_facts import companion_fact_title
from core.utils.learning_trace import learning_trace


async def present_companion_fact(conn, text, fact, policy, generation):
    # Never transform a consent notice, stop, device action or safety response.
    title=companion_fact_title(text)
    if (title is None or not (policy.get('record') or policy.get('ephemeralChat'))
            or policy.get('forcedReply') or policy.get('deviceAction') or policy.get('silent')):
        return policy
    def current():
        stopped=getattr(conn,'stop_event',None)
        return generation==getattr(conn,'pet_input_generation',0) and not (stopped is not None and stopped.is_set())
    if not current():return {'protected':True,'silent':True,'superseded':True,'record':False}
    # The LCD consumes pages; text is metadata and an empty pages array is
    # deliberately rejected by the firmware's learning-card parser.
    pages=[fact[start:start+100] for start in range(0,len(fact),100)]
    card=bounded_card({'id':uuid.uuid4().hex,'title':title,'text':fact,'pages':pages,
        'detail':'北京时间' if title in {'时间','日期'} else '天气查询','visualKind':'text'})
    displayed=await _rpc(conn,'self.education.show_card',{'card':json.dumps(card,ensure_ascii=False)})
    if not current():return {'protected':True,'silent':True,'superseded':True,'record':False}
    reply=fact if displayed else fact+'这次屏幕没有确认显示。'
    await learning_trace.record(conn,text,'AUDIO',getattr(conn,'education_mode',{}),'HANDLED',
        {'reply':reply,'card':card,'mode':{'kind':'fact'}},displayed)
    return {**policy,'forcedReply':reply,'preserveContext':True,'controlReply':True}
