import asyncio
import math
import threading
from unittest.mock import MagicMock
from types import SimpleNamespace

import numpy as np
import pytest
import requests
import soxr

from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import SentenceType
from core.providers.tts.gpt_sovits_v2 import TTSProvider


class RecordingEncoder:
    def __init__(self):
        self.buffer = np.empty(0, dtype=np.int16)
        self.frames = []

    def encode_pcm_to_opus_stream(self, pcm, final, callback):
        self.buffer = np.concatenate((self.buffer, np.frombuffer(pcm, dtype=np.int16)))
        while len(self.buffer) >= 960 or (final and len(self.buffer)):
            frame = np.zeros(960, dtype=np.int16)
            count = min(len(self.buffer), 960)
            frame[:count] = self.buffer[:count]
            self.buffer = self.buffer[count:]
            self.frames.append(frame)
            callback(b'opus-packet')


class Response:
    headers = {'Content-Type': 'audio/raw'}

    def __init__(self, chunks):
        self.chunks = chunks
        self.closed = False

    def raise_for_status(self):
        pass

    def iter_content(self, chunk_size):
        yield from self.chunks

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def close(self):
        self.closed = True


def provider(**config):
    result = TTSProvider({'url': 'http://local/tts', 'streaming_mode': 2,
                          'ref_audio_path': 'taiwan.wav', 'speed_factor': 1,
                          'seed': 42, **config}, True)
    result.conn = SimpleNamespace(sample_rate=16000, sentence_id='current',
                                  stop_event=threading.Event(), client_abort=False)
    result.current_sentence_id = 'current'
    result.opus_encoder = RecordingEncoder()
    return result


def test_opt_in_clause_streaming_does_not_wait_for_a_later_full_stop():
    tts = provider(clause_streaming=True)
    tts.is_first_sentence = False
    clause = '它每天都会跑到森林里找朋友，'
    tts.tts_text_buff = [clause]
    assert tts._get_segment_text() == clause[:-1]
    assert tts.processed_chars == len(clause)
    legacy = provider(clause_streaming=False)
    legacy.is_first_sentence = False
    legacy.tts_text_buff = [clause]
    assert legacy._get_segment_text() is None


def test_clause_streaming_preserves_the_existing_quote_boundary_guard():
    tts = provider(clause_streaming=True)
    tts.is_first_sentence = False
    tts.tts_text_buff = ['“我们可以一起慢慢往前走，']
    assert tts._get_segment_text() is None
    tts.tts_text_buff.append('最后一定会到达山顶。”大家一起出发了。')
    assert '最后一定会到达山顶' in tts._get_segment_text()


def test_grouped_clauses_keep_first_audio_fast_and_preserve_all_words_and_prosody():
    tts = provider(clause_streaming=True, clause_group_min_chars=24, preserve_punctuation=True)
    first = '从前，森林里住着一只小兔子。'
    tts.tts_text_buff = [first]
    a = tts._get_segment_text()
    assert a == first and not tts.is_first_sentence
    second = '它有点害怕，'
    tts.tts_text_buff.append(second)
    assert tts._get_segment_text() is None
    third = '但还是牵起朋友的手，一步一步走进温暖的阳光里。'
    tts.tts_text_buff.append(third)
    b = tts._get_segment_text()
    assert b and len(b) >= 24 and first + second + third == a + b
    assert tts.processed_chars == len(first + second + third)


def test_complete_sentence_does_not_wait_for_an_unrelated_later_cloud_delta():
    tts = provider(clause_streaming=True, clause_group_min_chars=24, preserve_punctuation=True)
    tts.is_first_sentence = False
    text = '像无数小手指在轻轻叩问。'
    tts.tts_text_buff = [text]
    assert tts._get_segment_text() == text


def test_opening_is_one_prosodic_group_and_later_groups_keep_existing_streaming(monkeypatch):
    tts = provider(stable_first_segment=True, text_split_method='cut5', stream_sample_rate=16000)
    requests_seen = []
    def post(**kw):
        requests_seen.append(kw['json'])
        return Response([b'\x01\x00' * 1000])
    monkeypatch.setattr(tts, '_post', post)
    tts.to_tts_stream('今天放学后，小雨看见了小狗。', lambda _: None)
    tts.to_tts_stream('小狗摇了摇尾巴，轻轻靠近了她。', lambda _: None)
    tts.current_sentence_id = tts.conn.sentence_id = 'next-turn'
    tts.to_tts_stream('接下来，我们一起慢慢往前走。', lambda _: None)
    assert [p['text_split_method'] for p in requests_seen] == ['cut0', 'cut5', 'cut0']
    assert all(p['ref_audio_path'] == 'taiwan.wav' and p['seed'] == 42 and p['speed_factor'] == 1
               for p in requests_seen)
    assert tts._request_payload('缓存试听')['text_split_method'] == 'cut5'


def test_semantic_prosody_waits_for_a_complete_sentence_instead_of_every_comma():
    tts=provider(clause_streaming=True,clause_group_min_chars=24,preserve_punctuation=True,
                 prosody_sentence_streaming=True)
    beginning='你把画纸的事情告诉我，'
    tts.tts_text_buff=[beginning]
    assert tts._get_segment_text() is None and tts.processed_chars==0
    ending='我正认真听着呢。'
    tts.tts_text_buff.append(ending)
    assert tts._get_segment_text()==beginning+ending
    assert tts.processed_chars==len(beginning+ending)
    tts.tts_text_buff.append('嗯。')
    assert tts._get_segment_text()=='嗯。'


def test_semantic_prosody_drains_all_sentences_and_flushes_the_short_tail_once():
    tts=provider(clause_streaming=True,preserve_punctuation=True,prosody_sentence_streaming=True)
    text='雨滴落在屋檐上，小猫伸出爪子接住了一滴。朋友看着它，轻轻地笑了。晚安'
    tts.tts_text_buff=[text];spoken=[]
    tts.to_tts_stream=lambda value,**_:spoken.append(value)
    tts._process_ready_text_stream()
    assert spoken==['雨滴落在屋檐上，小猫伸出爪子接住了一滴。','朋友看着它，轻轻地笑了。']
    tts._process_remaining_text_stream();tts._process_remaining_text_stream()
    assert ''.join(spoken)==text and spoken[-1]=='晚安'


def test_prosodic_groups_preserve_voice_parameters_and_keep_internal_commas_together():
    tts=provider(clause_streaming=True,prosody_sentence_streaming=True,text_split_method='cut5')
    first=tts._stream_payload('我在听呢，你慢慢说。','current')
    later=tts._stream_payload('别着急，我们接着聊。','current')
    assert first['text_split_method']==later['text_split_method']=='cut0'
    assert first['ref_audio_path']==later['ref_audio_path']=='taiwan.wav'
    assert first['speed_factor']==later['speed_factor']==1 and first['seed']==later['seed']==42
    assert 'emotion' not in first  # This pinned API has no such control.


def test_prosodic_long_sentence_can_start_at_a_safe_comma_without_cutting_quoted_speech():
    tts=provider(clause_streaming=True,preserve_punctuation=True,prosody_sentence_streaming=True)
    first='小猫走到了屋檐下并把湿透的尾巴轻轻放好，'
    tail='它看见门里的朋友正拿着一条柔软干燥的毛巾走过来'
    tts.tts_text_buff=[first+tail]
    assert tts._get_segment_text()==first
    quoted=provider(clause_streaming=True,preserve_punctuation=True,prosody_sentence_streaming=True)
    quoted.tts_text_buff=['小猫轻轻说：“我在雨里走了很久很久，终于走到有灯光的地方，']
    assert quoted._get_segment_text() is None


@pytest.mark.parametrize('prosody',[False,True])
def test_cancellation_before_http_headers_cancels_only_the_owned_synthesis(monkeypatch,prosody):
    tts = provider(cancel_url='http://local/tts/cancel',prosody_sentence_streaming=prosody)
    returned = Response([])
    returned.iter_content = MagicMock(return_value=iter([]))
    cancellation = []
    session = SimpleNamespace(trust_env=True, close=lambda: None,
        post=lambda url, **kw: cancellation.append((url, kw['json']['request_id'])))
    monkeypatch.setattr(requests, 'Session', lambda: session)
    def waiting(**kw):
        captured = tts.detach_response('current')
        assert captured.request_id == kw['headers']['X-Synthesis-Id']
        captured.close()
        return returned
    monkeypatch.setattr(tts, '_post', waiting)
    tts.to_tts_stream('旧故事还没收到合成首包。', lambda _: pytest.fail('Canceled audio emitted'))
    assert len(cancellation) == 1 and returned.closed
    returned.iter_content.assert_not_called()


def test_grouping_never_consumes_an_unclosed_quote_and_short_final_text_still_flushes():
    tts = provider(clause_streaming=True, clause_group_min_chars=24, preserve_punctuation=True)
    tts.is_first_sentence = False
    tts.tts_text_buff = ['小兔子轻轻地说：“我会陪着你，哪怕现在有一点害怕，']
    assert tts._get_segment_text() is None and tts.processed_chars == 0
    tts.tts_text_buff.append('我们也可以慢慢走。” 然后它们笑了。')
    assert tts._get_segment_text()
    # LAST uses the existing remainder path even when the last words are short.
    tts.tts_text_buff.append('晚安。')
    assert tts._get_segment_text() is None
    output = []
    tts.to_tts_stream = lambda text, **_: output.append(text)
    tts._process_remaining_text_stream()
    assert output and output[-1].endswith('晚安。')


def test_a_coalesced_model_delta_drains_ready_groups_without_waiting_for_another_delta():
    tts=provider(clause_streaming=True,clause_group_min_chars=24,preserve_punctuation=True)
    text=('窗外的雨滴敲着玻璃。小女孩抱着湿透的小猫走到便利店门口，店员递来一条干毛巾。'
          '她轻轻擦干小猫的耳朵，小猫终于不再发抖，安心地闭上眼睛。')
    tts.tts_text_buff=[text]
    spoken=[]
    tts.to_tts_stream=lambda segment,**_:spoken.append(segment)
    tts._process_ready_text_stream()
    assert len(spoken)>=3
    assert ''.join(spoken)==text[:tts.processed_chars]
    # No extra model delta arrives: LAST only flushes the short remaining tail.
    tts._process_remaining_text_stream()
    assert ''.join(spoken)==text and tts.processed_chars==len(text)
    tts._process_remaining_text_stream()
    assert ''.join(spoken)==text


@pytest.mark.parametrize('prosody',[False,True])
def test_cancellation_stops_the_ready_text_drain_before_a_following_old_group(prosody):
    tts=provider(clause_streaming=True,clause_group_min_chars=24,preserve_punctuation=True,prosody_sentence_streaming=prosody)
    tts.tts_text_buff=['窗外的雨滴敲着玻璃。小女孩抱着湿透的小猫走到便利店门口，店员递来一条干毛巾。']
    spoken=[]
    def speak(text,**_):
        spoken.append(text)
        tts.conn.sentence_id='new-command'
    tts.to_tts_stream=speak
    tts._process_ready_text_stream()
    stopped_at=tts.processed_chars
    tts._process_remaining_text_stream()
    assert len(spoken)==1 and tts.processed_chars==stopped_at


def test_partial_flush_keeps_the_cursor_at_the_real_end_so_later_text_is_not_lost():
    tts=provider(preserve_punctuation=True)
    first='窗外的雨滴敲着玻璃。'
    tts.tts_text_buff=[first]
    assert tts._get_segment_text()==first
    tts.tts_text_buff.append('小猫睡着了')
    spoken=[]
    tts.to_tts_stream=lambda segment,**_:spoken.append(segment)
    tts._process_remaining_text_stream()
    assert tts.processed_chars==len(first+'小猫睡着了')
    tts.tts_text_buff.append('雨停了。')
    tts._process_remaining_text_stream()
    assert spoken==['小猫睡着了','雨停了。']


@pytest.mark.parametrize('text,legacy_text', [
    ('你今天开心吗？','你今天开心吗？'),
    ('哇，真的太棒啦！','哇，真的太棒啦'),
    ('我们一起往前走吧。','我们一起往前走吧'),
])
def test_opt_in_prosody_preserves_meaningful_sentence_endings(text,legacy_text):
    tts = provider(preserve_punctuation=True)
    tts.tts_text_buff = [text]
    if text.startswith('哇'):
        tts.is_first_sentence = False
    assert tts._get_segment_text() == text
    legacy = provider(preserve_punctuation=False)
    legacy.tts_text_buff = [text]
    legacy.is_first_sentence = tts.is_first_sentence
    assert legacy._get_segment_text() == legacy_text


def test_prosody_keeps_punctuation_in_the_final_flush_without_speaking_emoji():
    tts = provider(preserve_punctuation=True)
    tts.tts_text_buff = ['😄“这真的很棒！”😄']
    tts.to_tts_stream = MagicMock()
    assert tts._process_remaining_text_stream()
    tts.to_tts_stream.assert_called_once_with('这真的很棒！', opus_handler=None)
    assert tts._normalize_segment_text('😄！！！😄') == ''


def test_canceled_request_never_waits_for_pcm_after_headers_arrive(monkeypatch):
    tts=provider();response=Response([]);response.iter_content=MagicMock(return_value=iter([]))
    def post(**kwargs):
        tts.conn.sentence_id='new'
        return response
    monkeypatch.setattr(tts,'_post',post)
    tts.to_tts_stream('旧句子',lambda _:None)
    response.iter_content.assert_not_called()
    assert response.closed and tts._active_synthesis is None


def test_detach_synthesis_cannot_close_a_different_sentence():
    tts=provider();old=Response([]);new=Response([])
    tts._active_synthesis=('old',old)
    assert tts.detach_response('unrelated') is None
    captured=tts.detach_response('old')
    tts._active_synthesis=('new',new)
    captured.close()
    assert old.closed and not new.closed
    assert tts._active_synthesis==('new',new)


def test_audio_is_emitted_before_eof_and_resampling_keeps_chunk_boundaries(monkeypatch):
    tts = provider()
    pcm = (np.sin(np.arange(32000) * (2 * math.pi * 440 / 32000)) * 12000).astype(np.int16)
    raw = pcm.tobytes()
    packets = []
    ended = False

    def chunks():
        nonlocal ended
        # Odd HTTP boundaries must not drop half of a 16-bit sample.
        yield raw[:5001]
        yield raw[5001:16001]
        assert packets, 'First Opus packet must be delivered before the HTTP stream ends'
        yield raw[16001:]
        ended = True

    response = Response(chunks())

    def post(**kwargs):
        assert kwargs['stream'] is True
        assert kwargs['json']['streaming_mode'] == 2
        assert kwargs['json']['media_type'] == 'raw'
        assert kwargs['json']['ref_audio_path'] == 'taiwan.wav'
        assert kwargs['json']['speed_factor'] == 1
        assert kwargs['json']['seed'] == 42
        return response

    monkeypatch.setattr(tts, '_post', post)
    tts.to_tts_stream('一加一等于二。', packets.append)
    assert ended and response.closed
    assert len(packets) == math.ceil(16000 / 960)
    actual = np.concatenate(tts.opus_encoder.frames)[:16000]
    expected = soxr.resample(pcm, 32000, 16000, quality='HQ')
    # Separate int16 quantization paths can differ by a few least-significant bits.
    assert np.max(np.abs(actual.astype(np.int32) - expected)) <= 3
    assert tts.tts_audio_queue.get_nowait() == (SentenceType.FIRST, None, '一加一等于二。', 'current')
    assert tts.tts_audio_queue.empty()


def test_cancellation_closes_http_and_discards_partial_pcm(monkeypatch):
    tts = provider(stream_sample_rate=16000)
    response = Response([b'\x01\x00' * 1000, b'\x01\x00' * 1000])
    monkeypatch.setattr(tts, '_post', lambda *a, **k: response)
    packets = []

    def emit(packet):
        packets.append(packet)
        tts.conn.client_abort = True

    tts.to_tts_stream('测试。', emit)
    assert len(packets) == 1
    assert response.closed
    assert len(tts.opus_encoder.buffer) == 0


def test_old_sentence_never_starts_a_request(monkeypatch):
    tts = provider()
    tts.conn.sentence_id = 'new'
    monkeypatch.setattr(tts, '_post', lambda *a, **k: pytest.fail('Stale sentence sent'))
    tts.to_tts_stream('旧消息。', lambda _: None)


def test_failure_before_first_audio_uses_buffered_fallback(monkeypatch):
    tts = provider()
    response = Response([])
    monkeypatch.setattr(tts, '_post', lambda *a, **k: response)
    fallback = []
    monkeypatch.setattr(TTSProviderBase, 'to_tts_stream', lambda self, text, handler: fallback.append(text))
    tts.to_tts_stream('重试。', lambda _: None)
    assert fallback == ['重试。']
    assert response.closed


def test_failure_after_first_audio_does_not_replay_the_sentence(monkeypatch):
    tts = provider(stream_sample_rate=16000)

    def chunks():
        yield b'\x01\x00' * 1000
        raise requests.ConnectionError('interrupted stream')

    response = Response(chunks())
    monkeypatch.setattr(tts, '_post', lambda *a, **k: response)
    monkeypatch.setattr(TTSProviderBase, 'to_tts_stream', lambda *a: pytest.fail('Duplicated speech'))
    packets = []
    with pytest.raises(requests.ConnectionError):
        tts.to_tts_stream('不要重复。', packets.append)
    assert len(packets) == 1
    assert response.closed
    assert len(tts.opus_encoder.buffer) == 0


def test_file_and_cache_requests_still_use_complete_wav(monkeypatch):
    tts = provider()
    calls = []

    def post(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(status_code=200, content=b'RIFF-complete-wav')

    monkeypatch.setattr(tts, '_post', post)
    assert asyncio.run(tts.text_to_speak('试听。', None)) == b'RIFF-complete-wav'
    assert calls[0]['json']['streaming_mode'] == 0
    assert calls[0]['json']['media_type'] == 'wav'


@pytest.mark.parametrize('value,mode', [(False, 0), (True, 1), ('yes', 1), (2, 2), ('3', 3)])
def test_stream_modes_keep_api_integer_values(value, mode):
    assert provider(streaming_mode=value).streaming_mode == mode


def test_non_streaming_uses_existing_pipeline(monkeypatch):
    tts = provider(streaming_mode=False)
    calls = []
    monkeypatch.setattr(TTSProviderBase, 'to_tts_stream', lambda self, text, handler: calls.append(text))
    tts.to_tts_stream('原流程。', lambda _: None)
    assert calls == ['原流程。']
