from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from core.providers.asr.fun_local import ASRProvider


def provider():
    value=object.__new__(ASRProvider)
    value.language='zh';value.recognition_timeout=12;value._english_lookup=object()
    value._recognize_complete=AsyncMock(return_value={'content':'听拼音'})
    value._finalize_listening=AsyncMock(return_value={'content':'ordinary preview'})
    return value


@pytest.mark.asyncio
@pytest.mark.parametrize('query,lesson', [('今',''), ('','zh')])
async def test_auto_preview_cannot_bypass_the_final_chinese_language_policy(query,lesson):
    value=provider();pcm=b'\x12\x01'*32000
    capture=SimpleNamespace(dictionary_query=query,lesson_language=lesson,client_is_speaking=False)
    original={'content':'S out.','language':'en'}
    assert await value.finalize_preview(pcm,original,capture)=={'content':'听拼音'}
    value._recognize_complete.assert_awaited_once_with(pcm,probe=False,playback=capture)
    value._finalize_listening.assert_not_awaited()
    assert original=={'content':'S out.','language':'en'}


@pytest.mark.asyncio
@pytest.mark.parametrize('query,lesson,speaking,language,bilingual', [
    ('apple','',False,'zh',True), ('','',False,'zh',True),
    ('今','',True,'zh',True), ('今','',False,'auto',True),
    ('今','',False,'zh',False),
])
async def test_unchanged_language_policy_keeps_existing_preview_and_playback_paths(query,lesson,speaking,language,bilingual):
    value=provider();value.language=language;value._english_lookup=object() if bilingual else None
    capture=SimpleNamespace(dictionary_query=query,lesson_language=lesson,client_is_speaking=speaking)
    pcm=bytes(64000);original={'content':'cat'}
    assert await value.finalize_preview(pcm,original,capture)=={'content':'ordinary preview'}
    value._recognize_complete.assert_not_awaited()
    value._finalize_listening.assert_awaited_once_with(pcm,original,capture)
