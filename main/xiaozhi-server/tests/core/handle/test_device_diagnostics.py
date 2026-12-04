import asyncio
import threading
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from core.utils.device_diagnostics import ConnectionDiagnostics, DeviceDiagnostics, report_loaded_voice_config
from core.handle.receiveAudioHandle import startToChat


class Clock:
    def __init__(self): self.now = 10.0
    def __call__(self): return self.now
    def step(self, value): self.now += value


def voice_config_connection():
    item = ConnectionDiagnostics("30:ed:a0:2b:76:d0", "current", wall=Clock())
    item.ready()
    return SimpleNamespace(
        diagnostics=item, llm=object(), stop_event=threading.Event(),
        config={"selected_module": {"ASR": "FunASR", "LLM": "GLM", "TTS": "Diana"}},
        _device_role_config={"bindingId": "board-a", "agentId": "role", "versionNo": 8,
                             "asrId": "FunASR", "llmId": "GLM", "ttsId": "Diana", "voiceId": "voice-a",
                             "unused": "private"},
    )


def test_voice_config_receipt_applies_only_after_both_audio_channels_open():
    conn = voice_config_connection()
    asr, tts = Future(), Future()
    report_loaded_voice_config(conn, tts, asr)
    asr.set_result(None)
    before = conn.diagnostics.snapshot()
    assert "voiceConfig" not in before
    tts.set_result(None)
    conn.diagnostics.acknowledge(set(), before.get("voiceConfig"))
    receipt = conn.diagnostics.snapshot()["voiceConfig"]
    assert receipt == {"bindingId": "board-a", "agentId": "role", "versionNo": 8, "voiceId": "voice-a",
                       "asrId": "FunASR", "llmId": "GLM", "ttsId": "Diana", "loadedAt": 10000}
    conn.diagnostics.acknowledge(set(), receipt)
    assert "voiceConfig" not in conn.diagnostics.snapshot()


@pytest.mark.parametrize("failure", ["provider_failed", "disconnected", "selection_mismatch"])
def test_unloaded_voice_config_is_never_reported_as_applied(failure):
    conn = voice_config_connection()
    if failure == "selection_mismatch":
        conn.config["selected_module"]["ASR"] = "DefaultASR"
    asr, tts = Future(), Future()
    report_loaded_voice_config(conn, tts, asr)
    asr.set_result(None)
    if failure == "disconnected":
        conn.diagnostics.disconnect()
    if failure == "provider_failed":
        tts.set_exception(RuntimeError("initialization failed"))
    else:
        tts.set_result(None)
    assert "voiceConfig" not in conn.diagnostics.snapshot()


@pytest.mark.asyncio
async def test_flush_does_not_skip_later_batches_when_disconnected_entries_are_removed():
    reporter = DeviceDiagnostics({'manager-api': {'url': 'http://isolated.invalid', 'secret': 'test'}}, Mock())
    expected = set()
    for index in range(80):
        item = reporter.connect(f'02:00:00:00:00:{index:02x}', str(index))
        expected.add(item.connection_id)
        if index < 35:
            item.disconnect()
    delivered = []
    async def post(*args, **kwargs):
        delivered.extend(item['connectionId'] for item in kwargs['json']['devices'])
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {'code': 0})
    reporter.client = SimpleNamespace(post=post)
    await reporter.flush()
    assert set(delivered) == expected
    assert len(delivered) == len(expected)
    assert len(reporter.connections) == 45


@pytest.mark.asyncio
async def test_flush_keeps_connections_added_while_awaiting_a_batch():
    reporter = DeviceDiagnostics({'manager-api': {'url': 'http://isolated.invalid', 'secret': 'test'}}, Mock())
    for index in range(26):
        reporter.connect(f'02:00:00:00:00:{index:02x}', str(index)).disconnect()
    added = None
    async def post(*args, **kwargs):
        nonlocal added
        if added is None:
            added = reporter.connect('02:00:00:00:01:00', 'new')
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {'code': 0})
    reporter.client = SimpleNamespace(post=post)
    await reporter.flush()
    assert list(reporter.connections) == ['new']


def observer():
    clock = Clock()
    return ConnectionDiagnostics('30:ED:A0:2B:76:D0', 'a'*32, clock, lambda: 1000 + clock.now), clock


@pytest.mark.parametrize('code', ['zh-TW-HsiaoChenNeural', 'zh-TW-HsiaoYuNeural', 'zh-TW-YunJheNeural'])
def test_edge_audio_marks_the_voice_when_the_first_packet_is_produced(monkeypatch, code):
    from core.providers.tts.base import TTSProviderBase
    from core.providers.tts.edge import TTSProvider

    report, _ = observer()
    report.begin('AUDIO')
    report.mark('model_request', 'current')
    provider = TTSProvider({'voice': 'zh-CN-XiaoxiaoNeural', 'private_voice': code}, True)
    provider.conn = SimpleNamespace(diagnostics=report)
    provider.current_sentence_id = 'current'
    packets = []

    def synthesize(_provider, _text, handle):
        assert 'voice' not in report.turn
        handle(b'first')
        handle(b'second')

    monkeypatch.setattr(TTSProviderBase, 'to_tts_stream', synthesize)
    provider.to_tts_stream('approved text', packets.append)
    assert packets == [b'first', b'second']
    assert report.turn['voice'] == code
    assert report.turn['audioSource'] == 'CLOUD_TTS'


def test_stale_or_unregistered_tts_voice_cannot_label_the_current_turn():
    report, _ = observer()
    report.begin('AUDIO')
    report.mark('model_request', 'current')
    report.audio_source('old', 'CLOUD_TTS', 'zh-TW-HsiaoChenNeural')
    assert 'audioSource' not in report.turn
    report.audio_source('current', 'CLOUD_TTS', 'unknown caller value')
    assert 'voice' not in report.turn


def test_audio_stages_measure_observed_speech_end_and_successful_first_packet():
    d, c = observer()
    d.voice(); c.step(.6); d.begin('AUDIO'); c.step(.2); d.mark('asr_done')
    d.start_policy(); c.step(.1); d.mark('policy_done'); d.mark('llm_start', 'sentence')
    c.step(.4); d.mark('llm_first', 'sentence'); d.mark('tts_start', 'sentence')
    c.step(.7); d.mark('first_audio', 'sentence'); c.step(.5); d.finish('SENT', 'sentence')
    result=d.snapshot()['events'][0]
    assert result['source']=='AUDIO' and result['outcome']=='SENT'
    assert result['durations']=={'vadMs':600,'asrMs':200,'policyMs':100,'llmFirstTokenMs':400,'llmToTtsMs':0,'ttsFirstPacketMs':700,'firstPacketMs':2000,'totalMs':2500}
    assert set(result)=={'id','kind','at','source','replyKind','durations','outcome'}


def test_reply_kinds_are_explicit_and_stale_generation_cannot_reclassify_current_turn():
    d,c=observer();d.start_policy();d.mark('model_request','old');d.begin('AUDIO')
    d.mark('model_request','new');d.mark('fixed_reply','old')
    assert d.turn['replyKind']=='MODEL'
    d.mark('fallback_reply','new');assert d.turn['replyKind']=='FALLBACK'
    d.begin('AUDIO');d.mark('fixed_reply','fixed');assert d.turn['replyKind']=='FIXED'


def test_manual_stop_origin_does_not_count_prior_recording_time():
    d,c=observer();d.voice();c.step(4);d.end_speech();c.step(.02);d.begin('AUDIO')
    assert d.turn['durations']['vadMs']==20


def test_text_turn_has_no_fabricated_asr_or_voice_duration():
    d,c=observer();d.start_policy();d.mark('llm_start','s');c.step(.1);d.mark('first_audio','s');d.finish('SENT','s')
    e=d.snapshot()['events'][0]
    assert e['source']=='TEXT' and 'asrMs' not in e['durations']


def test_old_sentence_cannot_complete_or_mark_a_new_audio_turn():
    d,c=observer();d.start_policy();d.mark('llm_start','old');d.begin('AUDIO')
    d.finish('INTERRUPTED','old')
    assert d.turn['source']=='AUDIO'
    d.mark('llm_start','new');d.mark('first_audio','old');d.finish('SENT','old')
    assert 'firstPacketMs' not in d.turn['durations']
    d.mark('first_audio','new');d.finish('SENT','new')
    assert [e['outcome'] for e in d.snapshot()['events']]==['INTERRUPTED','SENT']


def test_tts_stop_without_audio_is_not_success():
    d,c=observer();d.start_policy();d.mark('llm_start','s');d.finish('SENT','s')
    assert d.snapshot()['events'][0]['outcome']=='NO_AUDIO'


def test_disconnect_is_idempotent_and_not_revived_by_late_ready():
    d,c=observer();d.ready();d.disconnect('IDLE_TIMEOUT');d.ready();d.disconnect('CLIENT_CLOSED')
    assert d.snapshot()['state']=='DISCONNECTED' and d.snapshot()['reason']=='IDLE_TIMEOUT'


def test_events_are_bounded_and_acknowledgement_keeps_new_events():
    d,c=observer()
    for _ in range(120):d.fault('ASR_EMPTY')
    snapshot=d.snapshot();assert len(snapshot['events'])==100
    d.fault('LLM_FAILED');d.acknowledge({e['id'] for e in snapshot['events']})
    assert [e['code'] for e in d.snapshot()['events']]==['LLM_FAILED']


def test_stalled_turn_is_failed_and_released_but_idle_connection_is_not():
    d,c=observer();c.step(1000);assert not d.expire_turn()
    d.start_policy();c.step(121);assert d.expire_turn()
    assert d.turn is None and d.events[-1]['outcome']=='ERROR'
    assert d.events[-2]['code']=='TURN_TIMEOUT'


def test_long_story_with_real_audio_progress_is_not_closed_at_two_minutes():
    d,c=observer(); d.start_policy(); d.mark('llm_start','story'); d.mark('first_audio','story')
    for _ in range(5):
        c.step(40); d.audio_progress('story')
        assert not d.expire_turn()
    c.step(121)
    assert d.expire_turn()  # A genuinely stalled stream still times out.


def test_heartbeat_and_late_audio_from_old_turn_do_not_extend_a_stalled_reply():
    d,c=observer(); d.start_policy(); d.mark('llm_start','new')
    c.step(119); d.audio_progress('old'); d.touch(); c.step(2)
    assert d.expire_turn()


def test_streaming_watchdog_has_an_absolute_upper_bound_even_with_audio():
    d,c=observer(); d.start_policy(); d.mark('llm_start','story')
    c.step(601); d.audio_progress('story')
    assert d.expire_turn()


def test_recovery_notice_does_not_interrupt_an_active_voice_turn():
    d,c=observer();d.start_policy();d.fault('DIAGNOSTICS_RECOVERED')
    assert d.turn is not None


def test_failed_turn_fallback_is_still_subject_to_processing_timeout():
    d,c=observer();d.start_policy();d.mark('llm_start','s');d.fault('LLM_FAILED')
    assert d.turn is None
    d.mark('tts_start','s');c.step(121)
    assert d.expire_turn() and d.reply is None
    assert not d.expire_turn()


def test_late_synthesis_does_not_revive_disconnected_diagnostics():
    d,c=observer();d.disconnect();d.mark('tts_start','old');c.step(500)
    assert d.reply is None and not d.expire_turn()


@pytest.mark.asyncio
async def test_asr_finishing_after_connection_close_cannot_start_another_turn():
    import threading
    from core.handle.receiveAudioHandle import startToChat
    conn=SimpleNamespace(stop_event=threading.Event())
    conn.stop_event.set()
    await startToChat(conn,'late result')


@pytest.mark.asyncio
async def test_failed_upload_retains_events_for_retry_and_never_sends_text():
    reporter=DeviceDiagnostics({'manager-api':{'url':'http://manager','secret':'secret'}},Mock())
    d=reporter.connect('30:ed:a0:2b:76:d0','a'*32);d.fault('LLM_FAILED')
    response=Mock();response.raise_for_status.side_effect=RuntimeError('outage')
    reporter.client=SimpleNamespace(post=AsyncMock(return_value=response))
    with pytest.raises(RuntimeError):await reporter.flush()
    assert len(d.events)==1
    response.raise_for_status.side_effect=None;response.json.return_value={'code':0}
    await reporter.flush();assert not d.events
    payload=reporter.client.post.call_args.kwargs['json']
    assert 'content' not in str(payload) and 'prompt' not in str(payload)


@pytest.mark.asyncio
async def test_disconnect_during_upload_requires_a_terminal_snapshot_before_removal():
    reporter=DeviceDiagnostics({'manager-api':{'url':'http://manager','secret':'secret'}},Mock())
    d=reporter.connect('30:ed:a0:2b:76:d0','a'*32)
    response=Mock();response.json.return_value={'code':0}
    async def post(*a,**k):d.disconnect();return response
    reporter.client=SimpleNamespace(post=AsyncMock(side_effect=post))
    await reporter.flush();assert d.connection_id in reporter.connections
    await reporter.flush();assert d.connection_id not in reporter.connections


@pytest.mark.asyncio
async def test_recovery_is_reported_even_when_the_session_closed_during_outage(monkeypatch):
    reporter=DeviceDiagnostics({'manager-api':{'url':'http://manager','secret':'secret'}},Mock())
    d=reporter.connect('30:ed:a0:2b:76:d0','a'*32);d.fault('POLICY_UNAVAILABLE');d.disconnect()
    failure=Mock();failure.raise_for_status.side_effect=RuntimeError('outage')
    success=Mock();success.json.return_value={'code':0}
    client=SimpleNamespace(post=AsyncMock(side_effect=[failure,success,success]),aclose=AsyncMock())
    reporter.client=client
    count=0
    async def next_iteration(*a):
        nonlocal count
        count+=1
        if count==3:raise asyncio.CancelledError()
    monkeypatch.setattr('core.utils.device_diagnostics.asyncio.sleep',next_iteration)
    with pytest.raises(asyncio.CancelledError):await reporter._run()
    last=client.post.call_args.kwargs['json']['devices'][0]
    assert [e['code'] for e in last['events']]==['DIAGNOSTICS_RECOVERED']
    assert not reporter.connections


@pytest.mark.asyncio
async def test_watchdog_closes_unresponsive_connection_without_reporting_false_liveness(monkeypatch):
    reporter=DeviceDiagnostics({},Mock());d=reporter.connect('30:ed:a0:2b:76:d0','a'*32)
    conn=SimpleNamespace(diagnostics=d,stop_event=Mock(is_set=lambda:False),websocket=SimpleNamespace(ping=AsyncMock(side_effect=TimeoutError())),close=AsyncMock())
    async def no_sleep(*a):return
    monkeypatch.setattr('core.utils.device_diagnostics.asyncio.sleep',no_sleep)
    await reporter.probe(conn)
    conn.close.assert_awaited_once();assert conn.diagnostic_close_reason=='HEARTBEAT_TIMEOUT'
    assert d.events[-1]['code']=='HEARTBEAT_TIMEOUT'


@pytest.mark.asyncio
async def test_pong_updates_liveness_without_application_messages(monkeypatch):
    reporter=DeviceDiagnostics({},Mock());d,c=observer();c.step(20)
    stop=Mock();stop.is_set.side_effect=[False,True]
    pong=asyncio.get_running_loop().create_future();pong.set_result(0)
    conn=SimpleNamespace(diagnostics=d,stop_event=stop,websocket=SimpleNamespace(ping=AsyncMock(return_value=pong)),close=AsyncMock())
    async def no_sleep(*a):return
    monkeypatch.setattr('core.utils.device_diagnostics.asyncio.sleep',no_sleep)
    await reporter.probe(conn)
    assert d.last_seen==1030000 and d.last_activity==1010000
    conn.close.assert_not_awaited()
