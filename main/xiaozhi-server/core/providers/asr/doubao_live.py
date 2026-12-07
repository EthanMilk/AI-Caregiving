"""Stream one authorized microphone capture without publishing partial words."""
import asyncio
import re
import time

import aiohttp


PCM_BLOCK = 6400  # 200 ms at 16 kHz, mono PCM16.
TRANSCRIPTION_TAIL_SAMPLES = 3840  # Keep 240 ms for the 200 ms provider endpoint.
BOUNDARY_TOLERANCE_SAMPLES = 1920
TAIL_FLUSH_SAMPLES = 1024
TAIL_PACKET_BYTES = 1280
CLOCK_MASK = 0xffffffff
SEGMENT_FORMAT = re.compile(r'[\s，。！？；、,.!?;]+')


class LiveCapture:
    def __init__(self, provider, owner, origin, current, *, first_sample, interruption=None,
                 review_candidate=None, complete_question=None):
        self.provider = provider
        self.owner = owner
        self.current = current
        self.origin = origin
        self.first_sample = first_sample
        self.interruption = interruption
        self.definite_end = None
        self.complete_question = complete_question
        self.whole_question = False
        self.legacy_question = False
        self.quiet_samples = 0
        self.last_voice = None
        self.capture_contiguous = True
        self.boundary_delta_ms = None
        self.boundary_aligned_to_quiet = False
        self.review_candidate = review_candidate
        self.partial = None
        self.input_review = None
        self.review_attempted = False
        self.review_reason = 'NO_INTERIM_RESULT'
        self.rejected_question = None
        self.scope_pending_question = None
        self.late_scope_retry_at = 0.
        self.audio = bytearray()
        self.sendable = self.sent = 0
        self.uploaded = 0
        self.detached = False
        self.version = None
        self.final_pcm = None
        self.sent_final = None
        self.changed = asyncio.Event()
        self.task = asyncio.create_task(self._run())

    def feed(self, pcm, quiet_samples, *, end_sample=None, last_voice=None):
        if self.task.done():
            return
        self.audio.extend(pcm)
        indexed_end = (self.first_sample + len(self.audio) // 2) & CLOCK_MASK
        if end_sample is not None and end_sample != indexed_end:
            self.capture_contiguous = False
        previous_voice = self.last_voice
        self.last_voice = last_voice if last_voice is not None else (indexed_end - quiet_samples) & CLOCK_MASK
        if ((previous_voice is not None and self.last_voice != previous_voice)
                or not self.capture_contiguous):
            self.definite_end = self.partial = None
            if self.input_review is not None:
                self.input_review.discard()
                self.input_review = None
                self.review_attempted = False
                self.review_reason = 'SPEECH_CONTINUED'
        self.quiet_samples = quiet_samples
        self.sendable = max(0, len(self.audio) - max(0, quiet_samples - TRANSCRIPTION_TAIL_SAMPLES) * 2)
        self._prepare_review()
        self.changed.set()

    def seal(self, utterance):
        self.detached = True
        if self.input_review is not None and self.input_review.retain_at_endpoint():
            utterance.prepared_input_review = self.input_review
        self.changed.set()

    def cancel(self):
        if self.input_review is not None:
            self.input_review.discard()
        if not self.task.done():
            self.task.cancel()

    def hand_off_review(self, ticket):
        if ticket is None or ticket is not self.input_review:
            return False
        self.input_review = None
        return True

    def observe_partial(self, payload):
        """Use the provider boundary and local silence to start this turn's review."""
        result = payload.get('result') if isinstance(payload, dict) else None
        utterances = result.get('utterances') if isinstance(result, dict) else None
        if (not isinstance(utterances, list) or not utterances
                or any(not isinstance(unit, dict) for unit in utterances)):
            self.partial = None
            self.definite_end = None
            if not self.review_attempted:
                self.review_reason = 'NO_SEGMENT_BOUNDARY'
            return
        unit = utterances[-1]
        text, end = unit.get('text'), unit.get('end_time')
        if not isinstance(text, str) or type(end) is not int or not 0 < end <= self.sent // 32 + 40:
            self.definite_end = None
            self.partial = None
            if not self.review_attempted:
                self.review_reason = 'INVALID_SEGMENT_BOUNDARY'
            return
        whole = result.get('text')
        parts = [item.get('text') for item in utterances]
        if (not isinstance(whole, str) or not whole.strip()
                or not all(isinstance(part, str) and part.strip() for part in parts)
                or SEGMENT_FORMAT.sub('', whole) != SEGMENT_FORMAT.sub('', ''.join(parts))):
            self.definite_end = self.partial = None
            if not self.review_attempted:
                self.review_reason = 'UNCOVERED_TRANSCRIPT'
            return
        text, whole = text.strip(), whole.strip()
        from core.utils.s31_streaming_input import standalone_question
        self.legacy_question = len(text) >= 4 and (text.endswith(('？', '?', '吗', '嗎', '呢'))
                                                   or standalone_question(text.rstrip('。')))
        self.whole_question = bool(self.complete_question and self.complete_question(whole))
        complete = self.whole_question or self.legacy_question
        end_sample = (self.first_sample + end * 16) & CLOCK_MASK
        definite = all(item.get('definite') is True for item in utterances)
        self.definite_end = end_sample if complete and definite else None
        self.partial = (whole, end_sample, definite) if complete else None
        if self.input_review is not None and self.input_review.text != whole:
            self.input_review.discard()
            self.input_review = None
            self.review_attempted = False
        if self.partial is None and not self.review_attempted:
            self.review_reason = 'INCOMPLETE_SEGMENT'
        self._prepare_review()

    def _prepare_review(self):
        if (self.review_attempted or self.review_candidate is None or self.detached
                or self.partial is None or self.version is None):
            return
        words, end_sample, definite = self.partial
        if not words or not self.current():
            self.review_reason = 'TURN_NOT_CURRENT'
            return
        if self.quiet_samples < (1024 if definite else 2048):
            self.review_reason = 'AWAITING_QUIET'
            return
        if not self.capture_contiguous or self.last_voice is None:
            self.review_reason = 'CAPTURE_INDEX_GAP'
            return
        delta = self._clock_delta(end_sample, self.last_voice)
        self.boundary_delta_ms = round(delta / 16, 1)
        self.boundary_aligned_to_quiet = self._uploaded_quiet_end(delta, self.last_voice, definite)
        if abs(delta) > BOUNDARY_TOLERANCE_SAMPLES and not self.boundary_aligned_to_quiet:
            self.review_reason = 'BOUNDARY_TOO_FAR'
            return
        now = time.monotonic()
        if (words == self.rejected_question
                or words == self.scope_pending_question and now < self.late_scope_retry_at):
            return
        ticket, self.review_reason = self.review_candidate(words)
        if ticket is not None:
            self.review_attempted = True
            self.input_review = ticket
        elif self.review_reason == 'QUESTION_RULE':
            self.rejected_question = words
        else:
            # The bound policy may still be loading. Retry on a later audio event.
            self.scope_pending_question = words
            self.late_scope_retry_at = now + .064

    @staticmethod
    def _clock_delta(a, b):
        return ((a - b + 0x80000000) & CLOCK_MASK) - 0x80000000

    def _uploaded_quiet_end(self, delta, last_voice, definite):
        # The provider may include real, already uploaded silence in a definite
        # end marker. It cannot prove an earlier boundary or samples beyond the wire.
        if not definite or not BOUNDARY_TOLERANCE_SAMPLES < delta <= min(
                self.quiet_samples, TRANSCRIPTION_TAIL_SAMPLES):
            return False
        uploaded_end = (self.first_sample + self.uploaded // 2) & CLOCK_MASK
        return delta <= self._clock_delta(uploaded_end, last_voice)

    def stable_at(self, last_voice, *, acoustic_end=None):
        if self.definite_end is None or not self.capture_contiguous:
            return False
        delta = self._clock_delta(self.definite_end, last_voice)
        if acoustic_end is not None:
            uploaded_end = (self.first_sample + self.uploaded // 2) & CLOCK_MASK
            return (self.whole_question and self.interruption is None and self.last_voice == last_voice
                    and self._clock_delta(uploaded_end, last_voice) >= TRANSCRIPTION_TAIL_SAMPLES
                    and self._clock_delta(self.definite_end, acoustic_end) >= -512
                    and (abs(delta) <= BOUNDARY_TOLERANCE_SAMPLES
                         or self._uploaded_quiet_end(delta, last_voice, True)))
        if not self.legacy_question:
            return False
        return (abs(delta) <= BOUNDARY_TOLERANCE_SAMPLES
                or self._uploaded_quiet_end(delta, last_voice, True))

    async def finish(self, pcm, version, current):
        if (not self.detached or not self.sent or self.version != version or not current()
                or not self.current() or not pcm.startswith(self.audio[:self.sent])):
            self.cancel()
            return None
        uploaded_while_speaking = self.sent
        self.final_pcm = pcm
        self.changed.set()
        if self.task.cancelled():
            return None
        words = await asyncio.shield(self.task)
        if words is None or self.sent_final is None or not current():
            return None
        return words, uploaded_while_speaking // 32, round((time.monotonic() - self.sent_final) * 1000)

    async def _send(self, stream):
        provider = self.provider
        while self.current():
            pcm = self.final_pcm
            available = self.sendable - self.sent
            if pcm is not None:
                end = min(len(pcm), self.sent + PCM_BLOCK)
                final = end == len(pcm)
            elif not self.detached and available > 0 and (
                    available >= PCM_BLOCK
                    or self.quiet_samples >= TRANSCRIPTION_TAIL_SAMPLES
                    or self.quiet_samples >= TAIL_FLUSH_SAMPLES
                    and (available >= TAIL_PACKET_BYTES
                         or self.sent < len(self.audio) - self.quiet_samples * 2)):
                # Flush the voiced remainder, then keep advancing the provider's
                # silence clock with captured PCM while waiting for its boundary.
                pcm = self.audio
                end = self.sent + min(available, PCM_BLOCK)
                final = False
            else:
                self.changed.clear()
                await self.changed.wait()
                continue
            header = provider.generate_last_audio_default_header() if final else provider.generate_audio_default_header()
            packet = provider._frame(header, pcm[self.sent:end])
            first_overlap_packet = not self.sent and self.interruption is not None
            self.sent = end
            if final:
                self.sent_final = time.monotonic()
            await stream.send_bytes(packet)
            self.uploaded = end
            if not final:
                self._prepare_review()
            if first_overlap_packet and not final:
                provider.log_overlap_upload(self.interruption, self.origin, self.first_sample, end // 32)
            if final:
                return

    async def _run(self):
        try:
            return await asyncio.wait_for(self._exchange(), 33)
        except (aiohttp.ClientError, OSError, asyncio.TimeoutError, ValueError, TypeError, RuntimeError):
            return None

    async def _exchange(self):
        stream = reader = sender = None
        try:
            mode = await self.owner.availability()
            if not mode or mode['enabled'] is not False or not self.current():
                return None
            self.version = mode['version']
            stream, _ = await self.provider._ready_verified_stream(self.current)
            if stream is None:
                return None
            sender = asyncio.create_task(self._send(stream))
            reader = asyncio.create_task(self.provider._read_verified_final(
                stream, self.current, on_partial=self.observe_partial))
            done, _ = await asyncio.wait((sender, reader), return_when=asyncio.FIRST_COMPLETED)
            # The cloud's end marker is only useful after our final PCM.
            if reader in done and self.sent_final is None:
                return None
            await sender
            return await reader
        finally:
            for task in (sender, reader):
                if task is not None and not task.done():
                    task.cancel()
            tasks = [task for task in (sender, reader) if task is not None]
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            if stream is not None:
                self.provider._retire_verified_stream(stream)
