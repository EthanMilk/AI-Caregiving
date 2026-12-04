"""Opt-in, authenticated S31 replay evidence. It never drives playback."""
from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
import json
import os
from pathlib import Path
import re
import time

from core.utils.playback_pause import supported

TICKET_ENV = "XIAOZHI_S31_ORDINARY_PROOF_TICKET"
S31 = S31_DEVICE_MAC
_OUTPUT_SAMPLES_PER_MS = 16
_DMA_FENCE = 7
_QUESTION = re.compile(r"一年有[几幾][个個]月")
_ANSWER = re.compile(r"(?:十二|12)[个個]?月")


def _plain(text):
    return re.sub(r"[^0-9\u3400-\u9fff]", "", str(text))


def begin(conn, features):
    if (not supported(conn) or str(conn.device_id).lower() != S31
            or getattr(conn, "conn_from_mqtt_gateway", False)
            or features.get("playback_control_v1") is not True):
        return False
    ticket = os.environ.get(TICKET_ENV)
    if not ticket:
        return False
    path = Path(ticket)
    try:
        authorization = json.loads(path.read_text(encoding="utf8"))
        deadline = authorization["deadline"]
        if (authorization["device"] != S31 or authorization["ip"] != conn.client_ip
                or authorization["voicePid"] != os.getpid() or not 0 < deadline - time.time() <= 480):
            return False
        with path.with_suffix(".claimed").open("x", encoding="utf8") as claim:
            json.dump({"pid": os.getpid(), "session": conn.session_id}, claim)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    conn.s31_playback_proof = PlaybackProof(conn, deadline, path)
    conn.s31_playback_proof.log("NEGOTIATED")
    return True


class PlaybackProof:
    def __init__(self, conn, deadline, ticket=None):
        self.conn = conn
        self.session = conn.session_id
        self.deadline = deadline
        self.ticket = ticket
        self.command = 0
        self.pending = None
        self.verified_input = {}
        self.answer = {}
        self.jobs = set()

    def active(self):
        return (self.conn.session_id == self.session and time.time() < self.deadline
                and not self.conn.stop_event.is_set()
                and (self.ticket is None or self.ticket.is_file()))

    def log(self, event, **fields):
        data = {"session": self.session, "event": event, **fields}
        self.conn.logger.bind(tag=__name__).info("full_playback_proof {}", json.dumps(data))

    def transcript(self, text, timing, capture):
        if not self.active() or not isinstance(timing, dict):
            return
        segment = timing.get("asr_segment")
        correct = bool(_QUESTION.fullmatch(_plain(text)))
        prior = capture.sentence_id if getattr(capture, "client_is_speaking", False) else None
        if segment:
            if len(self.verified_input) >= 4:
                self.verified_input.pop(next(iter(self.verified_input)))
            self.verified_input[segment] = correct
        self.log("FINAL_ROUTED", segment=segment, monthsQuestion=correct, capturedDuring=prior)

    def sentence_text(self, sentence, text):
        if not self.active():
            return
        diagnostics = getattr(self.conn, "diagnostics", None)
        turn = getattr(diagnostics, "turn", None)
        if not turn or turn.get("sentence") != sentence or turn.get("replyKind") != "MODEL":
            return
        marks = turn.get("marks", {})
        segment = marks.get("asr_segment")
        if self.verified_input.get(segment) is not True:
            return
        if sentence not in self.answer:
            self.answer.clear()
            self.answer[sentence] = (segment, False, "")
        _, correct, suffix = self.answer[sentence]
        # Keep only the characters needed to match across adjacent TTS units.
        candidate = suffix + _plain(text)
        correct = correct or any(not candidate[max(0, match.start()-2):match.start()].endswith(("不是", "没有"))
                                 for match in _ANSWER.finditer(candidate))
        self.answer[sentence] = (segment, correct, candidate[-7:])

    def written(self, sentence, generation, speech_end_to_write_ms):
        if self.active():
            turn = getattr(getattr(self.conn, "diagnostics", None), "turn", None)
            kind = turn.get("replyKind") if turn and turn.get("sentence") == sentence else None
            segment = turn.get("marks", {}).get("asr_segment") if kind else None
            self.log("FIRST_WRITE", sentence=sentence, generation=generation, replyKind=kind,
                     segment=segment, boardVadToWriteMs=speech_end_to_write_ms)

    def observe_status(self, message):
        pending = self.pending
        if not self.active() or pending is None:
            return
        sentence, generation, command, future = pending
        if (message.get("session_id") != self.session or message.get("sentence_id") != sentence
                or message.get("playback_generation") != generation or message.get("command_id") != command
                or message.get("reason") != "CONTROL_SNAPSHOT" or future.done()):
            return
        names = ("pcm_cursor", "dma_done", "stale_packets", "board_monotonic_ms")
        if all(type(message.get(key)) is int and 0 <= message[key] <= 0xffffffff for key in names):
            future.set_result({key: message[key] for key in names})

    async def snapshot(self, sentence, generation):
        if (not self.active() or self.conn.sentence_id != sentence
                or self.conn.client_abort or self.conn.device_audio_generation != (sentence, generation)):
            return None
        self.command += 1
        future = asyncio.get_running_loop().create_future()
        self.pending = (sentence, generation, self.command, future)
        try:
            message = {"type": "tts", "state": "status", "session_id": self.session,
                       "sentence_id": sentence, "playback_generation": generation, "command_id": self.command}
            await asyncio.wait_for(self.conn.websocket.send(json.dumps(message)), .4)
            return await asyncio.wait_for(future, .45)
        except (asyncio.TimeoutError, OSError):
            return None
        finally:
            if self.pending and self.pending[3] is future:
                self.pending = None

    def finished_sending(self, sentence, duration_ms, packets):
        evidence = self.answer.pop(sentence, None)
        if not self.active() or evidence is None or duration_ms <= 0:
            return
        segment, correct, _ = evidence
        self.log("FORMAL_SENT", sentence=sentence, segment=segment, correctMonthsAnswer=correct,
                 audioMs=duration_ms, sentPackets=packets)
        # Receive processing must be free to read these same-session replies.
        if self.jobs:
            return
        generation = getattr(self.conn, "device_audio_generation", (None, None))
        if generation[0] != sentence:
            self.log("NATURAL_END", sentence=sentence, segment=segment, complete=False,
                     reason="MISSING_FIRST_WRITE")
            return
        job = asyncio.create_task(self.observe_completion(sentence, generation[1], segment, duration_ms))
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)

    async def observe_completion(self, sentence, generation, segment, duration_ms):
        expected = duration_ms * _OUTPUT_SAMPLES_PER_MS
        boundary = None
        last = None
        completed = False
        try:
            for _ in range(6):
                last = await self.snapshot(sentence, generation)
                if last is None or last["pcm_cursor"] > expected:
                    break
                if last["pcm_cursor"] == expected:
                    if boundary is None:
                        boundary = last
                    elif (last["dma_done"] - boundary["dma_done"]) & 0xffffffff >= _DMA_FENCE:
                        completed = True
                        break
                await asyncio.sleep(.12)
        except Exception as error:
            self.log("STATUS_ERROR", sentence=sentence, error=type(error).__name__)
        finally:
            self.log("NATURAL_END", sentence=sentence, generation=generation, segment=segment,
                     complete=completed, expectedPcmSamples=expected, finalSnapshot=last,
                     dmaBoundary=boundary)
