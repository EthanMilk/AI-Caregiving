from types import SimpleNamespace
import importlib.util
from pathlib import Path

import pytest
from core.utils.device_diagnostics import ConnectionDiagnostics, recording_window


def test_queued_recognition_keeps_its_recorded_endpoint_when_decoder_returns_late():
    clock = SimpleNamespace(mono=10., wall=1000.)
    d = ConnectionDiagnostics('02:00:00:00:00:01', 'test', lambda:clock.mono, lambda:clock.wall)
    timing = d.capture_asr()
    clock.mono += 5; clock.wall += 5
    d.asr_mark(timing, 'asr_done')
    assert recording_window(timing, 64000) == {
        'startedAt':998.,'endedAt':1000.,'durationMs':2000.,'clock':'SERVER_RECEIVED_PCM_ENDPOINT'}


@pytest.mark.parametrize('timing,length', [(None,32000), ({},32000),
    ({'endpoint_wall':float('nan')},32000), ({'endpoint_wall':1000},True),
    ({'endpoint_wall':1000},0), ({'endpoint_wall':1000},3), ({'endpoint_wall':1000},960002)])
def test_missing_or_invalid_capture_timing_is_never_invented(timing,length):
    assert recording_window(timing,length) is None


def test_first_overlapping_recording_is_not_replaced_by_a_later_matching_transcript():
    root=Path(__file__).resolve().parents[5]
    spec=importlib.util.spec_from_file_location('acoustic_time_scoring',root/'scripts/voice_accuracy_scoring.py')
    scoring=importlib.util.module_from_spec(spec);spec.loader.exec_module(scoring)
    def event(text,start,end):
        return {'at':110.,'route':'ASR_DECISION','capturedDuringPlayback':False,'asrText':text,
                'captureWindow':{'startedAt':start,'endedAt':end}}
    old=event('听拼音',90.,99.)
    early=event('听',98.,100.2)
    later_match=event('听拼音',100.2,103.)
    after=event('其他背景',104.,106.)
    unknown={'at':110.,'route':'ASR_DECISION','capturedDuringPlayback':False,'text':'听拼音'}
    groups=scoring.capture_decisions([old,early,later_match,after,unknown],100.,102.)
    assert groups=={'previous':[old],'target':[early,later_match],'later':[after],'unknown':[unknown]}
    assert groups['target'][0] is early


def test_capture_started_over_previous_playback_cannot_hide_its_overlapping_result():
    root=Path(__file__).resolve().parents[5]
    spec=importlib.util.spec_from_file_location('acoustic_time_scoring',root/'scripts/voice_accuracy_scoring.py')
    scoring=importlib.util.module_from_spec(spec);spec.loader.exec_module(scoring)
    old={'at':110.,'route':'ASR_DECISION','capturedDuringPlayback':True,'text':'old',
         'captureWindow':{'startedAt':90.,'endedAt':99.}}
    first={**old,'text':'incorrect','captureWindow':{'startedAt':99.,'endedAt':101.}}
    correct={**old,'text':'听拼音','capturedDuringPlayback':False,
             'captureWindow':{'startedAt':101.,'endedAt':104.}}
    groups=scoring.capture_decisions([old,first,correct],100.,102.)
    assert groups['previous']==[old] and groups['target']==[first,correct]
