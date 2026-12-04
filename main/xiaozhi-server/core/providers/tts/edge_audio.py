"""Decode the Edge service's MP3 stream as it arrives."""
import asyncio
from contextlib import suppress
import os
from pathlib import Path
import subprocess
import time
import wave
import numpy as np


def take_reference_request(sentence):
    """One local, short-lived request for the approved downlink of a single turn."""
    path = os.environ.get("XIAOZHI_S31_RENDER_REFERENCE")
    if not path or len(sentence) != 32 or any(c not in '0123456789abcdef' for c in sentence):
        return None
    arm = Path(path)
    try:
        if not 0 <= time.time() - arm.stat().st_mtime <= 90:
            return None
        arm.rename(arm.with_name(sentence + ".claimed"))
        return arm.with_name(sentence + ".wav")
    except OSError:
        return None


def write_reference(path, rate, pcm):
    try:
        with wave.open(str(path), 'wb') as stream:
            stream.setparams((1, 2, rate, 0, 'NONE', ''))
            stream.writeframes(pcm)
    except OSError:
        return


async def trim_unit_edges(chunks, rate, enabled):
    """Keep quiet inside a spoken unit. Drop encoder silence at its outer edges."""
    if not enabled:
        async for chunk in chunks:
            yield chunk
        return
    step = (rate // 100) * 2
    onset_margin, end_margin, max_hold = step * 4, step * 18, step * 200
    carry = b""
    quiet = bytearray()
    speaking = False
    quiet_sent = 0
    async for chunk in chunks:
        block = carry + chunk
        stop = len(block) // step * step
        carry = block[stop:]
        ready = bytearray()
        for start in range(0, stop, step):
            frame = block[start:start + step]
            wave = np.frombuffer(frame, dtype='<i2')
            if wave.max() <= 96 and wave.min() >= -96:
                quiet.extend(frame)
                if not speaking:
                    del quiet[:max(0, len(quiet) - onset_margin)]
                elif quiet_sent < end_margin or len(quiet) > max_hold:
                    ready.extend(quiet[:step])
                    del quiet[:step]
                    quiet_sent += step
            else:
                ready.extend(quiet)
                quiet.clear()
                ready.extend(frame)
                speaking = True
                quiet_sent = 0
        if ready:
            yield bytes(ready)
    if len(carry) % 2:
        raise ValueError("Incomplete PCM sample")
    tail = np.frombuffer(carry, dtype='<i2')
    if tail.size and (tail.max() > 96 or tail.min() < -96):
        yield bytes(quiet) + carry
    elif speaking and quiet_sent < end_margin:
        last = (bytes(quiet) + carry)[:end_margin - quiet_sent]
        if last:
            yield last


async def open_decoder(ffmpeg, sample_rate):
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    return await asyncio.create_subprocess_exec(
        ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "mp3",
        "-probesize", "512", "-analyzeduration", "0", "-i", "pipe:0",
        "-ac", "1", "-ar", str(sample_rate), "-c:a", "pcm_s16le",
        "-f", "s16le", "-flush_packets", "1", "pipe:1",
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, **options,
    )


async def close_decoder(decoder):
    if decoder.returncode is None:
        with suppress(ProcessLookupError):
            decoder.kill()
        decoder.stdin.close()
        await decoder.stdout.read()
    await decoder.wait()


class PreparedDecoder:
    """An empty, expiring decoder. A speech unit owns it only after take()."""

    def __init__(self):
        self.pending = None

    def prepare(self, ffmpeg, rate):
        if self.pending is None:
            job = asyncio.create_task(open_decoder(ffmpeg, rate))
            timer = asyncio.get_running_loop().call_later(25, self.expire)
            self.pending = (ffmpeg, rate, job, timer)

    def take(self, ffmpeg, rate):
        if self.pending is None or self.pending[:2] != (ffmpeg, rate):
            return None
        _, _, job, timer = self.pending
        self.pending = None
        timer.cancel()
        return job

    def expire(self):
        if self.pending is not None:
            entry, self.pending = self.pending, None
            entry[3].cancel()
            return asyncio.create_task(self._dispose(entry[2]))

    @staticmethod
    async def _dispose(job):
        try:
            await close_decoder(await job)
        except (OSError, RuntimeError):
            pass


async def decode_mp3(chunks, ffmpeg, sample_rate, prepared=None):
    first = asyncio.create_task(anext(chunks, None))
    job = prepared or asyncio.create_task(open_decoder(ffmpeg, sample_rate))
    try:
        decoder = await asyncio.shield(job)
    except BaseException:
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        await PreparedDecoder._dispose(job)
        raise

    async def feed():
        try:
            head = await first
            if head:
                decoder.stdin.write(head)
                await decoder.stdin.drain()
            async for chunk in chunks:
                decoder.stdin.write(chunk)
                await decoder.stdin.drain()
        finally:
            decoder.stdin.close()

    writer = asyncio.create_task(feed())
    try:
        while pcm := await asyncio.wait_for(decoder.stdout.read(sample_rate // 25 * 2), 65):
            if writer.done():
                writer.result()
            yield pcm
        await writer
        if await decoder.wait():
            raise RuntimeError("Edge MP3 decoding failed")
    finally:
        writer.cancel()
        first.cancel()
        await close_decoder(decoder)
        await asyncio.gather(writer, first, return_exceptions=True)
