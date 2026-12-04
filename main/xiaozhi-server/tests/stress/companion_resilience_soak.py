"""Isolated loopback sockets, real reminder/cleanup code, synthetic manager/provider.

No production ports, API credentials, microphone, camera, TTS or physical device IO.
"""
import argparse
import asyncio
import gc
import json
import random
import sys
import time
import tracemalloc
import weakref
from pathlib import Path
from types import SimpleNamespace

import psutil
import websockets

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from core.handle.textHandler import standbyReminderHandler as reminder
from core.utils import connection_cleanup


class QuietLogger:
    def bind(self, **kw): return self
    def info(self, *args): pass
    def warning(self, *args): pass


class Connection:
    pass


async def run(seconds, clients, output):
    rng=random.Random(20261105)
    counts=dict(connections=0,disconnects=0,requests=0,submissions=0,userTurns=0,rounds=0,rejections=0)
    live=weakref.WeakValueDictionary()
    errors=[];samples=[]
    start=time.monotonic();deadline=start+seconds
    process=psutil.Process();tracemalloc.start()

    async def request(conn, path, body):
        counts['requests']+=1
        await asyncio.sleep(.008+rng.random()*.025)
        if conn.mode=='failure':raise ConnectionError('synthetic manager outage')
        return {'allowed':conn.mode!='denied','standalone':True,'childId':'software-child',
                'version':'1:1','reminder':{'id':body['id'],'reply':'软件隔离提醒'}}

    def submit(conn, callback, policy, generation):
        assert not conn.stop_event.is_set()
        assert conn.mode=='normal' and policy['record'] is False and policy['preserveContext'] is True
        assert generation==conn.monitor_generation
        conn.submissions+=1;counts['submissions']+=1

    reminder.request=request
    sys.modules['core.handle.monitorHandle']=SimpleNamespace(chat_with_monitor=object())
    sys.modules['core.utils.turn_dispatcher']=SimpleNamespace(submit_monitor_turn=submit)
    connection_cleanup.diagnostic=lambda *args,**kwargs:None
    handler=reminder.StandbyReminderHandler()

    async def receive(socket):
        c=Connection();counts['connections']+=1;live[counts['connections']]=c
        c.device_id='02:00:00:00:00:42';c.stop_event=asyncio.Event();c.tts=object()
        c.client_have_voice=c.client_is_speaking=False;c.monitor_generation=0;c.audio_input_generation=0
        c.logger=QuietLogger();c.executor=None;c.mode='normal';c.submissions=0
        async def clear():pass
        c.clear_queues=clear
        async def send(data):
            if json.loads(data).get('type')=='standby_reminder':
                counts['rejections']+=1
                if c.mode=='blocked-send':await asyncio.Future()
            await socket.send(data)
        c.websocket=SimpleNamespace(send=send,close=socket.close)
        try:
            async for encoded in socket:
                msg=json.loads(encoded)
                if msg['type']=='configure':
                    c.mode=msg['mode'];await socket.send('{"type":"ready"}')
                elif msg['type']=='standby_reminder':
                    await handler.handle(c,msg)
                elif msg['type']=='speech':
                    c.audio_input_generation+=1;counts['userTurns']+=1
                    await socket.send('{"type":"speech-accepted"}')
                elif msg['type']=='settle':
                    task=getattr(c,'standby_reminder_task',None)
                    if task:await asyncio.wait_for(asyncio.shield(task),12)
                    await socket.send(json.dumps({'type':'settled','submissions':c.submissions}))
        except websockets.ConnectionClosed:pass
        except Exception as error:
            if len(errors)<10:errors.append(type(error).__name__+': mode='+c.mode+' taskDone='+str(getattr(c,'standby_reminder_task',None) is None)+' '+str(error))
        finally:
            await connection_cleanup.close_connection(c)
            assert getattr(c,'standby_reminder_task',None) is None
            counts['disconnects']+=1

    async def until(socket, expected):
        while True:
            value=json.loads(await asyncio.wait_for(socket.recv(),15))
            if value['type']==expected:return value

    async def client(index, port):
        iteration=0
        while time.monotonic()<deadline and not errors:
            async with websockets.connect('ws://127.0.0.1:'+str(port),ping_interval=None) as socket:
                for _ in range(5):
                    iteration+=1;mode=('normal','stale','denied','failure','normal','drop','blocked-send')[iteration%7]
                    await socket.send(json.dumps({'type':'configure','mode':mode}));await until(socket,'ready')
                    await socket.send(json.dumps({'type':'standby_reminder','id':format(iteration*clients+index,'032x')}))
                    # A duplicate may not create a second background task or manager call.
                    await socket.send(json.dumps({'type':'standby_reminder','id':'f'*32}))
                    if mode=='drop':socket.transport.abort();break
                    if mode=='stale':
                        await socket.send('{"type":"speech"}');await until(socket,'speech-accepted')
                    # Force rejection onto a deliberately backpressured transport.
                    if mode=='blocked-send':
                        await socket.send('{"type":"speech"}');await until(socket,'speech-accepted')
                    await socket.send('{"type":"settle"}');await until(socket,'settled')
                    counts['rounds']+=1
                    if time.monotonic()>=deadline:break
                    await asyncio.sleep(.01+rng.random()*.02)

    last_sample=start
    def sample():
        nonlocal last_sample
        timestamp=time.monotonic();lag=max(0,timestamp-last_sample-5);last_sample=timestamp
        gc.collect();heap,peak=tracemalloc.get_traced_memory()
        samples.append(dict(seconds=round(time.monotonic()-start,2),rss=process.memory_info().rss,
                            heap=heap,tasks=len(asyncio.all_tasks()),connections=len(live),
                            handles=process.num_handles(),rounds=counts['rounds'],sampleDelaySeconds=round(lag,3)))
        output.write_text(json.dumps({'running':True,'counts':counts,'samples':samples,'errors':errors},indent=2),encoding='utf-8')

    async with websockets.serve(receive,'127.0.0.1',0,ping_interval=None,close_timeout=1) as server:
        port=server.sockets[0].getsockname()[1]
        jobs=[asyncio.create_task(client(i,port)) for i in range(clients)]
        while any(not t.done() for t in jobs):
            await asyncio.sleep(5);sample()
            if errors:break
        outcomes=await asyncio.gather(*jobs,return_exceptions=True)
        for value in outcomes:
            if isinstance(value,Exception):errors.append(repr(value))
    await asyncio.sleep(.2);gc.collect();sample()
    assert not errors,errors
    assert counts['disconnects']==counts['connections'] and len(live)==0
    assert counts['submissions']>0 and counts['userTurns']>0 and counts['requests']>0
    warm=next((x for x in samples if x['seconds']>=min(60,seconds/3)),samples[0])
    last=samples[-1]
    assert last['heap']-warm['heap']<8*1024*1024
    assert last['rss']-warm['rss']<64*1024*1024
    assert last['handles']<=warm['handles']+64
    assert max(s['tasks'] for s in samples)<clients*30+100
    proof={'passed':True,'durationSeconds':round(time.monotonic()-start,2),'virtualDevices':clients,
           'counts':counts,'samples':samples,'errors':errors,'finalConnections':len(live),
           'heapGrowthAfterWarmup':last['heap']-warm['heap'],'rssGrowthAfterWarmup':last['rss']-warm['rss'],
           'realDeviceIo':False,'providers':'synthetic; no speech quality or camera claims'}
    output.write_text(json.dumps(proof,indent=2),encoding='utf-8')
    print(json.dumps({k:proof[k] for k in ('passed','durationSeconds','virtualDevices','counts','heapGrowthAfterWarmup','finalConnections')}))


if __name__=='__main__':
    args=argparse.ArgumentParser();args.add_argument('--seconds',type=int,default=600);args.add_argument('--clients',type=int,default=16);args.add_argument('--output',type=Path,required=True)
    options=args.parse_args();asyncio.run(run(options.seconds,options.clients,options.output))
