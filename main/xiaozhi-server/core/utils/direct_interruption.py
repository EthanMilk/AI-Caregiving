"""Detect a second speaker against the audio actually sent on this duplex connection."""
from collections import deque
from dataclasses import replace
from core.utils.fast_stop import capture_epoch
import time

import numpy as np
import opuslib_next


RATE = 4000
WINDOW = 320  # 80 ms; waveform correlation spans several pitch periods.
HOP = 160
RMS_FLOOR = 34.0  # Signed 16-bit, after the device's acoustic echo canceller.
PROBE_WINDOW = 3840  # 240 ms of post-playback microphone history.
PROBE_VOICE = 1920  # At least 120 ms of supported speech in that window.
ONSET_HISTORY = 9600  # Preserve weak initials up to 600 ms before confirmation.
ONSET_GAP = 6400  # A new run of near speech after 400 ms without support.


def enabled(conn):
    return (getattr(conn, 'voice_frame_ms', 60) == 20
            and getattr(conn, 'interruption_mode', None) == 'asr'
            and getattr(conn, 'client_listen_mode', None) == 'realtime'
            and getattr(conn, 'features', {}).get('audio_stop_ack') is True
            and getattr(conn, 'welcome_msg', {}).get('features', {}).get('playback_started_ack') is True)


def speech_band(pcm):
    # Anti-alias before downsampling. Removing DC and pre-emphasising gives
    # consonants weight in the comparison with the loudspeaker reference.
    samples = np.frombuffer(pcm, dtype='<i2')
    count = len(samples) // 4
    if not count:
        return np.empty(0, dtype=np.float32)
    return samples[:count * 4].reshape(-1, 4).mean(axis=1, dtype=np.float32)


def whiten(samples):
    return samples[1:] - .84 * samples[:-1]


def band_envelopes(samples):
    windows = np.lib.stride_tricks.sliding_window_view(samples, 128)[::32]
    spectrum = abs(np.fft.rfft(windows * np.hanning(128))) ** 2
    bands = ((3, 7), (7, 13), (13, 22), (22, 34), (34, 49), (49, 63))
    return np.stack([np.log1p(spectrum[:, lo:hi].mean(axis=1)) for lo, hi in bands], axis=1)


class DuplexSpeech:
    def __init__(self, sentence, epoch):
        self.sentence = sentence
        self.epoch = epoch
        self.decoder = opuslib_next.Decoder(16000, 1)
        self.render = deque(maxlen=96)
        self.render_pcm = deque(maxlen=200)
        self.render_end = None
        self.first_write = None
        self.first_send = None
        self.hold_applied_at = None
        self.probe_deadline = 0.
        self.quiet_speech = deque()
        self.mic = deque(maxlen=100)  # Two seconds at the negotiated 20 ms.
        self.near_start = self.near_end = None
        self.hold_until = self.retry_hold_after = 0.
        self.sample_count = self.next_check = 0
        self.evidence = 0
        self.votes = deque(maxlen=5)
        self.last_voice_sample = -16000
        self.neural_support = deque()
        self.noise = RMS_FLOOR / 2
        self.quiet_levels = deque(maxlen=48)
        self.echo_gain = None
        self.triggered = self.disabled = False
        self.stop_boundary = None
        self.probe_timeout_input = None
        self.device_notice = None
        self.device_notice_scope = None
        self.urgent_snapshot = None
        self.urgent_deadline = 0.
        self.voiced_after_stop = 0
        self.arm_evidence = deque(maxlen=12)
        self.arm_onset = None
        self.arm_last_support = 0
        self.arm_prompted_at = None
        self.quiet_start = None
        self.stop_basis = ''

    def sent(self, packet, now, captured_sample=None):
        try:
            pcm = self.decoder.decode(packet, 1920)
        except (ValueError, opuslib_next.OpusError):
            # A discontinuous decoder cannot provide trustworthy echo evidence.
            self.disabled = True
            return
        band = speech_band(pcm)
        if captured_sample is not None:
            self.render_pcm.append((captured_sample, pcm))
        start = now if self.render_end is None else max(now, self.render_end)
        if self.first_send is None:
            self.first_send = start
        self.render.append((start, band))
        self.render_end = start + len(band) / RATE

    def reference(self, at):
        # WebSocket send and ADC receive clocks meet on this host. The real DAC
        # delay is unknown. Search plausible delays, including initial prebuffer.
        start = at - .95
        ref = np.zeros(round(RATE * 1.07), dtype=np.float32)
        for stamp, samples in reversed(self.render):
            pos = round((stamp - start) * RATE)
            end = pos + len(samples)
            if end <= 0:
                break
            if pos < len(ref):
                low, high = max(pos, 0), min(end, len(ref))
                ref[low:high] = samples[low - pos:high - pos]
        return ref

    def microphone_since(self, start):
        parts = []
        for end, part in reversed(self.mic):
            if end <= start:
                break
            skip = max(0, start - (end - len(part) // 2))
            parts.append(part[skip * 2:])
        return b''.join(reversed(parts))

    def follows_render(self, start=None):
        # The S31 front end can change the echo waveform substantially while
        # preserving the same syllable envelopes in multiple frequency bands.
        if not self.render:
            return True
        default_window = start is None
        start = self.sample_count - 5120 if default_window else start
        near = speech_band(self.microphone_since(start))
        far = np.concatenate([part for _, part in self.render])
        if len(near) < (1280 if default_window else PROBE_VOICE // 4) or len(far) < len(near) + 32:
            return True
        mic = band_envelopes(near)
        mic -= mic.mean(axis=0)
        windows = np.lib.stride_tricks.sliding_window_view(band_envelopes(far), len(mic), axis=0)
        windows = windows - windows.mean(axis=2, keepdims=True)
        denom = np.sqrt((windows ** 2).sum(axis=2) * (mic ** 2).sum(axis=0) + 1e-9)
        similarity = (windows * mic.T).sum(axis=2) / denom
        return float(similarity.mean(axis=1).max()) >= .60

    def observe(self, pcm, at, voice, probability, received_at=None, *, arm_only=False):
        received_at = at if received_at is None else received_at
        sample_start = self.sample_count
        self.sample_count += len(pcm) // 2
        self.mic.append((self.sample_count, pcm))
        # Silero evaluates 32 ms at a time. A 20 ms Opus frame without a new
        # model window is not a measurement of silence. Keep one window's vote.
        if voice:
            self.last_voice_sample = self.sample_count
        cutoff = self.sample_count - 3840
        if probability >= .1:
            self.neural_support.append((sample_start, self.sample_count, probability))
        while self.neural_support and self.neural_support[0][1] <= cutoff:
            self.neural_support.popleft()
        if self.sample_count < self.next_check or self.sample_count < WINDOW * 4:
            return
        self.next_check = self.sample_count + HOP * 4
        recent = self.microphone_since(self.sample_count - WINDOW * 4)
        near = whiten(speech_band(recent))
        near -= near.mean()
        power = float(near @ near)
        level = (power / len(near)) ** .5
        if not voice and probability < .1:
            # A low neural score also occurs on residual Diana and unvoiced
            # syllables. Estimate the floor from quiet valleys, not their peaks.
            self.quiet_levels.append(level)
            if len(self.quiet_levels) >= 12:
                self.noise = sorted(self.quiet_levels)[len(self.quiet_levels) // 5]
        self.votes.append(None)
        self.evidence = sum(v is not None for v in self.votes)
        voice_recent = self.sample_count - self.last_voice_sample <= 512
        if level < max(RMS_FLOOR, self.noise * 1.9) or not self.render:
            return
        ref = whiten(self.reference(at))
        window = len(near)
        squares = np.r_[0., np.cumsum(ref.astype(np.float64) ** 2)]
        energy = np.maximum(squares[window:] - squares[:-window], 1.)
        dot = np.correlate(ref, near, mode='valid')
        scores = np.abs(dot) / np.sqrt(energy * max(1., power))
        scores[energy < window * 12 ** 2] = 0.
        pos = int(np.argmax(scores))
        corr = min(1., float(scores[pos]))
        far_level = float(np.sqrt(energy[pos] / window))
        if not voice_recent and corr >= .54 and far_level > 0:
            gain = level / far_level
            self.echo_gain = gain if self.echo_gain is None else .9 * self.echo_gain + .1 * gain
        residual = level * max(0., 1. - corr * corr) ** .5
        # A pure copy of Diana, including a reverberant one, must not count as
        # the user. Permit overlap with known echo only if extra speech dominates.
        independent = corr < 1 / 3 or (corr < .49 and self.echo_gain is not None
                                      and residual > 2.4 * far_level * self.echo_gain)
        if arm_only:
            if independent and residual >= max(RMS_FLOOR, 1.9 * self.noise):
                self.arm_evidence.append((self.sample_count, probability))
            return
        if independent and (voice_recent or probability >= .045):
            if self.near_end is None or self.sample_count - self.near_end > 6400:
                self.near_start = self.sample_count - WINDOW * 4
            self.near_end = self.sample_count
        if not voice_recent or not independent or residual < max(RMS_FLOOR, self.noise * 1.9):
            return
        self.votes[-1] = (self.sample_count - WINDOW * 4, received_at)
        votes = [vote for vote in self.votes if vote is not None]
        self.evidence = len(votes)
        # A separate voice and a strong neural measurement may precede a
        # confirmed interruption. Give the device time to drain a few old
        # packets. Nothing is discarded and the old sentence remains valid.
        if (received_at >= self.retry_hold_after and received_at - at <= .12
                and probability >= .4 and self.near_start is not None
                and self.sample_count - self.near_start >= 1920):
            self.retry_hold_after = received_at + .12
            if not self.follows_render():
                self.hold_until = received_at + .16
                self.retry_hold_after = received_at + 1.25
        # An isolated neural spike over a Diana consonant can coincide with
        # several echo residuals. Require 80 ms of neural support within 240 ms
        # as well as the independent render/microphone comparisons.
        # A backlog of packets delivered in one Wi-Fi burst shares the same
        # uncertain render alignment. Count it once for a live stop decision.
        if (self.evidence < 3 or received_at - votes[0][1] < .075
                or not any(votes[0][1]+.02 <= timestamp <= received_at-.02 for _, timestamp in votes[1:-1])
                or received_at - at > .12
                or not any(p >= .15 for _, _, p in self.neural_support)
                or sum(end - max(start, cutoff) for start, end, _ in self.neural_support) < 1280):
            return
        # Weak syllables can be part of the same continuous microphone event
        # long before three independent windows justify canceling the old TTS.
        # The leading consonant can have no VAD vote at all while the S31 is
        # playing. Keep one second plus one detector hop before confirmation;
        # the same ring still bounds a longer continuous onset to two seconds.
        first = min(min(votes[0][0], self.near_start) - 3200,
                    self.sample_count - 16000 - HOP * 4)
        prefix = self.microphone_since(max(0, first))
        return prefix, corr, level


def sent_audio(conn, sentence, packet):
    if not enabled(conn):
        return
    state = getattr(conn, 'duplex_speech', None)
    epoch = getattr(conn, 'audio_input_generation', 0)
    if state is None or (state.sentence, state.epoch) != (sentence, epoch):
        state = conn.duplex_speech = DuplexSpeech(sentence, epoch)
        receipt = getattr(conn, 'duplex_output_written', None)
        if receipt and receipt[0] == sentence:
            state.first_write = receipt[1]
    if not state.disabled and not state.triggered:
        microphone = getattr(conn, 'duplex_microphone', None)
        state.sent(packet, time.perf_counter(), microphone.end if microphone is not None else None)


def check_reversible_pause(state, at, received, pcm, probability, plausible):
    """Require fresh microphone speech after the sender and speaker have gone quiet."""
    if state.first_send is None or state.render_end is None or state.first_write is None:
        return False
    now = time.perf_counter()
    if state.arm_prompted_at is not None and now >= state.hold_until:
        state.arm_prompted_at = None
        state.quiet_start = None
        state.quiet_speech.clear()
    # Include measured first-write buffering and time for the last speaker
    # slice to decay. Treat it as a lower bound and still compare audio to render.
    speaker_delay = max(0., state.first_write - state.first_send)
    quiet_after = state.render_end + speaker_delay + .065
    if (plausible and state.arm_prompted_at is None and now >= state.retry_hold_after
            and quiet_after - received <= .65):
        state.arm_prompted_at = received
        state.hold_applied_at = None
        state.hold_until = max(now + .28, quiet_after + .24)
        state.probe_deadline = state.hold_until + .16
        state.retry_hold_after = state.probe_deadline + 1.
    if (state.arm_prompted_at is None or state.hold_applied_at is None
            or at - len(pcm) / 32000 < max(quiet_after, state.hold_applied_at)
            or now - at > .20):
        return False

    signal = whiten(speech_band(pcm))
    energy = np.sqrt(np.mean(signal * signal)) if len(signal) else 0.
    end = state.sample_count
    start = end - len(pcm) // 2
    if state.quiet_start is None:
        state.quiet_start = start
    if energy >= max(RMS_FLOOR, 1.9 * state.noise) and probability >= .08:
        state.quiet_speech.append((start, end, probability))
    cutoff = end - PROBE_WINDOW
    while state.quiet_speech and state.quiet_speech[0][1] <= cutoff:
        state.quiet_speech.popleft()
    supported = sum(b - max(a, cutoff) for a, b, _ in state.quiet_speech)
    peak = max((p for _, _, p in state.quiet_speech), default=0.)
    if supported >= 640 and peak >= .16 and state.hold_until - now < .08:
        state.hold_until = min(state.probe_deadline, now + .16)
    if supported < PROBE_VOICE or peak < .20 or end - state.quiet_speech[-1][1] > 640:
        return False
    # Silence on the wire is only an estimate of the DAC tail. Reject a
    # surviving Diana syllable by its envelope even inside the test window.
    return not state.follows_render(max(state.quiet_start, cutoff))


def confirmed_microphone_onset(conn, state, frame, pcm, voice, probability, at, received):
    if state.disabled or state.first_write is None or at < state.first_write:
        return
    state.observe(pcm, at, voice, probability, received, arm_only=True)
    n = state.sample_count
    recent = [(s, p) for s, p in state.arm_evidence if n - s <= 4480 and p >= .04]
    fresh = received - at <= .20 and time.perf_counter() - received <= .20
    plausible = fresh and len(recent) >= 2
    if plausible:
        support = recent[0][0]
        if state.arm_onset is None:
            state.arm_onset = max(0, support - ONSET_HISTORY)
        elif support - state.arm_last_support > ONSET_GAP:
            # The retry delay belongs to the previous acoustic event. The
            # current pause, if any, still runs to confirmation or expiry.
            state.retry_hold_after = min(state.retry_hold_after, received)
            state.arm_onset = max(0, support - ONSET_HISTORY)
        state.arm_last_support = recent[-1][0]
    if state.arm_onset is not None and check_reversible_pause(state, at, received, pcm, probability, plausible):
        state.stop_basis = 'sustained non-render speech during confirmed sender pause'
        return (frame.sample_end - min(n - state.arm_onset, 25600)) & 0xffffffff


from core.utils.playback_pause import board_probe_evidence, supported as playback_pause_supported


def live_probe_scope(conn, sentence):
    probe = getattr(conn, 'playback_probe', None)
    scope = getattr(conn, 'playback_probe_capture', None)
    if (probe and probe[0] == sentence and probe[3] == 'playback_paused'
            and getattr(conn, 'device_audio_generation', None) == probe[:2]
            and scope == (probe, capture_epoch(conn))):
        return scope


def receive_device_stop(conn, notice):
    """Validate the notice against its negotiated sentence, epoch and ADC clock."""
    state = getattr(conn, 'duplex_speech', None)
    if (state is None or state.triggered or state.device_notice is not None or not enabled(conn)
            or getattr(conn, 'welcome_msg', {}).get('features', {}).get('local_barge_in') is not True
            or notice.get('session_id') != conn.session_id or notice.get('sentence_id') != state.sentence
            or state.sentence != getattr(conn, 'sentence_id', None)
            or state.epoch != getattr(conn, 'audio_input_generation', 0)):
        return
    end = notice.get('capture_sample_end')
    onset = notice.get('speech_sample_start')
    wire = getattr(conn, 'capture_wire_position', None)
    reversible = playback_pause_supported(conn)
    scope = None
    if conn.welcome_msg['features'].get('urgent_barge_in') is True:
        scope = live_probe_scope(conn, state.sentence) if reversible else None
        if scope is None:
            return
        probe, _ = scope
        bound = getattr(conn, 'features', {}).get('probe_binding_v1') is True
        if bound or 'playback_generation' in notice or 'command_id' in notice:
            identity = (notice.get('playback_generation'), notice.get('command_id'))
            if any(type(value) is not int for value in identity) or identity != probe[1:3]:
                return
        if bound:
            evidence = board_probe_evidence(notice)
            voice = evidence.get('nearWindows', 0)
            if (not evidence.get('pairedReferenceValid') or not evidence.get('freshAfterDma')
                    or not evidence.get('boardReferenceQuiet') or voice.bit_count() < 3
                    or not voice & evidence.get('vadWindows', 0)):
                return
    if (type(end) is not int or not 0 <= end <= 0xffffffff
            or type(onset) is not int or not 0 <= onset <= 0xffffffff or not wire):
        return
    since_onset = (end - onset) & 0xffffffff
    ahead = ((end - wire[1] + 0x80000000) & 0xffffffff) - 0x80000000
    ahead_limit = 4 * 16000 if reversible else 320
    if (not 0 < since_onset <= 30 * 16000 or since_onset % 320
            or not 320 - 16000 <= ahead <= ahead_limit or ahead % 320):
        return
    state.device_notice = (onset, end)
    state.device_notice_scope = scope
    return state


async def stop_from_board(conn, notice):
    state = receive_device_stop(conn, notice)
    if state is not None:
        probe = getattr(conn, 'playback_probe', None)
        conn.logger.bind(tag=__name__).info(
            'board_near_speech sessionId={} sentenceId={} probeCommand={} inputEpoch={} onset={} sampleEnd={}',
            conn.session_id, state.sentence, probe[2] if probe else None,
            capture_epoch(conn), *state.device_notice)
        evidence = board_probe_evidence(notice)
        if evidence['boardEvidence'] is not None:
            conn.logger.bind(tag=__name__).info(
                'board_near_decision {}', dict(evidence, session=conn.session_id, sentence=state.sentence,
                    generation=notice.get('playback_generation'), command=notice.get('command_id'),
                    onset=state.device_notice[0], end=state.device_notice[1],
                    inputEpoch=capture_epoch(conn), result='CONFIRMED_PENDING_PCM'))


async def stop_after_probe_timeout(conn, notice):
    from core.handle.abortHandle import handleAbortMessage

    expected = (notice['sentence_id'], notice['playback_generation'], notice['command_id'],
                'playback_pause_cancel')
    if (getattr(conn, 'playback_probe', None) != expected or conn.sentence_id != expected[0]
            or conn.session_id != notice['session_id'] or getattr(conn, 'client_abort', False)):
        return
    state = getattr(conn, 'duplex_speech', None)
    epoch = capture_epoch(conn)
    if (state is not None and state.sentence == notice['sentence_id']
            and state.epoch == epoch[0] and not state.triggered):
        # The board abandoned the output probe. The microphone and any final
        # recognition/route already in flight still belong to the input.
        state.triggered = True
        state.probe_timeout_input = epoch
        state.voiced_after_stop = 0
        from core.utils.incremental_asr import invalidate_preparation
        reason = notice.get('reason', 'PROBE_TIMEOUT')
        invalidate_preparation(conn, epoch, 'PLAYBACK_' + reason)
        conn.logger.bind(tag=__name__).info(
            'barge_input sessionId={} oldSentence={} captureEpoch={} probeCommand={} state=OUTPUT_CANCEL reason={}',
            conn.session_id, state.sentence, epoch, notice['command_id'], reason)
    await handleAbortMessage(conn, preserve_input=True, probe_fault=notice['reason'])


def preserving_probe_input(conn):
    state = getattr(conn, 'duplex_speech', None)
    return state is not None and state.probe_timeout_input == capture_epoch(conn)


def _count_post_stop_voice(conn, state, frame, pcm, voice, probability, at):
    stop = getattr(conn, 'playback_stop_pending', None)
    if not (stop and stop.get('state') == 'listening_restored'
            and stop.get('sentence_id') == state.sentence):
        return
    if state.probe_timeout_input is not None:
        restored = stop.get('restored_sample_end')
        if (state.probe_timeout_input != capture_epoch(conn)
                or type(restored) is not int or type(frame.sample_end) is not int):
            return
        # A queued microphone frame can be processed after the receipt without
        # having been recorded after it. Use the same ADC counter for both.
        samples_past_receipt = (frame.sample_end - restored) & 0xffffffff
        if len(pcm) // 2 <= samples_past_receipt <= 30 * 16000 and probability >= .55:
            state.voiced_after_stop += len(pcm) // 2
    elif at >= stop.get('restored_at', float('inf')) and (voice or probability >= .55):
        state.voiced_after_stop += len(pcm) // 2


async def consider_interruption(conn, frame, pcm, voice):
    state = getattr(conn, 'duplex_speech', None)
    if state is None or frame is None or state.epoch != frame.generation:
        return False
    snapshot = frame.playback
    received = getattr(frame, 'received_at', None)
    if received is None or snapshot is None:
        return False
    acquired = getattr(frame, 'acquired_at', None)
    at = received if acquired is None else acquired
    prob = getattr(conn, '_vad_last_probability', 0.)
    if state.triggered:
        _count_post_stop_voice(conn, state, frame, pcm, voice, prob, at)
        return False
    board = getattr(conn, 'welcome_msg', {}).get('features', {}).get('local_barge_in') is True
    if ((not board and (state.disabled or state.first_write is None or at < state.first_write)) or not enabled(conn)
            or not getattr(snapshot, 'client_is_speaking', False)
            or snapshot.sentence_id != state.sentence):
        return False
    if not getattr(conn, 'client_is_speaking', False) or conn.sentence_id != state.sentence:
        return False
    microphone = getattr(conn, 'duplex_microphone', None)
    if board:
        if microphone is None or type(frame.sample_end) is not int:
            return False
        confirmed_by_server = (conn.welcome_msg['features'].get('urgent_barge_in') is True
                               and not playback_pause_supported(conn))
        if confirmed_by_server:
            onset = confirmed_microphone_onset(conn, state, frame, pcm, voice, prob, at, received)
            if onset is None:
                return False
            end = frame.sample_end
        elif state.device_notice is not None:
            if (state.device_notice_scope is not None
                    and state.device_notice_scope != live_probe_scope(conn, state.sentence)):
                state.device_notice = state.device_notice_scope = None
                return False
            onset, end = state.device_notice
        else:
            return False
        distance = (frame.sample_end - end) & 0xffffffff
        if distance >= 0x80000000:
            return False
        state.device_notice = state.device_notice_scope = None
        if distance > 16000:
            return False
        # A host-side onset is an estimate. Use it for the live pre-roll
        # while letting final ASR align and remove the recorded render. Only
        # a paired board notice selects the direct ADC-onset recognition path.
        device_onset = None if confirmed_by_server else onset
        if not microphone.mark_stop(end, state.render_pcm, device_onset=device_onset):
            # The active device has already silenced this exact sentence. If
            # microphone continuity was lost, still cancel the old producer.
            # Discard the incomplete command using the normal gap recovery.
            from core.handle.abortHandle import handleAbortMessage
            from core.utils.audio_input import resync_capture
            state.triggered = True
            if not confirmed_by_server:
                await handleAbortMessage(conn)
            if state.epoch == getattr(conn, 'audio_input_generation', 0):
                resync_capture(conn)
            return False
        # Keep the ordinary ASR entry and its endpoint tracker loaded with
        # real pre-stop audio, including the current frame exactly once.
        prefix_start = microphone.stop - ((end - onset) & 0xffffffff) - 16000 // 3
        captured = b''.join(part for frame_end, part in microphone.frames if frame_end > prefix_start)
        reason = ('corroborated indexed microphone; ' + state.stop_basis
                  if confirmed_by_server else 'paired device microphone')
    else:
        detected = state.observe(pcm, at, voice or prob >= .55, prob, received)
        if detected is None:
            return False
        captured, corr, level = detected
        if microphone is not None and not microphone.mark_stop(frame.sample_end, state.render_pcm):
            state.disabled = True
            return False
        reason = f'correlation={corr:.2f} micRms={level:.0f}'
    state.triggered = True
    if board:
        # A decode submitted before this sample boundary can finish during
        # STOP and take the new turn. Cancel old recognition without resetting
        # the capture generation or dropping any of the indexed microphone PCM.
        dispatcher = getattr(conn, 'recognition_dispatcher', None)
        if dispatcher is not None:
            dispatcher.discard()
    state.mic.clear()
    state.render.clear()
    state.render_pcm.clear()
    from core.handle.abortHandle import handleAbortMessage
    await handleAbortMessage(conn)
    new = conn.sentence_id
    boundary = (state.sentence, new)
    if (state.epoch != getattr(conn, 'audio_input_generation', 0)
            or getattr(conn, 'playback_abort_boundary', None) != boundary):
        if getattr(conn, 'duplex_microphone', None) is microphone:
            conn.duplex_microphone = None
        return False
    state.stop_boundary = boundary
    # Only the playback has changed. Invalidate previews from the old input
    # buffer while keeping the Silero context, partial 32 ms window and the
    # current microphone stream intact across the speaker STOP.
    generation = getattr(conn, 'asr_utterance_generation', 0) + 1
    conn.asr_utterance_generation = generation
    if getattr(conn, '_vad_capture_generation', None) == frame.generation:
        conn._vad_utterance_generation = generation
    conn.asr_endpoint_preroll = b''
    conn.client_voice_stop = False
    conn.vad_silence_samples = 0
    # The caller appends this packet exactly once, through the normal ASR entry.
    conn.asr_audio = [captured[:-len(pcm)]] if len(captured) > len(pcm) else []
    conn.asr_playback_snapshot = snapshot
    conn.client_have_voice = True
    conn.logger.bind(tag=__name__).info(
        'Direct speech stopped sentence={} prefixMs={} evidence={}',
        state.sentence, len(captured) // 32, reason)
    return True


def finish_capture(conn, utterance):
    state = getattr(conn, 'duplex_speech', None)
    captured = utterance.playback
    if not (state and captured and state.epoch == utterance.generation):
        return
    if state.probe_timeout_input == capture_epoch(conn):
        state.probe_timeout_input = None
        boundary = (state.sentence, conn.sentence_id)
        if (not captured.client_is_speaking or captured.sentence_id != state.sentence
                or boundary != getattr(conn, 'playback_abort_boundary', None)):
            return
        # Keep the complete ordinary PCM and its original echo reference.
        # A pre-stop prepared result must not stand in for this final capture.
        utterance.interrupt_boundary = boundary
        utterance.barge_probe_timeout = True
        utterance.preview = None
        utterance.preview_bytes = 0
        if state.voiced_after_stop >= PROBE_VOICE:
            utterance.playback = _after_hardware_stop(captured)
        return
    if not state.stop_boundary or captured.sentence_id != state.sentence:
        return
    boundary, state.stop_boundary = state.stop_boundary, None
    utterance.interrupt_boundary = boundary
    microphone = getattr(conn, 'duplex_microphone', None)
    if microphone is not None and microphone.stop is not None:
        receipt = getattr(conn, 'playback_stop_pending', None)
        if receipt and receipt.get('sentence_id') == state.sentence:
            restored = receipt.get('restored_sample_end')
            if type(restored) is int:
                delta = (restored - microphone.stop) & 0xffffffff
                if delta <= microphone.end - microphone.stop:
                    microphone.restored = microphone.stop + delta
        span = microphone.finish(getattr(conn, 'processed_capture_sample_end', None))
        conn.duplex_microphone = None
        if span is not None:
            utterance[:] = [span.pcm]
            utterance.duplex_capture = span
            utterance.prepared_audio = utterance.preview = None
            utterance.preview_bytes = 0
        else:
            # A discontinuity invalidates this turn, including any preview.
            utterance.clear()
            utterance.invalid_duplex_capture = True
    if state.voiced_after_stop < 1920:
        return
    # The old output is physically idle per the board, and we captured at least
    # 120 ms of further near-end speech. Use the normal full-utterance recognizer.
    # Retain the original text/time reference so its own spoken words still
    # undergo echo filtering. Unconfirmed or wholly overlapping turns retain
    # the stricter existing independent acoustic review.
    utterance.playback = _after_hardware_stop(captured)
    utterance.prepared_audio = None
    utterance.preview = None


def _after_hardware_stop(captured):
    return replace(captured, client_is_speaking=False,
                   playback_stopped_at=captured.captured_at,
                   preroll_playback_reference=captured)
