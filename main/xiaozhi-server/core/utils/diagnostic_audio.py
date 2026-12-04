"""One operator-armed local synthetic-audio capture, before VAD trimming.

No network API can arm this. Normal sessions retain no audio here. A separate
local control file, authenticated device, <=60s window and <=6s cap are required.
"""
import asyncio
from collections import deque
import json
import math
import os
from pathlib import Path
import re
import time
import wave


class DiagnosticAudio:
    def __init__(self, directory=None, clock=time.time):
        self.directory = Path(directory).resolve() / 'acoustic-input' if directory else None
        self.clock = clock
        self.next_poll = 0
        self.arm = None
        self.active = None
        self.consumed = deque(maxlen=32)
        self.utterances_consumed = deque(maxlen=32)
        self.pending = set()

    def _control(self):
        now = self.clock()
        if now >= self.next_poll:
            self.next_poll = now + .25
            self.arm = None
            try:
                path = self.directory / 'arm.json'
                if path.is_symlink() or path.stat().st_size > 2048:
                    return None
                body = json.loads(path.read_text(encoding='utf-8'))
                key, mac = body['capture_id'], body['device_id']
                start, end, length = body['armed_at'], body['expires_at'], body['sample_ms']
                if (body.get('synthetic_input_test') is not True
                        or not isinstance(key, str) or not re.fullmatch('[a-f0-9]{32}', key)
                        or not isinstance(mac, str) or not re.fullmatch(r'(?:[a-f0-9]{2}:){5}[a-f0-9]{2}', mac)
                        or not all(type(x) in (int, float) and math.isfinite(x) for x in (start, end))
                        or not start <= now < end or not 0 < end-start <= 60
                        or type(length) is not int or not 1000 <= length <= 6000
                        or key in self.consumed or (self.directory/(key+'.wav')).exists()):
                    return None
                self.arm = body
            except (OSError, ValueError, KeyError, TypeError):
                return None
        return self.arm if self.arm and now < self.arm['expires_at'] else None

    def observe(self, conn, pcm):
        if self.directory is None:
            return
        arm = self._control()
        if arm is None:
            self.active = None
            return
        if (self.pending or not getattr(conn, 'read_config_from_api', False)
                or getattr(conn, 'need_bind', True) or getattr(conn, 'device_id', '') != arm['device_id']
                or not isinstance(pcm, bytes) or not pcm or len(pcm) % 2 or len(pcm) > 8192):
            return
        if self.active is None or self.active[0] != arm['capture_id']:
            self.active = (arm['capture_id'], bytearray())
        buffer = self.active[1]
        maximum = arm['sample_ms'] * 32
        buffer.extend(pcm[:maximum-len(buffer)])
        if len(buffer) < maximum:
            return
        self.consumed.append(arm['capture_id'])
        self.arm = None
        self.active = None
        task = asyncio.create_task(asyncio.to_thread(self._write, arm, bytes(buffer)))
        self.pending.add(task)
        def retired(done):
            self.pending.discard(done)
            if not done.cancelled():
                done.exception()
        task.add_done_callback(retired)

    def _write(self, arm, pcm):
        target = self.directory/(arm['capture_id']+'.wav')
        if target.is_symlink():
            return
        with target.open('xb') as file:
            with wave.open(file, 'wb') as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(pcm)

    async def capture_utterance(self, conn, pcm, capture_window=None):
        """Opt-in exact final ASR input within the same bounded test arm.

        This is independent of the pre-VAD stream tap: that tap may finish
        earlier, or stop during playback. Never save a clipped ASR utterance.
        """
        if (self.directory is None or not getattr(conn, 'read_config_from_api', False)
                or getattr(conn, 'need_bind', True) or not isinstance(pcm, bytes)
                or not 5760 <= len(pcm) <= 480000 or len(pcm)%2):
            return
        try:
            control=self.directory/'arm.json'
            if control.is_symlink() or control.stat().st_size>2048:return
            arm=json.loads(control.read_text(encoding='utf8'))
            key=arm['capture_id'];start=arm['armed_at'];end=arm['expires_at']
            maximum=arm.get('max_final_captures',1)
            maximum_ms=arm.get('max_final_sample_ms',6000)
            if (arm.get('synthetic_input_test') is not True or arm.get('capture_final_asr') is not True
                    or arm.get('device_id') != getattr(conn,'device_id','')
                    or not isinstance(key,str) or not re.fullmatch('[a-f0-9]{32}',key)
                    or not all(type(x) in (int,float) and math.isfinite(x) for x in (start,end))
                    or not start<=self.clock()<end or not 0<end-start<=60
                    or type(maximum) is not int or not 1<=maximum<=4
                    or type(maximum_ms) is not int or not 1000<=maximum_ms<=15000
                    or len(pcm)>maximum_ms*32):return
            if (isinstance(capture_window,dict) and capture_window.get('clock')=='SERVER_RECEIVED_PCM_ENDPOINT'
                    and type(capture_window.get('endedAt')) in (int,float)
                    and math.isfinite(capture_window['endedAt']) and capture_window['endedAt']<start):
                return  # A queued old recording predates this diagnostic arm.
            # A noise endpoint before the test phrase must not be mistaken for
            # that phrase's PCM. Default remains one capture; explicit operators
            # can retain at most four complete endpoints, with their timestamps.
            used=sum(item==key for item in self.utterances_consumed)
            if used>=maximum:return
            self.utterances_consumed.append(key)  # Reserve before yielding.
            suffix='-asr' if used==0 else '-asr-'+str(used+1)
            captured_at=self.clock()
            await asyncio.to_thread(self._write,{'capture_id':key+suffix},pcm)
            if maximum>1:
                metadata={'capture_id':key,'sequence':used+1,'ended_at':captured_at,
                          'duration_ms':len(pcm)/32,'complete_pcm':True}
                if isinstance(capture_window,dict):metadata['captureWindow']=capture_window
                path=self.directory/(key+suffix+'.json')
                with path.open('x',encoding='utf8') as output:
                    json.dump(metadata,output)
        except (OSError,ValueError,KeyError,TypeError):
            return  # Optional local diagnostics cannot reject recognized speech.


diagnostic_audio = DiagnosticAudio(os.environ.get('XIAOZHI_LEARNING_TRACE_DIR'))
