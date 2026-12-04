"""Bounded acoustic agreement for speech missed by a noise-adapted neural VAD."""
from collections import deque


class SpeechAssist:
    def __init__(self, detector, minimum_ms=120, minimum_probability=.15):
        self.detector = detector
        self.minimum_ms = minimum_ms
        self.minimum_probability = minimum_probability
        self.pending = bytearray()
        self.probabilities = deque(maxlen=10)  # 320 ms of Silero evidence
        self.speech_ms = 0
        self.trusted = False
        self.quiet_ms = 0
        self.evidence_age_ms = 0

    def observe(self, pcm, probability):
        self.probabilities.append(float(probability))
        self.pending.extend(pcm)
        # WebRTC strict mode uses 20 ms PCM16/16 kHz frames. Its startup
        # transient alone is shorter than the sustained agreement requirement.
        while len(self.pending) >= 640:
            frame = bytes(self.pending[:640])
            del self.pending[:640]
            self.evidence_age_ms = min(1000, self.evidence_age_ms + 20)
            if self.detector.is_speech(frame, 16000):
                self.speech_ms = min(1000, self.speech_ms + 20)
                self.quiet_ms = 0
            else:
                self.speech_ms = 0
                self.quiet_ms = min(1000, self.quiet_ms + 20)
                if self.quiet_ms >= 1000:
                    self.trusted = False
            if self.speech_ms >= self.minimum_ms and max(self.probabilities) >= self.minimum_probability:
                self.trusted = True
                self.evidence_age_ms = 0
            elif self.evidence_age_ms >= 800:
                # WebRTC can classify steady equipment noise as continuous
                # voice after speech. It may bridge weak words, but cannot
                # hold the endpoint open indefinitely without neural evidence.
                self.trusted = False
        # Once both detectors establish speech, strict acoustic evidence can
        # continue the same utterance when the neural score drops on weak words.
        # This does not manufacture voice during pauses or alter endpoint time.
        return self.trusted and self.speech_ms > 0
