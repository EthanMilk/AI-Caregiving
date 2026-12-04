import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.utils.stop_recognizer import confirmed_stop, confirmed_standby, LocalStopRecognizer, MAX_STOP_PCM_BYTES


def result(text='停 一下', confidence=1.):
    return {'text':text,'result':[{'word':w,'conf':confidence} for w in text.split()]}


def test_independently_recognized_stop_keeps_its_real_source():
    assert confirmed_stop(result()) == {'content':'停一下','event':'Speech','language':'zh','source':'LOCAL_STOP'}


@pytest.mark.parametrize('text', ['听 一下','顶 一下','你 一下','想 一下','不要 停 下来',
    '不要 关机','不要 停止 播报','别 停止 播报','停止 播报 是 什么 意思',
    '停 一下 [unk]','打开 摄像头','调高 音量',''])
def test_similar_negated_incomplete_and_hardware_phrases_are_not_stop_results(text):
    assert confirmed_stop(result(text)) is None


def test_low_confidence_missing_words_or_inconsistent_words_cannot_stop_playback():
    assert confirmed_stop(result(confidence=.79)) is None
    assert confirmed_stop({'text':'停 一下'}) is None
    assert confirmed_stop({'text':'停 一下','result':[{'word':'听','conf':1.}]}) is None


@pytest.mark.parametrize('text', ['待机','待机 吧','请 待机','请 待机 吧','请 关机 吧'])
def test_standby_is_a_separate_complete_acoustic_result_not_an_early_stop(text):
    assert confirmed_stop(result(text)) is None
    assert confirmed_standby(result(text))['source']=='LOCAL_STANDBY'


@pytest.mark.parametrize('text', ['手机','快递','耳机','飞机','白鸡','待机 是 什么 意思','不要 待机','别 待机','我 不想 待机','待机 [unk]'])
def test_confusers_questions_and_negations_never_become_standby(text):
    assert confirmed_standby(result(text)) is None


def test_standby_requires_high_confidence_and_matching_word_alignment():
    assert confirmed_standby(result('待机',.89)) is None
    assert confirmed_standby({'text':'待机','result':[{'word':'快递','conf':1.}]}) is None


def test_decoder_state_is_never_reused_and_busy_recognition_does_not_queue():
    recognizer=object.__new__(LocalStopRecognizer)
    recognizer.model,recognizer.grammar=object(),'[]'
    recognizer.lock=threading.Lock()
    decoders=[]
    def create(*_):
        decoder=SimpleNamespace(SetWords=MagicMock(),AcceptWaveform=MagicMock(),
            FinalResult=lambda:'{"text":"停 一下","result":[{"word":"停","conf":1},{"word":"一下","conf":1}]}')
        decoders.append(decoder)
        return decoder
    recognizer.decoder_type=create
    for _ in range(2):
        assert recognizer.recognize(b'\0'*16000)['content']=='停一下'
    assert len(decoders)==2 and decoders[0] is not decoders[1]
    recognizer.lock.acquire()
    try:
        assert recognizer.recognize(b'\0'*16000) is None
    finally:
        recognizer.lock.release()
    assert len(decoders)==2


def test_whole_stop_with_preroll_reaches_decoder_but_oversize_input_is_not_truncated():
    recognizer=object.__new__(LocalStopRecognizer)
    recognizer.model,recognizer.grammar=object(),'[]'
    recognizer.lock=threading.Lock()
    decoder=SimpleNamespace(SetWords=MagicMock(), AcceptWaveform=MagicMock(),
        FinalResult=lambda:'{"text":"停止 播报","result":[{"word":"停止","conf":1},{"word":"播报","conf":1}]}')
    recognizer.decoder_type=MagicMock(return_value=decoder)
    complete=b'\x01\0'*32000+b'\x02\0'*48000
    assert len(complete)==MAX_STOP_PCM_BYTES
    assert recognizer.recognize(complete)['content']=='停止播报'
    decoder.AcceptWaveform.assert_called_once_with(complete)
    assert recognizer.recognize(complete+b'\0\0') is None
    assert recognizer.decoder_type.call_count==1
