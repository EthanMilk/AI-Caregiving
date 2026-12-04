from types import SimpleNamespace
import uuid
import pytest
from core.handle.textHandler.ttsAckMessageHandler import TtsAckMessageHandler
from core.utils.device_diagnostics import ConnectionDiagnostics


@pytest.mark.asyncio
@pytest.mark.parametrize('reply_mark, source', [('model_request', 'CLOUD_TTS'), ('arithmetic_answer', 'RECORDING')])
async def test_device_write_is_joined_to_its_original_turn_even_after_reporting(reply_mark, source):
    observer = ConnectionDiagnostics('00:11:22:33:44:55', 'unit')
    conn = SimpleNamespace(diagnostics=observer, session_id='session',
                           welcome_msg={'features':{'playback_started_ack':True}})
    sentence = uuid.uuid4().hex
    observer.accept_asr({'origin': observer.clock(), 'vad_end_sample': 123456})
    observer.mark(reply_mark, sentence)
    assert observer.formal_capture_sample(sentence) is None
    observer.mark('first_unit_allowed', sentence)
    sample = observer.formal_capture_sample(sentence)
    assert sample == 123456 and observer.formal_capture_sample('previous') is None
    turn_id = observer.turn['id']
    observer.audio_source(sentence,source,'diana')
    observer.expect_output_receipt(sentence, sample is not None)
    observer.mark('first_audio', sentence)
    observer.finish('SENT', sentence)
    turn = observer.snapshot()['events'][0]
    assert turn['expectsPlayback'] and turn['voice'] == 'diana'
    observer.acknowledge([turn_id])
    msg = dict(state='first_audio_written',session_id='session',sentence_id=sentence,
               speech_end_to_write_ms=783)
    handler = TtsAckMessageHandler()
    await handler.handle(conn,dict(msg,session_id='previous'))
    await handler.handle(conn,dict(msg,speech_end_to_write_ms=True))
    assert not observer.snapshot()['events']
    await handler.handle(conn,msg)
    await handler.handle(conn,msg)
    receipt, = observer.snapshot()['events']
    assert receipt['turnId'] == turn_id and receipt['durations'] == {'deviceWriteMs':783}


def test_control_ack_reports_only_output_when_no_speech_endpoint_was_sent():
    observer = ConnectionDiagnostics('00:11:22:33:44:55', 'unit')
    sentence = uuid.uuid4().hex
    observer.begin('AUDIO')
    observer.mark('device_reply',sentence)
    observer.expect_output_receipt(sentence,False)
    observer.output_written(sentence,375)
    assert observer.snapshot()['events'][0]['durations'] == {}
