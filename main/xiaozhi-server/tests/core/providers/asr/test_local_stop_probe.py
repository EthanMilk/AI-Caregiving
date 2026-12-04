import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.providers.asr.fun_local import ASRProvider
from core.providers.asr.fun_local import RecognitionBusy
from core.utils.speech_input import capture_playback, remember_playback
from core.utils.audio_input import AudioInputUtterance
from core.utils.bilingual_english import BilingualEnglishVerifier
from core.utils.stop_recognizer import MAX_STOP_PCM_BYTES


def provider():
    result = object.__new__(ASRProvider)
    result.language, result.fast_stop = 'zh', True
    result._inference_lock = threading.Lock()
    result.model = SimpleNamespace(generate=MagicMock(return_value=[{'text':'<|zh|><|NEUTRAL|><|Speech|><|woitn|>停一下。'}]))
    return result


@pytest.mark.asyncio
@pytest.mark.parametrize('mode,speaking,expected',[
    ({'kind':'dictionary','query':'今'},False,'zh'),
    ({'kind':'dictionary','query':'apple'},False,'auto'),
    ({},False,'auto'),
    ({'kind':'dictionary','query':'今'},True,'auto'),
])
async def test_primary_language_uses_frozen_dictionary_context_not_the_expected_words(mode,speaking,expected):
    asr=provider()
    asr._english_lookup=SimpleNamespace(analyze=MagicMock())
    asr.model.generate.return_value=[{'text':'<|zh|><|Speech|>今天阳光真好。'}]
    playback=capture_playback(SimpleNamespace(education_mode=mode,client_is_speaking=speaking))
    await asr._recognize_complete(b'\0'*32000,playback=playback)
    assert asr.model.generate.call_args.kwargs['language']==expected


@pytest.mark.asyncio
@pytest.mark.parametrize(('primary', 'reviewed', 'kind', 'expected', 'reviewed_pcm'), [
    ('打开松下', '打开书架', '', '打开书架', True),
    ('打开松下', '打开松下', '', '打开松下', True),
    ('读第100', '读第一本', 'library', '读第一本', True),
    ('读第100', '读第二本', 'library', '读第100', True),
    ('读第100', '读第一本', '', '读第100', False),
    ('不要打开书架', '打开书架', '', '不要打开书架', False),
])
async def test_reading_command_review_requires_the_complete_matching_acoustic_result(
        primary, reviewed, kind, expected, reviewed_pcm):
    asr = provider()
    asr.model.generate.return_value = [{'text': f'<|zh|><|Speech|>{primary}。'}]
    verifier = SimpleNamespace(read_speech=MagicMock(return_value={'status': 'SPEECH', 'text': reviewed + '。'}))
    asr._english_lookup = SimpleNamespace(verifier=verifier, analyze=MagicMock())
    conn = SimpleNamespace(education_mode={'kind': kind})
    pcm = b'\0' * 32000

    result = await asr._recognize_text(pcm, playback=capture_playback(conn))

    assert result['content'].rstrip('。') == expected
    if reviewed_pcm:
        verifier.read_speech.assert_called_once_with(pcm)
    else:
        verifier.read_speech.assert_not_called()


@pytest.mark.asyncio
async def test_real_pcm_wrapper_keeps_frozen_playback_and_does_not_save_audio(tmp_path):
    asr = provider()
    asr.output_dir, asr.delete_audio_file = str(tmp_path), True
    asr.model.generate.return_value = [{'text': '<|zh|><|Speech|>你个去。'}]
    reviewer = SimpleNamespace(read_speech=MagicMock(return_value={'status': 'SPEECH', 'text': '停一下。'}))
    asr._english_lookup = SimpleNamespace(verifier=reviewer, analyze=MagicMock())
    conn = SimpleNamespace(client_is_speaking=True, interruption_mode='asr', sentence_id='story')
    remember_playback(conn, '小明在公园的长椅上看书。')
    utterance = AudioInputUtterance([b'\0' * 16000, b'\0' * 16000], playback=capture_playback(conn))
    result, path = await asr.speech_to_text_wrapper(utterance, 'test')
    assert result['content'] == '停一下。' and path is None
    reviewer.read_speech.assert_called_once_with(b'\0' * 32000)
    asr._english_lookup.analyze.assert_not_called()
    assert not list(tmp_path.iterdir())


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['absent', 'busy', 'failure'])
async def test_missing_or_busy_secondary_decoder_pauses_ambiguity_without_dictionary_or_chat(mode):
    asr = provider()
    asr.model.generate.return_value = [{'text': '<|zh|><|Speech|>你个去。'}]
    reviewer = None if mode == 'absent' else SimpleNamespace(read_speech=MagicMock(
        return_value={'status': 'BUSY'}, side_effect=RuntimeError('unavailable') if mode == 'failure' else None))
    asr._english_lookup = SimpleNamespace(verifier=reviewer, analyze=MagicMock())
    conn = SimpleNamespace(client_is_speaking=True, interruption_mode='asr', sentence_id='story')
    remember_playback(conn, '小明在公园的长椅上看书。')
    result = await asr._recognize_text(b'\0' * 32000, playback=capture_playback(conn))
    assert result['content'] == '你个去。' and result['_playbackUncertain']
    asr._english_lookup.analyze.assert_not_called()


@pytest.mark.asyncio
async def test_cancelled_playback_review_keeps_shared_native_lock_and_cannot_queue_another_decode():
    asr, entered, release = provider(), threading.Event(), threading.Event()
    asr.model.generate.return_value = [{'text': '<|zh|><|Speech|>你个去。'}]
    reviewer = object.__new__(BilingualEnglishVerifier)
    reviewer.lock = threading.Lock()
    stream = SimpleNamespace(accept_waveform=MagicMock(), result=SimpleNamespace(text='停一下。'),
                             set_option=MagicMock())
    def decoding(_):
        entered.set()
        assert release.wait(5)
    reviewer.model = SimpleNamespace(create_stream=MagicMock(return_value=stream),
                                     decode_stream=MagicMock(side_effect=decoding))
    asr._english_lookup = SimpleNamespace(verifier=reviewer, analyze=MagicMock())
    conn = SimpleNamespace(client_is_speaking=True, interruption_mode='asr', sentence_id='story')
    remember_playback(conn, '小明在公园的长椅上看书。')
    task = asyncio.create_task(asr._recognize_text(b'\0' * 32000, playback=capture_playback(conn)))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        stream.set_option.assert_any_call('hotwords', '')
        stream.set_option.assert_any_call('max_new_tokens', '24')
        assert stream.set_option.call_count == 2
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert reviewer.lock.locked()
        next_result = await asr._recognize_text(b'\0' * 32000, playback=capture_playback(conn))
        assert next_result['_playbackUncertain']
        assert next_result['_playbackAcousticDiagnostic']['status'] == 'BUSY'
        assert reviewer.model.decode_stream.call_count == 1
        asr._english_lookup.analyze.assert_not_called()
    finally:
        release.set()
    # The suite replaces asyncio.sleep with a no-delay stub. Synchronize
    # with the actual native lock rather than a scheduler-speed polling loop.
    assert await asyncio.to_thread(reviewer.lock.acquire, True, 5)
    reviewer.lock.release()


@pytest.mark.asyncio
async def test_chinese_barge_in_uses_same_audio_free_readback_instead_of_english_dictionary_search():
    asr = provider()
    asr.model.generate.return_value = [{'text': '<|zh|><|NEUTRAL|><|Speech|><|woitn|>你个去。'}]
    reviewer = SimpleNamespace(read_speech=MagicMock(return_value={'status': 'SPEECH', 'text': '停一下。'}))
    asr._english_lookup = SimpleNamespace(verifier=reviewer, analyze=MagicMock())
    conn = SimpleNamespace(client_is_speaking=True, interruption_mode='asr', sentence_id='story')
    remember_playback(conn, '小明在公园的长椅上看书。')
    pcm = b'\0' * 96000
    result = await asr._recognize_text(pcm, playback=capture_playback(conn))
    assert result['content'] == '停一下。'
    reviewer.read_speech.assert_called_once_with(pcm)
    asr._english_lookup.analyze.assert_not_called()


@pytest.mark.asyncio
async def test_quiet_chinese_input_keeps_normal_dictionary_verification_without_barge_in_review():
    asr = provider()
    asr.model.generate.return_value = [{'text': '<|zh|><|NEUTRAL|><|Speech|><|woitn|>看。'}]
    reviewer = SimpleNamespace(read_speech=MagicMock())
    asr._english_lookup = SimpleNamespace(verifier=reviewer, analyze=MagicMock(return_value=(None, None)))
    conn = SimpleNamespace(client_is_speaking=False, interruption_mode='asr', sentence_id='idle')
    await asr._recognize_text(b'\0' * 96000, playback=capture_playback(conn))
    reviewer.read_speech.assert_not_called()
    asr._english_lookup.analyze.assert_called_once()


@pytest.mark.asyncio
async def test_bilingual_primary_uses_auto_without_mutating_chinese_control_probe_language():
    asr=provider();asr._english_lookup=SimpleNamespace(analyze=MagicMock(return_value=(None,None)))
    await asr._recognize_text(b'\0'*32000)
    assert asr.model.generate.call_args.kwargs['language']=='auto'
    assert asr.language=='zh'
    await asr.recognize_stop_probe(b'\0'*32000,'test')
    assert asr.model.generate.call_args.kwargs['language']=='zh'


@pytest.mark.asyncio
async def test_cancelled_native_recognition_retains_its_bounded_slot_until_thread_finishes():
    asr=provider();release=threading.Event();entered=threading.Event();count=0;guard=threading.Lock()
    def slow(*args):
        nonlocal count
        with guard:
            count+=1
            if count==4:entered.set()
        assert release.wait(5)
        return []
    asr._generate=slow
    running=[asyncio.create_task(asr._bounded_generate(b'pcm',False,True)) for _ in range(4)]
    try:
        assert await asyncio.to_thread(entered.wait,5)
        with pytest.raises(RecognitionBusy):await asr._bounded_generate(b'fifth',False,True)
        running[0].cancel()
        with pytest.raises(asyncio.CancelledError):await running[0]
        with pytest.raises(RecognitionBusy):await asr._bounded_generate(b'still fifth',False,True)
    finally:
        release.set();await asyncio.gather(*running,return_exceptions=True)
    # The suite replaces asyncio.sleep with a no-delay stub. Wait on actual
    # capacity returned by all four workers instead of polling scheduler speed.
    def all_capacity_returned():
        acquired=0
        try:
            for _ in range(4):
                assert asr._inference_slots.acquire(timeout=5)
                acquired+=1
            assert not asr._inference_slots.acquire(blocking=False)
        finally:
            for _ in range(acquired):asr._inference_slots.release()
    await asyncio.to_thread(all_capacity_returned)


@pytest.mark.asyncio
async def test_stop_probe_never_waits_behind_a_busy_recognition_or_creates_files():
    asr = provider()
    asr.save_audio_to_file = MagicMock(side_effect=AssertionError('must not save probe audio'))
    asr._inference_lock.acquire()
    try:
        assert await asr.recognize_stop_probe(b'\0' * 16000, 'test') is None
        asr.model.generate.assert_not_called()
    finally:
        asr._inference_lock.release()
    result = await asr.recognize_stop_probe(b'\0' * 16000, 'test')
    assert result['content'] == '停一下。'
    asr.save_audio_to_file.assert_not_called()


@pytest.mark.asyncio
async def test_optional_cpu_stop_decoder_does_not_wait_for_the_regular_asr_model():
    asr=provider()
    recognized={'content':'停一下','source':'LOCAL_STOP'}
    asr._stop_recognizer=SimpleNamespace(recognize=MagicMock(return_value=recognized))
    asr._inference_lock.acquire()
    try:
        assert await asr.recognize_stop_probe(b'\0'*16000,'test')==recognized
    finally:
        asr._inference_lock.release()
    asr.model.generate.assert_not_called()
    asr._stop_recognizer.recognize.assert_called_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('text', ['停止播报。', '不要停止播报。'])
async def test_auxiliary_miss_keeps_primary_probe_and_complete_unmodified_input(text):
    asr=provider()
    asr._stop_recognizer=SimpleNamespace(recognize=MagicMock(return_value=None))
    asr.model.generate.return_value=[{'text':'<|zh|><|Speech|>'+text}]
    pcm=b'\x01\0'*32000+b'\x02\0'*48000
    result=await asr.recognize_stop_probe(pcm,'test')
    assert result['content']==text
    asr._stop_recognizer.recognize.assert_called_once_with(pcm)
    assert asr.model.generate.call_args.kwargs['input'] is pcm
    assert asr.model.generate.call_args.kwargs['language']=='zh'


@pytest.mark.asyncio
async def test_auxiliary_miss_still_does_not_queue_behind_busy_primary():
    asr=provider()
    asr._stop_recognizer=SimpleNamespace(recognize=MagicMock(return_value=None))
    asr._inference_lock.acquire()
    try:
        assert await asr.recognize_stop_probe(b'\0'*16000,'test') is None
        asr.model.generate.assert_not_called()
        asr._stop_recognizer.recognize.assert_called_once()
    finally:
        asr._inference_lock.release()


@pytest.mark.asyncio
async def test_english_support_keeps_primary_text_and_does_not_run_speculatively():
    asr=provider();asr.model.generate.return_value=[{'text':'<|zh|><|Speech|>查单词看。'}]
    asr._english_lookup=SimpleNamespace(analyze=MagicMock(return_value=(
        {'word':'cat','confidence':.86},{'scope':'explicit','status':'CANDIDATE','word':'cat','confidence':.86})))
    preview=await asr.recognize_preview(b'\0'*32000,'test')
    assert preview['content']=='查单词看。';asr._english_lookup.analyze.assert_not_called()
    final=await asr.enrich_lookup(b'\0'*32000,preview)
    assert final['content']==preview['content'] and final['englishCandidate']['word']=='cat'
    assert 'englishCandidate' not in preview
    assert final['_englishLookupDiagnostic']['status']=='CANDIDATE'
    asr._english_lookup.analyze.side_effect=RuntimeError('optional unavailable')
    assert await asr.enrich_lookup(b'\0'*32000,preview)==preview


@pytest.mark.asyncio
@pytest.mark.parametrize('text,source', [('停一下','LOCAL_STOP'),('待机','LOCAL_STANDBY')])
@pytest.mark.parametrize('primary', ['agree', '快递', '不要待机', '他刚才说停一下'])
async def test_final_control_requires_general_decoder_agreement_not_a_constrained_grammar_guess(text,source,primary):
    asr=provider()
    recognized={'content':text,'event':'Speech','language':'zh','source':source}
    asr._stop_recognizer=SimpleNamespace(recognize_control=MagicMock(return_value=recognized))
    spoken = text if primary == 'agree' else primary
    asr.model.generate.return_value=[{'text':'<|zh|><|Speech|>' + spoken}]
    actual = await asr.recognize_preview(b'\0'*16000,'test')
    if primary == 'agree':
        assert actual == recognized
    else:
        assert actual['content'] == primary and 'source' not in actual
    asr._stop_recognizer.recognize_control.assert_called_once_with(b'\0'*16000)


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['unknown','error','long','not_zh'])
async def test_unconfirmed_or_ineligible_short_path_preserves_the_whole_general_transcript(mode):
    asr=provider()
    decoder=MagicMock(return_value=None,side_effect=RuntimeError('busy') if mode=='error' else None)
    asr._stop_recognizer=SimpleNamespace(recognize_control=decoder)
    asr.model.generate.return_value=[{'text':'<|zh|><|Speech|>手机。'}]
    if mode=='not_zh': asr.language='auto'
    pcm=b'\0'*(MAX_STOP_PCM_BYTES+2 if mode=='long' else 16000)
    value=await asr.recognize_preview(pcm,'test')
    assert value['content']=='手机。'
    assert decoder.call_count==(0 if mode in ('long','not_zh') else 1)


@pytest.mark.asyncio
async def test_cancelled_probe_does_not_release_the_model_while_inference_is_running():
    asr, entered, release = provider(), threading.Event(), threading.Event()
    def generate(**_):
        entered.set()
        assert release.wait(5)
        return [{'text':'<|zh|><|Speech|>停一下'}]
    asr.model.generate.side_effect = generate
    task = asyncio.create_task(asr.recognize_stop_probe(b'\0' * 16000, 'test'))
    try:
        assert await asyncio.to_thread(entered.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert asr._inference_lock.locked()
        # A real request waits for the worker; no concurrent model entry.
        normal = asyncio.create_task(asyncio.to_thread(asr._generate, b'next'))
        await asyncio.sleep(.02)
        assert asr.model.generate.call_count == 1
        release.set()
        assert await asyncio.wait_for(normal, 5)
        assert not asr._inference_lock.locked()
    finally:
        release.set()


@pytest.mark.asyncio
@pytest.mark.parametrize('mode', ['disabled', 'auto_language', 'oversized', 'too_short'])
async def test_probe_configuration_and_audio_bounds(mode):
    asr, pcm = provider(), b'\0' * 16000
    if mode == 'disabled':
        asr.fast_stop = False
    elif mode == 'auto_language':
        asr.language = 'auto'
    elif mode == 'oversized':
        pcm = b'\0' * (MAX_STOP_PCM_BYTES+2)
    else:
        pcm = b'\0' * 5758
    assert await asr.recognize_stop_probe(pcm, 'test') is None
    asr.model.generate.assert_not_called()


@pytest.mark.asyncio
async def test_provider_passes_five_second_stop_and_preroll_to_optional_decoder_unchanged():
    asr=provider()
    recognized={'content':'停止播报','event':'Speech','language':'zh','source':'LOCAL_STOP'}
    asr._stop_recognizer=SimpleNamespace(recognize=MagicMock(return_value=recognized))
    pcm=b'\x01\0'*32000+b'\x02\0'*48000
    assert await asr.recognize_stop_probe(pcm,'test')==recognized
    asr._stop_recognizer.recognize.assert_called_once_with(pcm)
    asr.model.generate.assert_not_called()
