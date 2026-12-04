from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from core.handle.reportHandle import enqueue_asr_report, enqueue_tts_report


@pytest.mark.parametrize('enqueue', [enqueue_asr_report, enqueue_tts_report])
def test_reporting_failure_logs_metadata_without_dialogue_or_exception_payload(enqueue):
    marker = 'PRIVATE_CHILD_DIALOGUE_DO_NOT_LOG'
    logger = MagicMock()
    logger.bind.return_value = logger
    conn = SimpleNamespace(read_config_from_api=True, need_bind=False,
                           report_tts_enable=True, report_asr_enable=True,
                           chat_history_conf=1, logger=logger,
                           report_queue=SimpleNamespace(put=MagicMock(side_effect=RuntimeError(marker))))
    enqueue(conn, marker, [])
    logged = str(logger.method_calls)
    assert marker not in logged
    assert 'RuntimeError' in logged
    assert str(len(marker)) in logged
