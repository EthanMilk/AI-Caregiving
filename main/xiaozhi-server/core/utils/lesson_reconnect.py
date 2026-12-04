"""Bounded position hints across a lost socket; never cached authorization.

Only a fresh, matching gate can adopt a hint. No text, answers, cards, tokens,
or playback are retained. The backend must refresh the flagged run before an
answer can be accepted on the new connection.
"""
from collections import OrderedDict
import re
import time

class LessonReconnect:
    def __init__(self,ttl=120,capacity=64,clock=time.monotonic):
        self.ttl=ttl;self.capacity=capacity;self.clock=clock
        self.entries=OrderedDict();self.owners=OrderedDict()

    def _prune(self):
        now=self.clock()
        for table in (self.entries,self.owners):
            for key,value in list(table.items()):
                if value['expires']<=now:table.pop(key,None)
            while len(table)>self.capacity:table.popitem(last=False)

    def _key(self,conn,allow_replaced=False):
        mac=str(getattr(conn,'device_id','')).lower()
        session=str(getattr(conn,'session_id',''))
        if not re.fullmatch(r'(?:[0-9a-f]{2}:){5}[0-9a-f]{2}',mac) or not 1<=len(session)<=128:return None
        control=getattr(getattr(conn,'server',None),'device_control',None)
        registered=getattr(control,'connections',None)
        registered_conn=registered.get(mac) if isinstance(registered,dict) else None
        if registered_conn is not None and registered_conn is not conn:
            if not allow_replaced or getattr(registered_conn,'_lesson_reconnect_seen_gate',False):return None
        return mac,session

    @staticmethod
    def _identity(value):
        if not isinstance(value,dict) or value.get('bound') is not True or value.get('allowed') is not True or value.get('educationAllowed') is not True:return None
        if value.get('identityConfirmationRequired') is True or value.get('identityConfirmed') is True:return None
        child=value.get('childId');version=value.get('version')
        if not isinstance(child,str) or not re.fullmatch('[0-9a-f]{32}',child):return None
        return (child,version) if isinstance(version,str) and 1<=len(version)<=256 else None

    def discard(self,conn):
        """Forget only this registered connection's transient position hint."""
        self._prune();key=self._key(conn)
        if key is None:return False
        mac,session=key;owner=self.owners.get(mac)
        registered=getattr(getattr(getattr(conn,'server',None),'device_control',None),'connections',None)
        current=isinstance(registered,dict) and registered.get(mac) is conn
        if owner and owner['session']!=session and not current:return False
        self.entries.pop(mac,None)
        self.owners[mac]={'session':session,'expires':self.clock()+self.ttl};self.owners.move_to_end(mac)
        conn._lesson_reconnect_seen_gate=True;self._prune();return True

    def remember(self,conn):
        self._prune();key=self._key(conn,allow_replaced=True)
        if key is None:return False
        mac,session=key
        owner=self.owners.get(mac)
        if owner and owner['session']!=session:return False
        reason=getattr(conn,'diagnostic_close_reason','')
        identity=self._identity(getattr(conn,'pet_settings',None))
        mode=getattr(conn,'education_mode',{})
        eligible=(getattr(conn,'read_config_from_api',False) and not getattr(conn,'need_bind',True)
            and reason in {'AUTH_UNAVAILABLE','CONNECTION_LOST','CLIENT_CLOSED'}
            and not getattr(getattr(conn,'server',None),'shutting_down',False)
            and identity and isinstance(mode,dict) and mode.get('kind')=='lesson'
            and not mode.get('dictionaryOverlay') and not mode.get('query'))
        if not eligible:
            self.entries.pop(mac,None);return False
        run=mode.get('runId');step=mode.get('stepIndex');minimum=mode.get('answerMinChars',0)
        if not isinstance(run,str) or not re.fullmatch('[0-9a-f]{32}',run) or type(step) is not int or not 0<=step<64:
            self.entries.pop(mac,None);return False
        language=mode.get('asrLanguage','zh')
        if language not in {'zh','auto','en'} or type(minimum) is not int or not 0<=minimum<=8:
            self.entries.pop(mac,None);return False
        position={'kind':'lesson','runId':run,'stepIndex':step,'asrLanguage':language,'answerMinChars':minimum,
            'reconnectedLesson':True}
        self.entries[mac]={'identity':identity,'mode':position,'session':session,'expires':self.clock()+self.ttl}
        self.entries.move_to_end(mac);self._prune();return True

    def after_fresh_gate(self,conn,result):
        self._prune();key=self._key(conn)
        if key is None:return False
        mac,session=key
        entry=self.entries.pop(mac,None)
        conn._lesson_reconnect_seen_gate=True
        self.owners[mac]={'session':session,'expires':self.clock()+self.ttl};self.owners.move_to_end(mac);self._prune()
        identity=self._identity(result)
        stopped=getattr(conn,'stop_event',None)
        if (not getattr(conn,'read_config_from_api',False) or getattr(conn,'need_bind',True)
                or (stopped is not None and stopped.is_set()) or not identity or not entry
                or entry['identity']!=identity or getattr(conn,'education_mode',{})):return False
        conn.education_mode=dict(entry['mode'])
        conn.education_interrupted=True
        conn.last_education_card=None
        return True

lesson_reconnect=LessonReconnect()
