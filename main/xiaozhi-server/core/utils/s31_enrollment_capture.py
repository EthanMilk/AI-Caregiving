"""Bounded, local enrollment for a single displayed and acknowledged challenge."""
import asyncio
from collections import deque
import time

import numpy as np

from core.utils.s31_first_setup import FRAME_BYTES


class PhraseCapture:
    def __init__(self,generation):
        self.generation=generation
        self.start=float('inf')
        self.screen_sample=None
        self.invalid=False
        self.last_end=None
        self.done=asyncio.Event()
        self.frames=deque(maxlen=400)
        self.total=0
        self.before=0
        self.reads=0
        self.peak=0
        self.final_read='NONE'

    def add(self,conn,frame):
        self.frames.append(frame)
        self.total+=1
        self.peak=max(self.peak,int(np.abs(np.frombuffer(frame,dtype='<i2').astype(np.int32)).max()))
        if self.total>=85 and self.total%25==0:
            self.done.set()

    def take(self):
        pcm=b''.join(self.frames)
        if len(pcm)<85*FRAME_BYTES:
            return None
        samples=np.frombuffer(pcm,dtype='<i2').reshape(-1,FRAME_BYTES//2).astype(np.float32)
        power=np.sqrt(np.mean(samples*samples,axis=1))
        # Trim quiet at the edges when available. The read never depends on a
        # noise-free room or a fixed number of quiet frames after the last digit.
        lower=float(np.percentile(power,15))
        active=np.flatnonzero(power>=max(30., min(float(np.percentile(power,85)),1.8*lower)))
        if len(active)>0:
            first=max(0,int(active[0])-9)
            last=min(len(power),int(active[-1])+13)
            if last-first>=50:
                pcm=pcm[first*FRAME_BYTES:last*FRAME_BYTES]
        return pcm

    def clear(self):
        self.frames.clear()


async def read_challenge(conn,capture,read,current,seconds):
    end=time.monotonic()+seconds
    checked=0
    reason='NO_DEVICE_AUDIO'
    while time.monotonic()<end:
        try:
            await asyncio.wait_for(capture.done.wait(),min(1.1,max(.01,end-time.monotonic())))
        except asyncio.TimeoutError:
            pass
        capture.done.clear()
        if capture.invalid or not current(conn,capture.generation):
            return None,'CAPTURE_INTERRUPTED'
        if capture.total<85 or capture.total-checked<75:
            continue
        checked=capture.total
        pcm=capture.take()
        if pcm is None: continue
        capture.reads+=1
        try:
            verdict=await asyncio.wait_for(read(conn,pcm),min(8,max(.01,end-time.monotonic())))
        except asyncio.TimeoutError:
            verdict='recognizer-timeout'
        capture.final_read=verdict
        if verdict=='matched' and current(conn,capture.generation):
            return pcm,None
        reason={'other-utterance':'PROMPT_MISMATCH','recognizer-timeout':'ASR_TIMEOUT',
                'recognizer-busy':'ASR_BUSY'}.get(verdict,'ASR_UNAVAILABLE')
    return None,reason

