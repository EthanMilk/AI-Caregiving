"""Assemble one interruption from the S31's 16 kHz microphone sample counter."""
from collections import deque
from dataclasses import dataclass

import numpy as np
from loguru import logger
from scipy import linalg, ndimage, signal


RATE = 16000
MASK = 0xffffffff
HISTORY = 4 * RATE
MAX_TURN = HISTORY + 30 * RATE
# Silero can report a quiet endpoint while the S31's echo canceller is
# recovering from STOP. Observe 16 more 32 ms windows on the same ADC clock.
ENDPOINT_LOOKAHEAD = 16 * 512
WEAK_VOICE_TAIL = 12 * 512


@dataclass(frozen=True)
class RecordedInterruption:
    pcm: bytes
    first: int
    stop: int
    end: int
    restored: int | None
    render: tuple
    device_onset: int | None = None


class IndexedMicrophone:
    def __init__(self, generation):
        self.generation = generation
        self.frames = deque()
        self.end = None
        self.first = self.stop = self.restored = self.device_onset = None
        self.render = ()
        self.contiguous = True
        self.pending_endpoint = None
        self.last_weak_voice = None

    def add(self, counter, pcm, *, private=False):
        # A private frame advances the ADC clock without retaining its audio in the dialogue ring.
        if private and self.first is not None:
            self.contiguous = False
            return False
        if type(counter) is not int or not 0 <= counter <= MASK or not pcm or len(pcm) % 2:
            self.contiguous = False
            return False
        n = len(pcm) // 2
        if self.end is None:
            self.end = counter if counter >= n else counter + MASK + 1
        else:
            step = (counter - self.end) & MASK
            if not private and step == 0 and self.frames and self.frames[-1][1] == pcm:
                return True
            if step != n:
                self.contiguous = False
                return False
            self.end += n
        if private:
            self.frames.clear()
            self.pending_endpoint = self.last_weak_voice = None
            return self.contiguous
        self.frames.append((self.end, pcm))
        keep_from = self.end - HISTORY if self.first is None else self.first
        if self.first is not None and self.end - self.first > MAX_TURN:
            self.contiguous = False
            return False
        while self.frames and self.frames[0][0] <= keep_from:
            self.frames.popleft()
        return self.contiguous

    def mark_stop(self, counter, render, *, device_onset=None):
        if self.stop is not None or not self.contiguous or self.end is None or not self.frames:
            return False
        first_end, frame = self.frames[0]
        first = first_end - len(frame) // 2
        if device_onset is None:
            if counter != (self.end & MASK):
                return False
            stop = self.end
        else:
            # Convert the two board counters into the ring's unwrapped sample
            # time, including a notice consumed shortly after its binary frame.
            stop = self.end - ((self.end - counter) & MASK)
            onset = stop - ((counter - device_onset) & MASK)
            if not first <= onset < stop or not any(end == stop for end, _ in self.frames):
                return False
            self.device_onset = onset
        self.first, self.stop = first, stop
        self.render = tuple(render)
        return True

    def defer_endpoint(self, endpoint, voiced, probability, low_threshold):
        """Keep one device-confirmed interruption open across a provisional end."""
        if voiced:
            self.pending_endpoint = self.last_weak_voice = None
            return False
        if not endpoint:
            return False
        if self.pending_endpoint is None:
            self.pending_endpoint = self.end
        if probability >= low_threshold:
            self.last_weak_voice = self.end
        waited = self.end - self.pending_endpoint
        # Weak speech can extend a provisional end, but stationary noise
        # cannot extend it indefinitely. Confirmed speech resets it above.
        return (waited < ENDPOINT_LOOKAHEAD or
                (waited < RATE and self.last_weak_voice is not None
                 and self.end - self.last_weak_voice < WEAK_VOICE_TAIL))

    def finish(self, counter):
        if not self.contiguous or self.stop is None or counter != (self.end & MASK):
            return None
        pcm = b''.join(frame for _, frame in self.frames)
        if len(pcm) != 2 * (self.end - self.first):
            return None
        return RecordedInterruption(pcm, self.first, self.stop, self.end, self.restored,
                                    self.render, self.device_onset)


def render_track(packets, first, end):
    """Map sent packets into ADC coordinates, retaining silent gaps and queued output."""
    far = np.zeros(end-first, dtype=np.float64)
    queued_until = first - 2*RATE
    for anchor, pcm in packets:
        start = max(anchor, queued_until)
        audio = np.frombuffer(pcm, dtype='<i2')
        queued_until = start + len(audio)
        lo, hi = max(first, start), min(end, queued_until)
        if lo < hi:
            far[lo-first:hi-first] = audio[lo-start:hi-start] / 32768.
    return far


def suppress_render(near, far):
    """Estimate the coherent component of the mic signal from the sent Opus PCM."""
    def band(samples):
        return signal.lfilter([1., -.8], [1.], signal.resample_poly(samples, 1, 4))

    y, x = band(near), band(far)
    width, hop = 640, 160  # 160 ms frames at 4 kHz
    lags = np.arange(-800, 3401)
    pad = 4800
    x = np.pad(x, pad)
    centers, correlations = [], []
    for first in range(0, len(y)-width+1, hop):
        reference = x[pad+first-lags[-1]:pad+first-lags[0]+width]
        power = np.r_[0., np.cumsum(reference**2)]
        energy = np.maximum(1e-12, power[width:]-power[:-width])
        mic = y[first:first+width]
        cross = signal.correlate(reference, mic, mode='valid', method='fft')
        correlations.append((abs(cross)/np.sqrt(energy*max(1e-12, mic@mic)))[::-1])
        centers.append(4*(first + width//2))
    if not centers:
        return near.copy()
    correlations = np.array(correlations)
    support = ndimage.uniform_filter1d(ndimage.maximum_filter1d(correlations, 29, axis=1),
                                       9, axis=0, mode='nearest')
    peaks = support.argmax(axis=1)
    delay = []
    for row, peak in zip(correlations, peaks):
        lo, hi = max(0, peak-22), min(len(lags), peak+23)
        delay.append(4*lags[lo + row[lo:hi].argmax()])
    centers = np.array(centers)
    confidence = support[np.arange(len(centers)), peaks]
    width, hop, taps = 1280, 320, 65
    window = np.hanning(width)
    weight = np.zeros_like(near)
    residual, echo = np.zeros_like(near), np.zeros_like(near)
    for first in range(0, len(near)-width+1, hop):
        part = slice(first, first+width)
        weight[part] += window
        mic = near[part]
        i = abs(centers-first-width//2).argmin()
        pos = first-delay[i]
        if confidence[i] >= .17 and pos >= 96 and pos+width+96 < len(far):
            local = signal.correlate(far[pos-56:pos+width+56], mic, mode='valid')
            pos += abs(local).argmax()-56
            design = np.lib.stride_tricks.sliding_window_view(far[pos-32:pos+width+32], taps)
            a = design[::2]
            cov = a.T @ a
            cov.flat[::taps+1] += max(1e-10, cov.trace()/taps*.04)
            coeff = linalg.solve(cov, a.T @ mic[::2], assume_a='pos')
            mic = mic-design@coeff
            echo[part] += window*far[pos:pos+width]
        residual[part] += window*mic
    covered = weight > 1e-6
    residual[covered] /= weight[covered]
    residual[~covered] = near[~covered]
    echo[covered] /= weight[covered]
    args = dict(fs=RATE, nperseg=400, noverlap=240, nfft=512)
    yspec, espec = (signal.stft(s, **args)[2] for s in (residual, echo))
    yp, ep = abs(yspec)**2, abs(espec)**2
    gains = np.zeros((len(yp), 1))
    for k, power in enumerate(ep):
        use = power > max(1e-12, power.max()*.06)
        if use.sum() > 3:
            gains[k, 0] = np.quantile(yp[k,use]/power[use], .35)
    gains = ndimage.median_filter(gains, size=(5, 1))
    mask = np.sqrt(np.maximum(.035, 1-2.5*gains*ep/np.maximum(yp, 1e-12)))
    return signal.istft(yspec*mask, **args)[1][:len(near)]


def speech_bounds(audio, first, stop, vad, *, previous_voice_gap=RATE):
    """Run the existing Silero session on an absolute 32 ms grid with private state."""
    block = 512
    offset = (-first) % block
    state = np.zeros((2, 1, 128), np.float32)
    context = np.zeros(64, np.float32)
    sr = np.array(RATE, dtype='int64')
    active = []
    for pos in range(offset, len(audio), block):
        samples = np.zeros(block, np.float32)
        part = audio[pos:pos+block]
        samples[:len(part)] = np.clip(4*part, -1, 1)
        batch = np.concatenate((context, samples))[None,:]
        prob, state = vad.run(None, dict(input=batch, state=state, sr=sr))
        context = samples[-64:]
        if prob.item() >= .25:
            active.append(pos)
    if not active:
        return 0, len(audio), ()
    groups = np.split(active, np.flatnonzero(np.diff(active) > 12*block)+1)
    groups = [g for g in groups if len(g) >= 3]
    near_stop = [g for g in groups if g[0] <= stop+RATE//2 and g[-1]+block >= stop-RATE//2]
    if not near_stop:
        return 0, len(audio), ()
    # Keep weak consonants before neural confirmation, and every subsequent
    # segment including a quiet correction. Only trim a verified quiet tail.
    first_voice = near_stop[0][0]
    for group in reversed(groups):
        if group[-1] >= first_voice:
            continue
        if first_voice-group[-1]-block > previous_voice_gap:
            break
        first_voice = group[0]
    return max(0, int(first_voice)-RATE//4), min(len(audio), int(active[-1])+block+RATE//4), active


def restore_weak_onset(audio, stop, start, active):
    """Protect a late-confirmed onset with weak consonant-band energy during double talk."""
    local = [pos for pos in active if stop-RATE//2 <= pos <= stop+1280 and pos+512 <= len(audio)]
    if not local or local[0] < stop-4800:
        return audio, start
    def band(lo, hi):
        return signal.sosfilt(signal.butter(3, [lo, hi], fs=RATE, btype='bandpass', output='sos'), audio)
    formant, consonant = band(200, 1200), band(1300, 5700)
    ratios = [np.mean(consonant[p:p+512]**2) / max(1e-10, np.mean(formant[p:p+512]**2)) for p in local]
    if np.median(ratios) >= 1:
        return audio, start
    return audio+2*consonant, max(0, start-RATE//4)


def _device_leading_pcm(span, vad, previous_first):
    """Find earlier speech in a bounded, render-checked part of the ADC stream."""
    if not span.render or vad is None:
        return None
    # The board marker starts at the first paired hint *of this probe*. A
    # prior probe, its cooldown, or a weak initial syllable may precede it.
    earliest = max(span.first, span.render[0][0], span.device_onset - 6 * RATE // 5)
    if previous_first - earliest < 3 * 512:
        return None
    analysis_start = max(span.first, earliest - RATE)
    cleaned_end = min(span.stop, span.device_onset + 3 * RATE // 4)
    analysis_end = min(span.end, max(span.device_onset + RATE // 3, cleaned_end + 1280))
    samples = np.frombuffer(span.pcm, dtype='<i2')
    near = samples[analysis_start - span.first:analysis_end - span.first] / 32768.
    far = render_track(span.render, analysis_start, analysis_end)
    if not np.any(far):
        return None
    residual = suppress_render(near, far)
    start, _, active = speech_bounds(
        residual, analysis_start, span.device_onset - analysis_start, vad,
        previous_voice_gap=RATE // 3)
    first = max(earliest, analysis_start + start)
    if sum(first <= analysis_start + vote < previous_first for vote in active) < 3:
        return None

    # A recovered onset can still overlap Diana until the confirmed stop.
    # Use the filtered audio only before that boundary; retain every raw
    # sample afterward, including weak final syllables and corrections.
    prefix = residual[first - analysis_start:cleaned_end - analysis_start].copy() * 32768.
    fade = min(320, len(prefix) // 2)
    ramp = np.linspace(0., 1., fade, endpoint=False)
    prefix[:fade] *= ramp
    original = samples[cleaned_end - span.first - fade:cleaned_end - span.first]
    prefix[-fade:] = prefix[-fade:] * (1 - ramp) + original * ramp
    result = np.rint(np.clip(prefix, -32768, 32767)).astype('<i2').tobytes()
    return result + span.pcm[2 * (cleaned_end - span.first):], first


def recognition_pcm(span, vad):
    """Prepare one continuous microphone recording for ordinary, unprompted ASR."""
    if span.device_onset is not None:
        # This is the board's echo-cancelled ADC stream. The physical near-
        # speaker marker localizes the turn even when Diana triggered the
        # server VAD seconds earlier. Preserve the consonants and the complete
        # original tail. A second, network-timed canceller can erase syllables.
        first = max(span.first, span.device_onset - RATE // 4)
        recovered = _device_leading_pcm(span, vad, first)
        actual_first = recovered[1] if recovered is not None else first
        logger.bind(tag=__name__).info(
            'barge_asr_range capturedFirst={} deviceOnset={} stop={} finalEnd={} modelFirst={} '
            'previousFirst={} recoveredSamples={}',
            span.first, span.device_onset, span.stop, span.end, actual_first, first, first - actual_first)
        if recovered is not None:
            return recovered[0], actual_first, span.end
        source = np.frombuffer(span.pcm, dtype='<i2')[first - span.first:].copy()
        # Fade up only the uncertain lead-in. At least the last 60 ms before
        # the board's first evidence and every subsequent sample retain full
        # gain. A sharp cut through an earlier Diana syllable biases FunASR.
        fade = max(0, span.device_onset - first - 960)
        if fade:
            gain = np.linspace(.05, 1., fade) ** 2
            source[:fade] = np.rint(source[:fade] * gain).astype('<i2')
        return source.tobytes(), first, span.end
    if not span.render or vad is None:
        return span.pcm, span.first, span.end
    first = max(span.first, span.render[0][0]-2400)
    first = min(span.stop, first + (-first) % 160)
    raw = np.frombuffer(span.pcm, dtype='<i2')[(first-span.first):]
    full = raw.astype(np.float64)/32768.
    # Late listening speech is already isolated. Bound echo analysis to the
    # last possible playback residue; keep the remainder of a long turn intact.
    boundary = span.restored if span.restored is not None else span.stop
    limit = min(len(full), max(0, boundary-first) + RATE)
    limit = min(len(full), limit + (-(first+limit)) % 160)
    if limit < 1280:
        return span.pcm, span.first, span.end
    render = render_track(span.render, first, first+limit)
    full[:limit] = suppress_render(full[:limit], render)
    if span.restored is not None:
        # The S31 restores its capture gain after DAC drain. Smooth its 6 dB
        # transition in the recognition copy; the raw ADC recording stays exact.
        switch = span.restored-first + RATE//5
        full[:limit] *= 1+(10**(6/20)-1)*np.clip((switch+240-np.arange(limit))/480,0,1)
    start, end, active = speech_bounds(full, first, span.stop-first, vad)
    full, start = restore_weak_onset(full, span.stop-first, start, active)
    # A STOP close to the speech endpoint can leave just the last syllables
    # above Silero's threshold. Keep 20 additional 32 ms windows of the
    # continuous, echo-suppressed ADC recording ahead of that boundary.
    if len(active) and active[-1] + 512 <= span.stop - first + 5120:
        start = max(0, start - 20 * 512)
    speech = full[start:end]
    count = len(speech)//320*320
    if count:
        rms = np.sqrt(np.mean(speech[:count].reshape(-1,320)**2, axis=1))
        # Restore ordinary speech level on a quiet board microphone without
        # amplifying individual syllables or changing their relative timing.
        gain = np.clip(.08/max(1e-4,np.quantile(rms,.85)), 1.,16.)
        speech = speech*gain
    pcm = np.rint(np.clip(speech, -1, 32767/32768)*32768).astype('<i2').tobytes()
    return pcm, first+start, first+end


def device_model_pcm(pcm):
    # Silence supplies feature-extractor context. It is never added to the
    # ADC recording or its counters, and never goes to the loudspeaker.
    padding = bytes(1600 * 2)
    return padding + pcm + padding
