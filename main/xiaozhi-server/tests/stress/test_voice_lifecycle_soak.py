"""Opt-in, wall-clock soak of production voice lifecycle code over loopback WS.

No production ports, configuration, model endpoints, audio devices or ESP32s are
used. LLM headers/chunks and TTS payloads are deterministic substitutes; the
connection, reply, MCP, abort, pacing, diagnostics and cleanup code is real.
Set XIAOZHI_SOAK_SECONDS and optionally XIAOZHI_SOAK_DEVICES / _REPORT to run.
"""
import asyncio
import gc
import json
import logging
import os
from pathlib import Path
import queue
import threading
import time
import tracemalloc
from types import SimpleNamespace
import weakref

import psutil
import pytest
import websockets


class QuietLogger:
    def bind(self, *args, **kwargs):
        return self

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class FakeStream:
    def __init__(self):
        self.closed = threading.Event()

    def __iter__(self):
        for text in ("窗边传来轻轻的雨声。", "你愿意和我分享今天的心情，", "我会认真听。") * 3:
            if self.closed.wait(.003):
                return
            yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])

    def close(self):
        self.closed.set()


class FakeTTS:
    def __init__(self):
        self.tts_text_queue = queue.Queue()
        self.tts_audio_queue = queue.Queue()
        self.tts_audio_first_sentence = True
        self.responses = {}

    def store_tts_text(self, *args):
        pass  # Do not introduce a test-only transcript cache.

    def detach_response(self, key):
        return self.responses.pop(key, None)

    async def close(self):
        for value in self.responses.values():
            value.close()
        self.responses.clear()


class FakeManager:
    """Bounded counters, never a Mock with an ever-growing call history."""
    def __init__(self):
        self.requests = 0
        self.devices = 0
        self.unavailable = False

    async def post(self, *args, **kwargs):
        self.requests += 1
        await asyncio.sleep(.001)
        if self.unavailable:
            raise ConnectionError("simulated diagnostics outage")
        self.devices += len(kwargs["json"]["devices"])
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"code": 0})

    async def aclose(self):
        pass


class StalledSendSocket:
    """Inject write backpressure while retaining the real transport lifecycle."""
    def __init__(self,socket):
        self.socket=socket

    def __getattr__(self,name):
        return getattr(self.socket,name)

    async def send(self,*args):
        await asyncio.Event().wait()


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("XIAOZHI_SOAK_SECONDS"), reason="explicit wall-clock soak only")
async def test_multi_device_voice_lifecycle_soak(monkeypatch):
    # tests/conftest.py replaces asyncio.sleep with a no-op for fast API mocks.
    # A real soak must yield to sockets and use real timers, without enabling
    # live API mode or undoing the external network shims.
    async def wall_sleep(delay, result=None):
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        def elapsed():
            if not future.done():
                future.set_result(result)
        handle = (loop.call_later(delay, elapsed) if delay > 0
                  else loop.call_soon(elapsed))
        try:
            return await future
        finally:
            handle.cancel()

    monkeypatch.setattr(asyncio, "sleep", wall_sleep)
    import config.logger as config_logger
    quiet = QuietLogger()
    monkeypatch.setattr(config_logger, "setup_logging", lambda *a, **k: quiet)
    from core import connection as connection_module
    from core.handle import monitorHandle
    from core.handle import receiveAudioHandle
    from core.handle.abortHandle import handleAbortMessage
    from core.handle.deviceVoiceHandle import execute_device_action
    from core.handle.sendAudioHandle import sendAudioMessage
    from core.providers.llm.openai import openai as llm_module
    from core.providers.tools.device_mcp import mcp_client, mcp_handler
    from core.providers.tts.dto.dto import SentenceType
    from core.utils import audioRateController
    from core.utils.device_control import DeviceControl
    from core.utils.device_diagnostics import DeviceDiagnostics
    from core.utils.turn_dispatcher import submit_monitor_turn

    def capture_submission(conn, *args):
        future = submit_monitor_turn(conn, *args)
        conn._soak_last_submission = future
        return future
    monkeypatch.setattr(receiveAudioHandle, 'submit_monitor_turn', capture_submission)

    for module in (connection_module, llm_module, mcp_client, mcp_handler, audioRateController):
        if hasattr(module, "logger"):
            monkeypatch.setattr(module, "logger", quiet)
    monkeypatch.setattr(connection_module, "setup_logging", lambda: quiet)
    monkeypatch.setattr(monitorHandle, "_save_reply", lambda *a: None)
    monkeypatch.delenv("XIAOZHI_WAKE_AUDIO_PROBE_DIR", raising=False)
    monkeypatch.delenv("XIAOZHI_LEARNING_TRACE_DIR", raising=False)

    duration = float(os.environ["XIAOZHI_SOAK_SECONDS"])
    device_count = int(os.getenv("XIAOZHI_SOAK_DEVICES", "24"))
    persistent_devices = int(os.getenv("XIAOZHI_SOAK_PERSISTENT_DEVICES", "0"))
    assert 1 <= device_count <= 128 and duration > 0
    assert 0 <= persistent_devices <= device_count
    report_path = Path(os.environ.get("XIAOZHI_SOAK_REPORT", "output/stress/voice-lifecycle-soak.json")).resolve()
    report_path.parent.mkdir(parents=True, exist_ok=True)
    process = psutil.Process()
    counters = dict(rounds=0, model_turns=0, model_interruptions=0, playback_interruptions=0,
                    hardware_commands=0, reconnects=0, abrupt_losses=0, retired_connections=0,
                    audio_packets=0, rpc_replies=0, diagnostics_outages=0, burst_submissions=0,
                    blocked_send_timeouts=0)
    errors = []
    samples = []
    weak_connections = weakref.WeakValueDictionary()
    handlers = set()
    all_clients = set()
    control = DeviceControl({})
    diagnostics = DeviceDiagnostics({"manager-api": {"url": "http://loopback.invalid", "secret": "test"}}, quiet)
    manager = FakeManager()
    diagnostics.client = manager
    server_context = SimpleNamespace(device_control=control, diagnostics=diagnostics, shutting_down=False)

    # Exercise the real provider's pre-header cancellation lease without an SDK
    # client or network. No genuine model/configuration is loaded.
    model = llm_module.LLMProvider.__new__(llm_module.LLMProvider)
    model._active_streams = {}
    model._active_streams_lock = threading.Lock()
    model.model_name = "deterministic-soak"
    model.base_url = "http://loopback.invalid"
    model.log_latency = False
    model.max_tokens = model.temperature = model.top_p = model.frequency_penalty = None
    model.extra_body = {}

    def headers(_params):
        time.sleep(.015)
        return FakeStream()

    model._create_completion = headers
    config = {"exit_commands": ["待机"], "enable_stop_tts_notify": False,
              "tts_audio_send_delay": 0, "prompt": "软件压力测试"}
    tools = ["self.get_device_status", "self.audio_speaker.set_volume", "self.screen.set_display_brightness"]

    def record_error(error, where):
        if len(errors) < 30:
            errors.append({"where": where, "type": type(error).__name__, "message": str(error)[:200]})

    async def backend(socket):
        task = asyncio.current_task()
        handlers.add(task)
        conn = connection_module.ConnectionHandler(config, None, None, model, None, None, server_context)
        conn.device_id = socket.request.headers["device-id"]
        conn.websocket = socket
        conn.loop = asyncio.get_running_loop()
        conn.features = {"mcp": True}
        conn.tts = FakeTTS()
        conn.monitor_generation = conn.education_generation = 0
        conn.mcp_client = mcp_client.MCPClient()
        for name in tools:
            await conn.mcp_client.add_tool({"name": name, "description": name, "inputSchema": {}})
        await conn.mcp_client.set_ready(True)
        conn.diagnostics = diagnostics.connect(conn.device_id, conn.session_id)
        conn.diagnostics.ready()
        conn.diagnostic_probe_task = asyncio.create_task(diagnostics.probe(conn))
        weak_connections[conn.session_id] = conn
        control.register(conn)
        try:
            await socket.send(json.dumps({"ready": conn.session_id}))
            async for message in socket:
                await mcp_handler.handle_mcp_message(conn, conn.mcp_client, json.loads(message)["payload"])
        except websockets.ConnectionClosed:
            pass
        except Exception as error:
            record_error(error, "backend")
        finally:
            await conn.close()
            handlers.discard(task)

    class Device:
        def __init__(self, mac):
            self.mac = mac
            self.volume, self.brightness = 70, 75
            self.reader = self.socket = self.conn = None
            all_clients.add(self)

        async def open(self):
            self.socket = await websockets.connect(uri, additional_headers={"device-id": self.mac}, close_timeout=.3)
            ready = json.loads(await self.socket.recv())
            self.conn = control.connection(self.mac)
            assert self.conn.session_id == ready["ready"]
            self.reader = asyncio.create_task(self.receive())
            return self

        async def receive(self):
            try:
                async for message in self.socket:
                    if isinstance(message, bytes):
                        counters["audio_packets"] += 1
                        continue
                    value = json.loads(message)
                    if value.get("type") != "mcp":
                        continue
                    payload = value["payload"]
                    arguments = payload["params"].get("arguments", {})
                    name = payload["params"].get("name")
                    if name == "self.get_device_status":
                        result = {"audio_speaker": {"volume": self.volume}, "screen": {"brightness": self.brightness}}
                    elif name == "self.audio_speaker.set_volume":
                        self.volume = arguments["volume"]
                        result = True
                    elif name == "self.screen.set_display_brightness":
                        self.brightness = arguments["brightness"]
                        result = True
                    else:
                        raise AssertionError("unexpected MCP operation")
                    # The delay leaves a real pending Future during network loss.
                    await asyncio.sleep(.004)
                    body = {"content": [{"type": "text", "text": json.dumps(result)}]}
                    await self.socket.send(json.dumps({"payload": {"id": payload["id"], "result": body}}))
                    counters["rpc_replies"] += 1
            except websockets.ConnectionClosed:
                pass
            except Exception as error:
                record_error(error, "virtual-device")

        async def close(self, abrupt=False):
            if self.socket is not None:
                if abrupt:
                    self.socket.transport.abort()
                else:
                    await self.socket.close()
            if self.reader is not None:
                await self.reader
            all_clients.discard(self)

    def snapshot(elapsed, stage):
        gc.collect()
        conns = list(weak_connections.values())
        info = process.memory_info()
        current, peak = tracemalloc.get_traced_memory()
        samples.append(dict(seconds=round(elapsed, 2), stage=stage, rss_bytes=info.rss,
                            private_bytes=getattr(info, "private", info.rss), python_bytes=current,
                            python_peak_bytes=peak, threads=process.num_threads(), handles=process.num_handles(),
                            tasks=sum(not t.done() for t in asyncio.all_tasks()),
                            registry=len(control.connections), registry_locks=len(control.locks),
                            retiring=len(control.retiring_tasks), retained_connections=len(conns),
                            pending_mcp=sum(len(c.mcp_client.call_results) for c in conns),
                            pending_model=len(model._active_streams),
                            history_messages=sum(len(getattr(c, 'monitor_history', ())) for c in conns),
                            max_history=max((len(getattr(c, 'monitor_history', ())) for c in conns), default=0),
                            executor_queued=sum(c.executor._work_queue.qsize() for c in conns if c.executor is not None),
                            pending_turns=sum(c.monitor_turn_dispatcher.pending is not None for c in conns if hasattr(c, 'monitor_turn_dispatcher')),
                            cancel_jobs=sum(len(getattr(c, "response_cancel_tasks", ())) for c in conns),
                            audio_queue=sum(len(c.audio_rate_controller.queue) for c in conns if hasattr(c, "audio_rate_controller")),
                            diagnostics=len(diagnostics.connections), rounds=counters["rounds"]))

    async def pump_reply(conn):
        # Real reply epochs and audio pacing; the packets are deliberately NOT
        # decoded, and are never presented as actual TTS/codec quality evidence.
        sentence = conn.sentence_id
        values = []
        while not conn.tts.tts_text_queue.empty():
            values.append(conn.tts.tts_text_queue.get_nowait())
        text = "".join(getattr(v, "content_detail", "") or "" for v in values)
        conn.client_is_speaking = True
        await sendAudioMessage(conn, SentenceType.FIRST, [b"synthetic-opus" * 4] * 12, text or "新的回答。", sentence)
        await sendAudioMessage(conn, SentenceType.LAST, [], None, sentence)

    async def fresh_reply(conn):
        policy = {"inputText": "今天有点累，陪我聊一会儿。", "prompt": "温暖自然地陪伴。", "record": True, "version": 1}
        counters["model_turns"] += 1
        # Use the real ingress boundary too: it begins a diagnostic turn and
        # consumes the interruption marker before submitting background work.
        await receiveAudioHandle.startToChat(conn, policy['inputText'], monitor_policy=policy)
        generation = conn.monitor_generation
        try:
            await asyncio.wrap_future(conn._soak_last_submission)
        except asyncio.CancelledError:
            if generation == conn.monitor_generation and not conn.stop_event.is_set():
                raise
            # A pre-start job invalidated by an intentional abort is correctly
            # cancelled rather than sent to the model.
        assert len(getattr(conn, "monitor_history", ())) <= 24

    async def device_loop(index):
        device = None
        turn = 0
        try:
            device = await Device(f"02:00:00:00:{index // 256:02x}:{index % 256:02x}").open()
            while time.monotonic() < deadline and not errors:
                conn = device.conn
                turn += 1
                if turn % 9 == 0:
                    # Faster than provider header latency: obsolete turns must
                    # be coalesced before entering the executor work queue.
                    policy = {"inputText": "新的问题", "prompt": "温暖地回答。", "record": True, "version": 1}
                    conn.diagnostics.start_policy()
                    for _ in range(50):
                        conn.monitor_generation += 1
                        future = submit_monitor_turn(conn, monitorHandle.chat_with_monitor, policy, conn.monitor_generation)
                        counters["burst_submissions"] += 1
                    await asyncio.wrap_future(future)
                    assert conn.executor._work_queue.qsize() <= 5
                # Cancellation while HTTP headers are still outstanding.
                if turn % 5 == 0:
                    running = asyncio.create_task(fresh_reply(conn))
                    await asyncio.sleep(.006)
                    await handleAbortMessage(conn)
                    await asyncio.wait_for(running, 3)
                    counters["model_interruptions"] += 1
                await fresh_reply(conn)
                playing = asyncio.create_task(pump_reply(conn))
                if turn % 3 != 0:
                    await asyncio.sleep(.025)
                    conn.tts.responses[conn.sentence_id] = FakeStream()
                    await handleAbortMessage(conn)
                    counters["playback_interruptions"] += 1
                    # A new hardware command must work without restarting the
                    # session, while the previous LAST is still unwinding.
                    conn.client_abort = False
                    target = 30 + turn % 50
                    action = {"deviceAction": {"kind": "VOLUME" if turn % 2 else "BRIGHTNESS", "value": target}}
                    reply = await execute_device_action(conn, action, conn.monitor_generation)
                    assert str(target) in reply
                    assert (device.volume if turn % 2 else device.brightness) == target
                    counters["hardware_commands"] += 1
                    await fresh_reply(conn)
                await asyncio.wait_for(playing, 4)
                if turn % 11 == 0:
                    # Deterministic stalled-send injection complements actual
                    # loopback disconnects, without waiting for OS TCP buffers.
                    real_socket = conn.websocket
                    conn.websocket = StalledSendSocket(real_socket)
                    try:
                        # Long-lived sessions keep real heartbeat probes. A
                        # send-only namespace falsely removes ping/close and
                        # makes the heartbeat retire an otherwise healthy WS.
                        pong = await conn.websocket.ping()
                        await asyncio.wait_for(pong,1)
                        with pytest.raises(TimeoutError, match='工具调用请求超时'):
                            await mcp_handler.call_mcp_tool(conn, conn.mcp_client, 'self_get_device_status', {}, timeout=.015)
                    finally:
                        conn.websocket = real_socket
                    assert not conn.mcp_client.call_results
                    read = await execute_device_action(conn, {"deviceAction": {"kind": "VOLUME_READ"}}, conn.monitor_generation)
                    assert str(device.volume) in read
                    counters["blocked_send_timeouts"] += 1
                counters["rounds"] += 1
                if index >= persistent_devices and turn % 7 == 0:
                    # Pending RPC + broken transport; it must fail and leave no
                    # Future behind, then the same MAC must be usable again.
                    pending = asyncio.create_task(control.rpc(conn, "tools/call", {"name": "self.get_device_status", "arguments": {}}))
                    while not conn.mcp_client.call_results and not pending.done():
                        await asyncio.sleep(0)
                    await device.close(abrupt=True)
                    with pytest.raises(Exception):
                        await asyncio.wait_for(pending, 3)
                    assert not conn.mcp_client.call_results
                    counters["abrupt_losses"] += 1
                    device = await Device(device.mac).open()
                    counters["reconnects"] += 1
                elif index >= persistent_devices and turn % 4 == 0:
                    # New same-MAC transport arrives before the old one closes.
                    old = device
                    device = await Device(old.mac).open()
                    await old.close()
                    assert control.connection(device.mac) is device.conn
                    counters["retired_connections"] += 1
                    counters["reconnects"] += 1
                await asyncio.sleep(.015)
        except Exception as error:
            record_error(error, f"device-{index}-turn-{turn}")
        finally:
            if device is not None:
                await device.close()

    async def telemetry():
        iteration = 0
        while time.monotonic() < deadline:
            manager.unavailable = iteration % 11 == 10
            try:
                await diagnostics.flush()
            except ConnectionError:
                counters["diagnostics_outages"] += 1
            iteration += 1
            await asyncio.sleep(.4)

    tracemalloc.start(10)
    baseline_tasks = set(asyncio.all_tasks())
    started = time.monotonic()
    deadline = started + duration
    snapshot(0, "cold")
    logger = logging.getLogger("xiaozhi.isolated.soak")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    old_handler = asyncio.get_running_loop().get_exception_handler()
    asyncio.get_running_loop().set_exception_handler(lambda loop, context: record_error(context.get("exception") or RuntimeError(context["message"]), "event-loop"))
    passed = False
    try:
        async with websockets.serve(backend, "127.0.0.1", 0, close_timeout=.3, logger=logger) as server:
            uri = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            workers = [asyncio.create_task(device_loop(i)) for i in range(device_count)]
            reporter = asyncio.create_task(telemetry())
            while time.monotonic() < deadline and not errors:
                await asyncio.sleep(min(10, max(.01, deadline - time.monotonic())))
                snapshot(time.monotonic() - started, "load")
                sample = samples[-1]
                print(f"SOAK {sample['seconds']}s rounds={sample['rounds']} registry={sample['registry']} tasks={sample['tasks']} pythonMB={sample['python_bytes']/1048576:.2f} threads={sample['threads']}", flush=True)
                if report_path:
                    report_path.write_text(json.dumps({"status": "running", "samples": samples, "counters": counters, "errors": errors}, indent=2), encoding="utf-8")
            deadline = time.monotonic()
            await asyncio.wait_for(asyncio.gather(*workers), 15)
            await reporter
            for device in list(all_clients):
                await device.close()
            if control.retiring_tasks:
                await asyncio.wait_for(asyncio.gather(*control.retiring_tasks), 5)
        manager.unavailable = False
        # Repeated flushes are intentional in the baseline: detect how many
        # are required to release a large batch of disconnected sessions.
        flushes = 0
        while diagnostics.connections and flushes < 10:
            await diagnostics.flush()
            flushes += 1
        await diagnostics.close()
        workers.clear()
        await asyncio.sleep(.3)
        snapshot(time.monotonic() - started, "quiescent")
        residue = [t for t in asyncio.all_tasks() - baseline_tasks if not t.done()]
        assert not residue, [str(t) for t in residue]
        assert not handlers and not all_clients and not control.connections and not control.locks
        assert not control.retiring_tasks and not model._active_streams
        assert not weak_connections, f"retained connections: {len(weak_connections)}"
        assert not diagnostics.connections
        assert not errors, errors
        assert counters["rounds"] >= device_count, "no meaningful load was executed"
        if duration >= 30:
            assert all(counters[name] for name in ("model_interruptions", "playback_interruptions", "hardware_commands"))
            if persistent_devices < device_count:
                assert counters['reconnects'] and counters['abrupt_losses']
        passed = True
    finally:
        asyncio.get_running_loop().set_exception_handler(old_handler)
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        report_path.write_text(json.dumps({"status": "passed" if passed else "failed",
            "requested_seconds": duration, "elapsed_seconds": round(time.monotonic() - started, 3),
            "virtual_devices": device_count, "transport": "real loopback WebSocket, ephemeral port",
            "persistent_devices": persistent_devices,
            "substitutes": ["deterministic LLM headers/chunks", "synthetic TTS packets", "virtual MCP hardware", "manager HTTP"],
            "production_touched": False, "physical_validation": False,
            "counters": counters, "errors": errors, "samples": samples,
            "python_final_bytes": current, "python_peak_bytes": peak,
            "diagnostics_final_flushes": locals().get("flushes")}, indent=2), encoding="utf-8")
