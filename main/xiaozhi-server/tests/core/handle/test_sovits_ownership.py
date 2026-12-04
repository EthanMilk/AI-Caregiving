import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from core.utils.sovits_ownership import SynthesisOwnership


@pytest.mark.asyncio
async def test_cancel_during_first_packet_wait_targets_only_current_gpu_owner():
    pipeline=SimpleNamespace(stop=MagicMock());owner=SynthesisOwnership(pipeline)
    entered=asyncio.Event();release=asyncio.Event()
    old,new="a"*32,"b"*32
    async def handle(req,**_):
        if req["old"]:entered.set();await release.wait()
        return SimpleNamespace()
    running=asyncio.create_task(owner.run(handle,old,{"old":True}))
    await entered.wait();assert owner.cancel(old);pipeline.stop.assert_called_once()
    release.set();await running
    async def handle_new(req,**_):
        assert owner.active==new;assert not owner.cancel(old);return SimpleNamespace()
    await owner.run(handle_new,new,{})
    pipeline.stop.assert_called_once();assert not owner.lock.locked()


@pytest.mark.asyncio
async def test_cancelled_queued_request_never_runs_and_stream_holds_ownership_until_closed():
    owner=SynthesisOwnership(SimpleNamespace(stop=MagicMock()))
    ended=asyncio.Event()
    async def stream():
        try:yield b"first";yield b"last"
        finally:ended.set()
    async def handle(req,**_):return SimpleNamespace(body_iterator=stream())
    response=await owner.run(handle,"a"*32,{})
    assert owner.lock.locked();assert await anext(response.body_iterator)==b"first"
    owner.cancel("b"*32)
    await response.body_iterator.aclose()
    assert ended.is_set() and not owner.lock.locked()
    called=False
    async def forbidden(*_,**__):
        nonlocal called;called=True
    result=await owner.run(forbidden,"b"*32,{})
    assert result.status_code==409 and not called and not owner.lock.locked()


@pytest.mark.asyncio
async def test_disconnect_before_stream_iteration_still_releases_both_ownership_and_background():
    owner=SynthesisOwnership(SimpleNamespace(stop=MagicMock()));closed=[]
    async def stream():yield b"not-yet-consumed"
    async def background():closed.append("vendor-lock-released")
    async def handle(req,**_):return SimpleNamespace(body_iterator=stream(),background=background)
    response=await owner.run(handle,"c"*32,{})
    assert owner.lock.locked()
    await response.background()
    await response.background()
    assert closed==["vendor-lock-released"] and not owner.lock.locked()


@pytest.mark.asyncio
async def test_owned_vendor_prints_are_private_through_stream_cleanup():
    from io import StringIO
    from core.utils.sovits_ownership import SynthesisConsole
    owner=SynthesisOwnership(SimpleNamespace(stop=MagicMock()))
    output=StringIO(); stream=SynthesisConsole(output,owner)
    stream.write('ready')
    async def chunks():
        print('private sentence', file=stream)
        yield b'audio'
    async def handle(req,**_):
        print('private reference',file=stream)
        return SimpleNamespace(body_iterator=chunks())
    response=await owner.run(handle,'f'*32,{})
    assert [chunk async for chunk in response.body_iterator]==[b'audio']
    stream.write('done')
    assert output.getvalue()=='readydone'
