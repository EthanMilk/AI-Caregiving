import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core.providers.asr import fun_local
from core.utils import bilingual_english, english_lookup


def configuration(tmp_path):
    return {'model_dir': 'installed-primary', 'output_dir': str(tmp_path), 'language': 'zh',
            'fast_stop': True, 'fast_stop_model_dir': 'installed-stop',
            'english_lookup_model_dir': 'installed-english', 'english_bilingual_model_dir': 'installed-verifier'}


def test_primary_is_warmed_and_ready_while_optional_verifier_is_still_loading(monkeypatch, tmp_path):
    entered, release = threading.Event(), threading.Event()
    verifier = object()
    model = SimpleNamespace(generate=MagicMock(return_value=[{'text': '<|zh|><|Speech|>'}]))
    factory = MagicMock(return_value=model)
    monkeypatch.setattr(fun_local, 'AutoModel', factory)
    monkeypatch.setattr(fun_local, 'LocalStopRecognizer', lambda _: object())
    monkeypatch.setattr(english_lookup, 'EnglishLookupRecognizer', lambda *_, **kw: SimpleNamespace(verifier=kw.get('verifier')))

    def load_verifier(_):
        entered.set()
        release.wait(3)
        return verifier

    monkeypatch.setattr(bilingual_english, 'BilingualEnglishVerifier', load_verifier)
    with ThreadPoolExecutor(max_workers=1) as executor:
        pending = executor.submit(fun_local.ASRProvider, configuration(tmp_path), True)
        try:
            assert entered.wait(1)
            provider = pending.result(timeout=.3)
            assert model.generate.call_count == 1
            assert provider._english_lookup.verifier is None
            assert provider._stop_recognizer is not None
            assert not provider._optional_ready.is_set()
        finally:
            release.set()
        provider = pending.result(timeout=2)
        assert provider._optional_ready.wait(2)
        assert provider._english_lookup.verifier is verifier
        assert factory.call_count == model.generate.call_count == 1


def test_failed_warmup_cannot_report_ready_or_start_optional_loaders(monkeypatch, tmp_path):
    model = SimpleNamespace(generate=MagicMock(side_effect=RuntimeError('synthetic primary failure')))
    monkeypatch.setattr(fun_local, 'AutoModel', lambda **_: model)
    stop = MagicMock()
    monkeypatch.setattr(fun_local, 'LocalStopRecognizer', stop)
    with pytest.raises(RuntimeError, match='synthetic primary failure'):
        fun_local.ASRProvider(configuration(tmp_path), True)
    stop.assert_not_called()


def test_optional_load_failure_preserves_primary_recognition(monkeypatch, tmp_path):
    model = SimpleNamespace(generate=MagicMock(return_value=[{'text': '<|zh|><|Speech|>你是谁'}]))
    monkeypatch.setattr(fun_local, 'AutoModel', lambda **_: model)
    monkeypatch.setattr(fun_local, 'LocalStopRecognizer', MagicMock(side_effect=RuntimeError('unavailable stop model')))
    monkeypatch.setattr(english_lookup, 'EnglishLookupRecognizer', lambda *_, **kw: SimpleNamespace(verifier=None))
    monkeypatch.setattr(bilingual_english, 'BilingualEnglishVerifier', MagicMock(side_effect=RuntimeError('unavailable verifier')))
    provider = fun_local.ASRProvider(configuration(tmp_path), True)
    assert provider._optional_ready.wait(2)
    assert provider._english_lookup.verifier is None
    assert provider._generate(b'\0' * 32000)[0]['text'].endswith('你是谁')
    assert model.generate.call_count == 2


def test_primary_warmup_runs_once_and_no_optional_thread_without_config(monkeypatch, tmp_path):
    model = SimpleNamespace(generate=MagicMock(return_value=[]))
    monkeypatch.setattr(fun_local, 'AutoModel', lambda **_: model)
    provider = fun_local.ASRProvider({'model_dir': 'installed', 'output_dir': str(tmp_path), 'fast_stop': False}, True)
    assert provider._optional_ready.is_set()
    assert provider._optional_thread is None
    assert model.generate.call_count == 1
    provider._generate(b'\0' * 32000)
    assert model.generate.call_count == 2
