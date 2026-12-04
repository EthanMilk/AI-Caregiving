"""Narrow local help fallback when the manager cannot authorize a turn."""
import re

REPLY = ('谢谢你告诉我。请先到安全的地方，找一位让你感到安全、能在身边帮助你的大人。'
         '若有人正在伤害你，先远离危险并向当地紧急救助求助。我是 AI，不能代替现场帮助，'
         '也不能保证有人已经看到提醒。你现在身边有可以安全求助的人吗？')


def fallback(text):
    # This is a bounded outage fallback, not a diagnostic classifier. Narrative,
    # quoted and negated statements must not masquerade as a reported incident.
    if not isinstance(text, str) or re.search(r'[“”「」『』"\n]|(?:故事|小说|电影|台词|假如|如果|他说|她说|不会|不想|没有)', text):
        return None
    if not re.search(r'我(?:现在|真的|已经)?(?:想自杀|要自杀|想杀死自己|想死)|(?:爸爸|妈妈|父亲|母亲|家长)(?:正在|又在|刚才)?(?:打我|伤害我|摸我|威胁我)', text):
        return None
    return {'protected': True, 'record': False, 'forcedReply': REPLY}
