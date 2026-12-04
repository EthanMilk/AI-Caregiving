import asyncio
import threading
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from core.utils import child_safety, early_input_review
from core.utils.incremental_asr import prepare_audio_while_speaking, prepared_endpoint, reuse_prepared_audio
from core.utils.speech_input import capture_playback
from core.utils.voice_frames import CAPTURE, accepts_short_frames, capture_packet, packet_ms
from tests.core.providers.tts.test_gpt_sovits_stream import provider, Response


def test_wire_negotiation_and_capture_wrap(monkeypatch):
    conn = NS()
    hello = {'version': 1, 'transport': 'websocket'}
    params = {'sample_rate': 16000, 'channels': 1, 'format': 'opus', 'frame_duration': 60}
    assert accepts_short_frames(conn, hello, params, {'opus20_v1': True})
    assert not accepts_short_frames(conn, hello, params, {})
    assert not accepts_short_frames(conn, {**hello, 'version': 2}, params, {'opus20_v1': True})
    assert not accepts_short_frames(NS(conn_from_mqtt_gateway=True), hello, params, {'opus20_v1': True})
    # SILK code 0: one 20 ms or 60 ms frame.
    assert (packet_ms(b'\x08\x80'), packet_ms(b'\x18\x80')) == (20, 60)
    gaps = []
    monkeypatch.setattr('core.utils.audio_input.resync_capture', lambda conn: gaps.append(1))
    def pkt(seq, end):
        return CAPTURE.pack(b'XC', 20, 0, seq, end) + b'\x08\x80'
    assert capture_packet(conn, pkt(0, 0)) is None
    assert capture_packet(conn, pkt(0xffffffff, 0xfffffec0))[1] == 0xfffffec0
    assert capture_packet(conn, pkt(1, 0))[1] == 0
    assert capture_packet(conn, pkt(3, 640)) is None and gaps == [1]


@pytest.mark.asyncio
async def test_silence_can_reuse_exact_words_but_even_one_changed_sample_gets_full_asr():
    asr = NS(recognize_prepared_audio=AsyncMock(return_value={'content': '为什么天空是蓝色的', 'event': 'Speech'}))
    c = NS(asr=asr, client_have_voice=True, client_is_speaking=False, client_listen_mode='realtime',
           interruption_mode='asr', last_is_voice=False, client_voice_stop=False, asr_utterance_generation=1,
           audio_input_generation=3, session_id='unit', vad_silence_samples=1536, asr_audio=[b'\x20\0'*6000, bytes(3072)])
    playback = c.asr_playback_snapshot = capture_playback(c)
    prepare_audio_while_speaking(c, bytes(640), False)
    await c.asr_preparation.span.task
    c.asr_audio.append(bytes(5120)); c.vad_silence_samples = 4096
    prepare_audio_while_speaking(c, bytes(640), False)
    assert c.client_voice_stop
    pcm = b''.join(c.asr_audio)
    assert prepared_endpoint(c, pcm[:-2] + b'\x01\0') is None
    utterance = NS(generation=3, prepared_audio=prepared_endpoint(c, pcm))
    assert (await reuse_prepared_audio(c, utterance, pcm, playback))['content'] == '为什么天空是蓝色的'
    assert asr.recognize_prepared_audio.await_count == 1


@pytest.mark.asyncio
async def test_input_ticket_only_transfers_through_its_own_turn_and_approved_context(monkeypatch):
    c = NS(pet_settings={'bound': True, 'allowed': True, 'childId': 'demo', 'version': 2},
           session_id='unit', pet_input_generation=1, monitor_generation=4)
    async def review(conn, text, direction, *, owner, deadline, allow_arithmetic):
        assert deadline == owner.expires and not allow_arithmetic
        return {'allowed': True, '_reviewSnapshot': owner.issued}
    monkeypatch.setattr(child_safety, 'review', review)
    item = early_input_review.start(c, '为什么会下雨？')
    c.pet_input_generation += 1
    assert item.advance(item.text, 3)
    c.monitor_generation += 1
    assert item.advance(item.text, 4)
    assert await item.consume('另外的问题') is None
    assert (await item.consume(item.text))['_reviewSnapshot'] == child_safety.snapshot(c)
    child_safety.remember(c, '新上下文', '新回答')
    assert await item.consume(item.text) is None


@pytest.mark.asyncio
@pytest.mark.parametrize('change', ['same', 'new_text', 'new_policy'])
async def test_nonzero_quiet_tail_decodes_full_pcm_then_checks_original_review(change, monkeypatch):
    question = '为什么天空是蓝色的'
    answer = lambda text: {'content': text, 'event': 'Speech'}
    final_text = '为什么天空是红色的' if change == 'new_text' else question
    recognize = AsyncMock(side_effect=[answer(question), answer(final_text)])
    c = NS(asr=NS(recognize_prepared_audio=recognize), client_have_voice=True,
           client_is_speaking=False, client_listen_mode='realtime', interruption_mode='asr',
           last_is_voice=True, client_voice_stop=False, asr_utterance_generation=1,
           audio_input_generation=3, session_id='unit', vad_silence_samples=0,
           pet_settings={'bound': True, 'allowed': True, 'childId': 'demo', 'version': 2},
           asr_audio=[b'\x20\0'*16000])
    playback = c.asr_playback_snapshot = capture_playback(c)
    review = AsyncMock(return_value={'allowed': False})
    monkeypatch.setattr(child_safety, 'review', review)
    prepare_audio_while_speaking(c, c.asr_audio[0], True)
    assert c.asr_preparation.span is None
    c.last_is_voice = False
    c.vad_silence_samples = 1536
    c.asr_audio.append(bytes(3072))
    prepare_audio_while_speaking(c, bytes(640), False)
    await c.asr_preparation.span.task
    ticket = c.asr_preparation.span.input_review
    assert ticket is not None
    await ticket.task
    if change == 'new_policy':
        c.pet_settings['version'] += 1
    c.vad_silence_samples = 4096
    c.asr_audio.append(bytes(5118) + b'\x01\0')
    prepare_audio_while_speaking(c, c.asr_audio[-1], False)
    pcm = b''.join(c.asr_audio)
    utterance = NS(generation=3, prepared_audio=prepared_endpoint(c, pcm))
    assert await reuse_prepared_audio(c, utterance, pcm, playback) == answer(final_text)
    assert recognize.await_count == 2 and recognize.await_args.args[0] == pcm
    assert utterance.input_review is (ticket if change == 'same' else None)
    review.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('condition,early', [
    ('room_noise', True), ('unclassified_speech', False), ('new_words', False),
    ('too_soon', False), ('later_turn', True), ('post_interrupt', False),
    ('playing', False), ('partial_arithmetic', False), ('ordinary_question', False),
])
async def test_complete_arithmetic_can_reuse_the_quiet_tail_on_any_normal_s31_turn(
        condition, early, monkeypatch):
    text = {
        'partial_arithmetic': '三加四等于',
        'ordinary_question': '为什么水蒸气遇冷会变成水滴？',
    }.get(condition, '三加四等于几？')
    result = {'content': text, 'event': 'Speech'}
    recognize = AsyncMock(return_value=result)
    c = NS(
        asr=NS(recognize_prepared_audio=recognize), client_have_voice=True,
        client_is_speaking=False, client_listen_mode='realtime', interruption_mode='asr',
        last_is_voice=True, client_voice_stop=False, asr_utterance_generation=1,
        audio_input_generation=3, first_wake_audio_epoch=(3, 1), session_id='unit',
        vad_silence_samples=0, _vad_last_probability=.01,
        welcome_msg={'features': {'urgent_barge_in': True}},
        pet_settings={'bound': True, 'allowed': True, 'childId': 'demo', 'version': 2},
        asr_audio=[b'\x23\x01' * 9600],
    )
    if condition == 'later_turn':
        c.asr_utterance_generation += 1
    if condition == 'playing':
        c.client_is_speaking = True
    c.asr_playback_snapshot = capture_playback(c)
    if condition == 'post_interrupt':
        from dataclasses import replace
        c.asr_playback_snapshot = replace(c.asr_playback_snapshot, preroll_playback_reference=c.asr_playback_snapshot)
    review = AsyncMock(side_effect=lambda c, t, d, **kw: {
        'allowed': False, '_reviewSnapshot': kw['owner'].issued,
    })
    monkeypatch.setattr(child_safety, 'review', review)
    prepare_audio_while_speaking(c, c.asr_audio[0], True)

    c.last_is_voice = False
    c.vad_silence_samples = 1536
    c.asr_audio.append(b'\x1c\0' * 1536)
    prepare_audio_while_speaking(c, c.asr_audio[-1], False)
    original_span = c.asr_preparation.span
    if original_span is not None:
        await original_span.task
    assert not c.client_voice_stop

    c.vad_silence_samples = 4096 if condition == 'too_soon' else 5120
    sample = b'\x60\x01' if condition == 'unclassified_speech' else b'\x1e\0'
    c.asr_audio.append(sample * (c.vad_silence_samples - 1536))
    c.last_is_voice = condition == 'new_words'
    prepare_audio_while_speaking(c, c.asr_audio[-1], c.last_is_voice)
    assert c.client_voice_stop is early
    pcm = b''.join(c.asr_audio)
    preparation = prepared_endpoint(c, pcm)
    if early:
        assert preparation is original_span and recognize.await_count == 1
        assert original_span.input_review is not None
        assert review.await_args.kwargs['allow_arithmetic'] is True
        utterance = NS(generation=3, prepared_audio=preparation)
        assert await reuse_prepared_audio(c, utterance, pcm, c.asr_playback_snapshot) == result
        assert utterance.input_review is original_span.input_review
        assert (await utterance.input_review.consume(text))['allowed'] is False
    else:
        assert preparation is None
        if condition in {'post_interrupt', 'playing', 'partial_arithmetic'}:
            review.assert_not_awaited()


def test_review_reuse_respects_arithmetic_permission_without_repeating_general_reviews():
    conn = NS()
    arithmetic = '三加四等于几？'
    ordinary = '为什么天空是蓝色的'
    for text, issued, required, expected in (
        (arithmetic, False, True, False), (arithmetic, True, False, False),
        (arithmetic, True, True, True), (ordinary, False, True, True),
    ):
        ticket = early_input_review.InputReview(conn, text, allow_arithmetic=issued)
        conn.early_child_input = ticket
        assert ticket.matches(text, allow_arithmetic=required) is expected


@pytest.mark.parametrize('decision', ['allow', 'reject', 'stale'])
def test_local_first_packet_private_until_decision(monkeypatch, decision):
    tts = provider(url='http://127.0.0.1:9880/tts', cancel_url='http://127.0.0.1:9880/cancel', stream_sample_rate=16000)
    observed = threading.Event()
    resp = Response([bytes(1920)]); resp.status_code = 200
    monkeypatch.setattr(tts, '_post', lambda **kw: resp)
    monkeypatch.setattr('core.providers.tts.gpt_sovits_v2.SynthesisRequest.close', lambda _: None)
    job = tts.prepare_first_unit('current', '雨滴来自云里的水。')
    pending = tts.tts_text_queue.get_nowait()
    assert pending.content_detail is job
    wait = job.wait_for_approval
    def before_release():
        observed.set()
        return wait()
    monkeypatch.setattr(job, 'wait_for_approval', before_release)
    thread = threading.Thread(target=tts.render_private_first, args=(job,), daemon=True)
    thread.start()
    assert observed.wait(3) and tts.tts_audio_queue.empty()
    if decision == 'allow':
        assert job.approve(job.text)
    elif decision == 'reject':
        job.discard()
    else:
        tts.conn.monitor_generation = 2
        assert not job.approve(job.text)
    thread.join(3)
    assert not thread.is_alive()
    assert tts.tts_audio_queue.qsize() == (2 if decision == 'allow' else 0)

@pytest.mark.asyncio
async def test_new_hello_frozen_and_downlink_preserves_cached_60ms(monkeypatch):
    from core.handle.helloHandle import handleHelloMessage
    from core.handle.sendAudioHandle import _do_send_audio
    from unittest.mock import MagicMock
    import json
    c = NS(websocket=NS(send=AsyncMock()), welcome_msg={'transport':'websocket'}, logger=MagicMock(),
           conn_from_mqtt_gateway=False, sentence_id='reply', client_abort=False)
    params = {'format':'opus','sample_rate':16000,'channels':1,'frame_duration':60}
    hello = {'transport':'websocket','version':1,'features':{'opus20_v1':True},'audio_params':params}
    await handleHelloMessage(c,hello)
    await handleHelloMessage(c,{**hello,'features':{}})
    assert all(json.loads(call.args[0])['audio_params']['frame_duration']==20 for call in c.websocket.send.await_args_list)
    flow = {'sentence_id':'reply'}
    for packet,ms in ((bytes([8,128]),20),(bytes([24,128]),60)):
        await _do_send_audio(c,packet,flow)
        assert c.websocket.send.await_args.args[0] == b'XF' + bytes([ms]) + packet
    c.voice_frame_ms=60
    await _do_send_audio(c,bytes([24,128]),flow)
    assert c.websocket.send.await_args.args[0] == bytes([24,128])

@pytest.mark.asyncio
async def test_formal_start_sent_only_once_when_reviewed_unit_arrives(monkeypatch):
    from core.handle import sendAudioHandle as wire
    from core.providers.tts.dto.dto import SentenceType
    from unittest.mock import MagicMock
    c=NS(sentence_id='answer',wire_start_pending='answer',client_abort=False,client_is_speaking=False,
         logger=MagicMock(),tts=NS(tts_audio_first_sentence=True),calling=False)
    sent=AsyncMock()
    monkeypatch.setattr(wire,'send_tts_message',sent)
    monkeypatch.setattr(wire,'sendAudio',AsyncMock())
    await wire.sendAudioMessage(c,SentenceType.FIRST,None,'云里的水凝成雨滴。','answer')
    await wire.sendAudioMessage(c,SentenceType.MIDDLE,b'x',None,'answer')
    assert [call.args[1] for call in sent.await_args_list]==['start','sentence_start']
    assert c.wire_start_pending is None and c.client_is_speaking

def test_new_timings_do_not_invalidate_manager_v1_metrics():
    from core.utils.device_diagnostics import ConnectionDiagnostics
    d=ConnectionDiagnostics('00','unit')
    d.begin('AUDIO')
    for stage in ('input_review_wait','input_review_done','model_request','formal_unit_ready','tts_start','private_packet_ready','first_unit_allowed','first_audio'):
        d.mark(stage,'answer')
    d.finish(sentence='answer')
    sent=d.snapshot()['events'][-1]['durations']
    assert 'firstPacketMs' in sent and 'synthesisFirstPacketMs' not in sent and 'firstOutputReviewMs' not in sent
    assert 'inputReviewWaitMs' not in sent
    assert set(d.latest_formal_timing) >= {'synthesisFirstPacketMs','modelFirstSentenceMs','firstOutputReviewMs','inputReviewWaitMs'}
    assert not d.latest_formal_timing['acousticVerified']
