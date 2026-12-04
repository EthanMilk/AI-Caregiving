import threading
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from core.utils.bilingual_english import BilingualEnglishVerifier
from core.utils import bilingual_english


def verifier(text):
    value=object.__new__(BilingualEnglishVerifier)
    value.lock=threading.Lock()
    stream=SimpleNamespace(result=SimpleNamespace(text=text),accept_waveform=MagicMock(),set_option=MagicMock())
    value.model=SimpleNamespace(create_stream=MagicMock(return_value=stream),decode_stream=MagicMock())
    return value,stream


@pytest.mark.parametrize('recognized,primary,candidate,status',[
    ('Cat.','看。','cat','MATCH'),('查单词：cat。','查单词看。','cat','MATCH'),
    ('看。','看。','cat','PRIMARY_CHINESE'),('是。','是','ship','PRIMARY_CHINESE'),
    ('cat dog moon sun','看','cat','UNRESOLVED'),('dog','看','cat','UNRESOLVED'),
    ('','看','cat','NO_TRANSCRIPT'),('鸟。','看','dog','UNRESOLVED')])
def test_verification_requires_a_whole_word_and_preserves_chinese(recognized,primary,candidate,status):
    obj,stream=verifier(recognized);pcm=b'\0'*16000
    assert obj.verify(pcm,primary,candidate)==status
    rate,samples=stream.accept_waveform.call_args.args
    assert rate==16000 and len(samples)==8000+9600
    assert pcm==b'\0'*16000
    assert obj.lock.acquire(blocking=False);obj.lock.release()


def test_busy_or_ineligible_input_does_not_queue_more_model_work():
    obj,_=verifier('cat')
    for pcm in [b'',b'\0'*5758,b'\0'*480002,b'\0'*15999]:
        assert obj.verify(pcm,'看','cat')=='INVALID_AUDIO'
    obj.lock.acquire()
    try:assert obj.verify(b'\0'*16000,'看','cat')=='BUSY'
    finally:obj.lock.release()
    obj.model.create_stream.assert_not_called()


def test_general_readback_preserves_chinese_words_without_any_hotword_or_text_guess():
    obj, stream = verifier('停一下。')
    assert obj.read_speech(b'\0'*32000) == {'status': 'SPEECH', 'text': '停一下。'}
    assert obj.read_word(b'\0'*32000, '你个去。') == {'status': 'UNRESOLVED'}
    assert stream.accept_waveform.call_args.args[0] == 16000


def test_inference_error_releases_shared_slot_and_leaves_confirmation_available():
    obj,_=verifier('cat');obj.model.decode_stream.side_effect=RuntimeError('provider unavailable')
    assert obj.verify(b'\0'*16000,'看','cat')=='UNAVAILABLE'
    assert obj.lock.acquire(blocking=False);obj.lock.release()


@pytest.mark.parametrize('word',["internationalization", "mother-in-law", "can't", 'a'*32])
def test_full_dictionary_single_word_limits_are_shared_by_acoustic_readback(word):
    obj,_=verifier('查单词“'+word+'”。')
    assert obj.read_word(b'\0'*32000,'查单词')['word']==word


@pytest.mark.parametrize('word',['a'*33,'cat dog','cat--dog','-cat','cat-','cat/dog'])
def test_extended_limits_do_not_accept_sentences_or_invalid_word_shapes(word):
    obj,_=verifier('查单词“'+word+'”。')
    assert obj.read_word(b'\0'*32000,'查单词')['status']=='UNRESOLVED'


@pytest.mark.parametrize('recognized,expected',[('查单词。banana。','banana'),('查完单词，banana。','banana'),('Rabbit.','rabbit'),('elephant','elephant'),
    ('查单词“cat”。','cat'),('查单词“dog”。','dog'),('查单词“banana”。','banana'),('“rabbit”。','rabbit'),('查单词"cat"。','cat'),("查单词'elephant'。",'elephant')])
def test_open_readback_extracts_a_complete_word_without_requiring_a_teaching_word_list(recognized,expected):
    obj,_=verifier(recognized)
    assert obj.read_word(b'\0'*32000,'查单词本案。')=={'status':'WORD','word':expected}


@pytest.mark.parametrize('recognized',['banana and rabbit','这是我查到的banana','查单词banana，唱首歌','',
    '查单词“cat”。再唱首歌','查单词“cat dog”','查单词“cat\"','故事里提到“cat”'])
def test_open_readback_does_not_extract_words_from_arbitrary_sentences(recognized):
    obj,_=verifier(recognized)
    assert obj.read_word(b'\0'*32000,'查单词本案。')['status']==('NO_TRANSCRIPT' if not recognized.strip() else 'UNRESOLVED')


def test_devices_reuse_one_bounded_model_and_never_inject_a_hotword_prompt(tmp_path,monkeypatch):
    for name in ['conv_frontend.onnx','encoder.int8.onnx','decoder.int8.onnx','tokenizer/vocab.json','tokenizer/merges.txt','tokenizer/tokenizer_config.json']:
        target=tmp_path/name;target.parent.mkdir(exist_ok=True);target.write_bytes(b'fixture')
    factory=MagicMock(return_value=object())
    monkeypatch.setitem(sys.modules,'sherpa_onnx',SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_qwen3_asr=factory)))
    bilingual_english._load.cache_clear()
    try:
        first=BilingualEnglishVerifier(tmp_path);second=BilingualEnglishVerifier(tmp_path)
        assert first.model is second.model and first.lock is second.lock
        factory.assert_called_once()
        assert factory.call_args.kwargs['hotwords']==''
        assert factory.call_args.kwargs['max_new_tokens']==48
        assert factory.call_args.kwargs['provider']=='cpu'
    finally:bilingual_english._load.cache_clear()


def test_dictionary_context_and_open_readback_share_weights_without_stream_context_leak(tmp_path,monkeypatch):
    from core.utils.english_learning_asr import EnglishLearningRecognizer,UI_CONTEXT
    for name in ['conv_frontend.onnx','encoder.int8.onnx','decoder.int8.onnx','tokenizer/vocab.json','tokenizer/merges.txt','tokenizer/tokenizer_config.json']:
        target=tmp_path/name;target.parent.mkdir(exist_ok=True);target.write_bytes(b'fixture')
    streams=[]
    def create_stream():
        options={}
        stream=SimpleNamespace(result=SimpleNamespace(text='听拼写'),accept_waveform=MagicMock(),
            set_option=lambda key,value:options.__setitem__(key,value),options=options)
        streams.append(stream);return stream
    engine=SimpleNamespace(create_stream=create_stream,decode_stream=MagicMock())
    factory=MagicMock(return_value=engine)
    monkeypatch.setitem(sys.modules,'sherpa_onnx',SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_qwen3_asr=factory)))
    bilingual_english._load.cache_clear()
    try:
        plain=BilingualEnglishVerifier(tmp_path);context=EnglishLearningRecognizer(tmp_path)
        assert plain.model is context.model and plain.lock is context.lock
        factory.assert_called_once()
        pcm=b'\x10\x01'*16000
        assert context.read_speech(pcm)['status']=='SPEECH'
        assert streams[-1].options=={'hotwords':UI_CONTEXT,'max_new_tokens':'48'}
        engine.decode_stream.side_effect=RuntimeError('interrupted turn')
        assert context.read_speech(pcm)['status']=='UNAVAILABLE'
        engine.decode_stream.side_effect=None
        assert plain.read_speech(pcm)['status']=='SPEECH'
        assert streams[-1].options=={'hotwords':'','max_new_tokens':'24'}
        assert streams[0].options['hotwords']==UI_CONTEXT
        context.lock.acquire()
        try:assert plain.read_speech(pcm)['status']=='BUSY'
        finally:context.lock.release()
        assert len(streams)==3
        assert pcm==b'\x10\x01'*16000
    finally:bilingual_english._load.cache_clear()
