"""One authenticated, fixed-audio S31 control run. Capture payloads are discarded."""
from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
import json
import math
import os
from pathlib import Path
import struct
import time
import uuid

from core.utils import playback_receipts
from core.utils.playback_pause import envelope

_HEADER = struct.Struct("!2sBBII")
_TARGET = S31_DEVICE_MAC
_TICKET = os.environ.get("XIAOZHI_S31_CONTROL_TICKET")
_DEADLINEMS = 125_000


def _ticket(conn, features):
    if (not _TICKET or str(getattr(conn,"device_id","")).lower() != _TARGET
            or getattr(conn,"conn_from_mqtt_gateway",False)
            or features.get("playback_control_v1") is not True):
        return None
    path=Path(_TICKET)
    try:
        body=json.loads(path.read_text("utf8"))
    except (ValueError,OSError):
        return None
    if (body.get("device") != _TARGET or body.get("ip") != conn.client_ip
            or body.get("voicePid") != os.getpid()
            or not 0 < body.get("deadline",0)-time.time() <= 300):
        return None
    if path.with_suffix(".claimed").exists():
        return None
    return path,body


def begin(conn, features):
    settings=_ticket(conn,features)
    if settings is None:
        return False
    path,ticket=settings
    try:
        # Claim once, including concurrent hello from the same physical unit.
        with path.with_suffix(".claimed").open("x",encoding="utf8") as found:
            json.dump({"pid":os.getpid(),"session":conn.session_id,"claimedAt":time.time()},found)
    except FileExistsError:
        return False
    conn.s31_control_runner=Control(conn,ticket)
    return True


def intercept(conn, message):
    runner=getattr(conn,"s31_control_runner",None)
    if runner is None:
        return False
    if isinstance(message,bytes):
        runner.receive_header(message)
        return True
    if isinstance(message,str):
        try:
            data=json.loads(message)
        except ValueError:
            return False
        if isinstance(data,dict) and data.get("type")=="listen":
            runner.activity(data)
            return True
    return False


def observe_ack(conn, message):
    runner=getattr(conn,"s31_control_runner",None)
    if runner is not None:
        runner.observe(message)


def start(conn):
    runner=getattr(conn,"s31_control_runner",None)
    if runner is not None:
        runner.task=asyncio.create_task(runner.run())


class Control:
    def __init__(self, conn, ticket):
        self.conn=conn
        self.ticket=ticket
        self.events=asyncio.Queue(maxsize=96)
        self.rows=[]
        self.rx_frames=0
        self.rx_seq=None
        self.rx_end=None
        self.rx_gaps=0
        self.last_listen=None
        self.ack_overrun=False
        self.start_time=asyncio.get_running_loop().time()
        self.task=None
        self.writer=None

    def elapsed(self):
        return round((asyncio.get_running_loop().time()-self.start_time)*1000)

    def receive_header(self, data):
        # Only parse the fixed header. Never decode or retain the Opus body.
        if not 12<len(data)<=1287:
            return
        magic,duration,reserved,sequence,end=_HEADER.unpack_from(data)
        if magic!=b"XC" or duration!=20 or reserved or not sequence:
            return
        if self.rx_seq is not None:
            if sequence!=(((self.rx_seq+1)&0xffffffff) or 1) or (end-self.rx_end)&0xffffffff!=320:
                self.rx_gaps+=1
        self.rx_frames+=1
        self.rx_seq,self.rx_end=sequence,end

    def activity(self, data):
        if data.get("state") in ("start","stop"):
            self.last_listen=data["state"]

    def observe(self, message):
        if message.get("session_id")!=self.conn.session_id:
            return
        state=message.get("state")
        if state not in {"first_audio_written","playback_pause_received","playback_paused","playback_resumed","playback_status",
                         "playback_pause_cancel","stop_received","queues_cleared","listening_restored","unconfirmed"}:
            return
        changes={key:message[key] for key in (
            "state","reason","sentence_id","stop_id","playback_generation","command_id","pcm_cursor",
            "dma_from","dma_done","queued","stale_packets","stale_commands","board_monotonic_ms",
            "board_stop_us","board_tx_drained","acoustic_silence_confirmed","decode_in_flight",
            "output_in_flight","listening_restored","queues_cleared","audio_idle") if key in message}
        pending=getattr(self.conn,"playback_stop_pending",None)
        if isinstance(pending,dict) and pending.get("stop_id")==changes.get("stop_id"):
            changes["releaseGateOpen"]=pending["future"].done()
        changes.update(rx_frames=self.rx_frames,rx_sample_end=self.rx_end,eventMs=self.elapsed())
        if len(self.rows)<220:
            self.rows.append(changes)
        try:
            self.events.put_nowait(changes)
        except asyncio.QueueFull:
            self.ack_overrun=True

    async def expect(self, sentence, state, *, command=None, timeout=4):
        deadline=asyncio.get_running_loop().time()+timeout
        while True:
            try:
                value=await asyncio.wait_for(self.events.get(),max(0,deadline-asyncio.get_running_loop().time()))
            except asyncio.TimeoutError as exc:
                raise asyncio.TimeoutError(f"waiting for {state}, command {command}, sentence {sentence}") from exc
            if not self.ack_overrun and value.get("sentence_id")==sentence:
                if value.get("state")=="unconfirmed":
                    raise RuntimeError("Board stop unconfirmed")
                if value.get("state")==state and (command is None or value.get("command_id")==command):
                    return value
            if self.ack_overrun:
                raise RuntimeError("Control ACK queue overflow")

    async def text(self, state, sentence, **kwargs):
        data={"type":"tts","session_id":self.conn.session_id,"sentence_id":sentence,"state":state,**kwargs}
        await self.conn.websocket.send(json.dumps(data))
        if len(self.rows)<220:
            self.rows.append({"sent":state,"eventMs":self.elapsed(),"sentence_id":sentence,**kwargs})

    async def send_clip(self, sentence, frames, delay=.020):
        for frame in frames:
            await self.conn.websocket.send(envelope(self.conn,sentence,20,frame))
            if delay:
                await asyncio.sleep(delay)

    async def begin_clip(self, frames):
        sentence=uuid.uuid4().hex
        self.conn.sentence_id=sentence
        self.conn.client_abort=False
        self.conn.client_is_speaking=True
        await self.text("start",sentence)
        await self.send_clip(sentence,frames[:8])
        initial=await self.expect(sentence,"first_audio_written")
        generation=initial.get("playback_generation")
        if type(generation) is not int:
            raise RuntimeError("missing first-write generation")
        return sentence,generation

    async def command(self,state,sentence,generation,command_id,result):
        await self.text(state,sentence,playback_generation=generation,command_id=command_id)
        return await self.expect(sentence,result,command=command_id,timeout=1.2)

    @staticmethod
    def require(value,description):
        if not value:
            raise RuntimeError(description)

    @staticmethod
    def delta(after,before):
        if type(after) is not int or type(before) is not int:
            raise RuntimeError("missing board counter")
        return (after-before)&0xffffffff

    async def cursor(self,sentence,generation,goal,serial):
        for item in range(7):
            status=await self.command("status",sentence,generation,serial+item,"playback_status")
            if status["pcm_cursor"]==goal:
                return status
            self.require(status["pcm_cursor"]<goal,"PCM cursor advanced beyond the known clip")
            await asyncio.sleep(.12)
        raise RuntimeError("full playback did not reach expected PCM position")

    async def stopped(self,sentence,generation):
        owned=playback_receipts.register_stop(self.conn,sentence,True)
        self.require(bool(owned),"real playback receipt gate unavailable")
        self.conn.client_abort=True
        # Exercise retransmission while the same hardware fence is active.
        for _ in range(2):
            await self.text("stop",sentence,reason="interrupted",
                            **{k:v for k,v in owned.items() if k!="sentence_id"})
        interim=await self.expect(sentence,"queues_cleared",timeout=1.5)
        self.require(not interim.get("releaseGateOpen"),"interim receipt released new playback")
        terminal=await self.expect(sentence,"listening_restored",timeout=1.1)
        self.require(terminal["stop_id"]==owned["stop_id"] and
            terminal["playback_generation"]==interim["playback_generation"] and
            terminal["playback_generation"]!=generation and terminal["board_tx_drained"] is True and
            terminal["releaseGateOpen"] is True and self.delta(terminal["dma_done"],terminal["dma_from"])>=7,
            "final TX stop receipt does not match the command")
        await playback_receipts.before_new_playback(self.conn)
        return terminal

    async def wait_rx(self, before, minimum):
        clock=asyncio.get_running_loop().time
        deadline=clock()+2
        while self.rx_frames-before<minimum:
            if clock()>=deadline:
                raise asyncio.TimeoutError("Board RX did not advance")
            await asyncio.sleep(.040)

    @staticmethod
    def clip(sample_rate,frequency,count):
        import opuslib_next
        writer=opuslib_next.Encoder(sample_rate,1,opuslib_next.APPLICATION_AUDIO)
        size=sample_rate//50
        frames=[]
        for frame in range(count):
            pcm=struct.pack("<"+"h"*size,*(round(850*math.sin(
                2*math.pi*frequency*(frame*size+pos)/sample_rate)) for pos in range(size)))
            frames.append(writer.encode(pcm,size))
        return frames

    async def run_cases(self):
        await asyncio.wait_for(self.conn.bind_completed_event.wait(),26)
        self.require(not self.conn.need_bind,"registered S31 binding required")
        await self.wait_rx(0,4)
        rate=int(self.conn.welcome_msg["audio_params"]["sample_rate"])
        self.require(rate in (16000,24000),"unexpected encoded audio rate")
        total_rate=16000  # S31 board codec and cursor clock.
        first=self.clip(rate,503,28)
        second=self.clip(rate,607,20)
        third=self.clip(rate,719,24)
        sample_step=total_rate//50

        # A: same pause ID a second time must observe the same parked cursor.
        a,ga=await self.begin_clip(first)
        await self.command("status",a,ga,70,"playback_status")
        await self.send_clip(a,first[8:16],delay=0)
        await self.text("pause",a,playback_generation=ga,command_id=1)
        intake=await self.expect(a,"playback_pause_received",command=1,timeout=.6)
        self.require(intake["reason"]=="CONTROL_ACCEPTED","board did not accept the pause command")
        pause=await self.expect(a,"playback_paused",command=1,timeout=1.2)
        self.require(self.delta(pause["dma_done"],pause["dma_from"])>=7,
                     "manual pause did not finish its latched TX window")
        await self.send_clip(a,first[16:20],delay=0)
        await self.wait_rx(pause["rx_frames"],8)
        duplicate=await self.command("pause",a,ga,1,"playback_paused")
        self.require(duplicate["pcm_cursor"]==pause["pcm_cursor"] and
                     duplicate["dma_from"]==pause["dma_from"] and
                     self.delta(duplicate["dma_done"],pause["dma_done"])>0 and
                     0<duplicate["queued"]<=28 and 0<pause["pcm_cursor"]<sample_step*20,
                     "paused cursor, backlog or zero-clock progress invalid")
        resumed=await self.command("resume",a,ga,1,"playback_resumed")
        self.require(resumed["pcm_cursor"]==pause["pcm_cursor"] and resumed["reason"]=="CONTROL_RESUME",
                     "resume lost the parked PCM position")
        await self.send_clip(a,first[20:])
        finish_a=await self.cursor(a,ga,len(first)*sample_step,20)
        await self.text("stop",a)
        await asyncio.sleep(.12)

        # B: cancel while paused, then send controlled stale data and resume.
        b,gb=await self.begin_clip(second)
        await self.send_clip(b,second[8:16],delay=0)
        stopped_pause=await self.command("pause",b,gb,2,"playback_paused")
        cutoff=await self.stopped(b,gb)
        await self.wait_rx(stopped_pause["rx_frames"],7)
        c,gc=await self.begin_clip(third)
        self.require(gc!=gb and gc!=cutoff["playback_generation"],"new playback reused old generation")
        status_c=await self.command("status",c,gc,130,"playback_status")
        await self.send_clip(b,second[16:18],delay=0)
        await self.text("resume",b,playback_generation=gb,command_id=2)
        await self.send_clip(c,third[8:])
        finish_b=await self.cursor(c,gc,len(third)*sample_step,140)
        self.require(finish_b["stale_packets"]>=status_c["stale_packets"]+2 and
                     finish_b["stale_commands"]>=status_c["stale_commands"]+1,
                     "a stale packet or command was not rejected")
        await self.text("stop",c)

        # A parked command that expires must discard the old reply, then RX continues.
        await asyncio.sleep(.12)
        d,gd=await self.begin_clip(second)
        await self.send_clip(d,second[8:16],delay=0)
        parking=await self.command("pause",d,gd,3,"playback_paused")
        timeout=await self.expect(d,"playback_pause_cancel",command=3,timeout=4.5)
        self.require(timeout["reason"]=="PROBE_TIMEOUT" and timeout["pcm_cursor"]==parking["pcm_cursor"],
                     "timeout silently resumed parked playback")
        # The registered production handler issues the exact stop after expiry.
        expired=await self.expect(d,"listening_restored",timeout=2)
        self.require(expired.get("board_tx_drained") is True,"expired control did not finish hardware stop")
        await playback_receipts.before_new_playback(self.conn)
        await self.wait_rx(expired["rx_frames"],6)
        e,ge=await self.begin_clip(third)
        await self.send_clip(e,third[8:])
        recovered=await self.cursor(e,ge,len(third)*sample_step,240)
        await self.text("stop",e)
        return dict(pause=pause,duplicate=duplicate,resume=resumed,finishedA=finish_a,
                    cancel=cutoff,finishedNew=finish_b,timeout=timeout,afterTimeout=recovered)

    async def run(self):
        outcome={}
        try:
            outcome=await asyncio.wait_for(self.run_cases(),min(_DEADLINEMS/1000,
                                        max(1,self.ticket["deadline"]-time.time())))
            state="BOARD_CONTROL_VERIFIED"
        except Exception as exc:
            state="BOARD_CONTROL_FAILED"
            outcome={"exception":type(exc).__name__,"reason":str(exc)[:240]}
        path=Path(self.ticket["result"])
        with path.open("x",encoding="utf8") as result:
            json.dump(dict(status=state,session=self.conn.session_id,voicePid=os.getpid(),
                authenticatedDevice=_TARGET,metadataOnly=True,rxFrames=self.rx_frames,rxGaps=self.rx_gaps,
                capabilities=self.conn.welcome_msg.get("features",{}),elapsedMs=self.elapsed(),
                result=outcome,events=self.rows),result,ensure_ascii=False,indent=2)
        await self.conn.websocket.close(code=1000)

