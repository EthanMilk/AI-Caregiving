"""Bounded, content-free voice diagnostics. Reporting never blocks a voice turn."""
from core.utils.s31_device_scope import S31_DEVICE_MAC
import asyncio
import copy
import re
import threading
import time
import uuid
import math
from collections import OrderedDict, deque

import httpx


PUBLIC_TTS_VOICES = frozenset({
    'alex', 'anna', 'bella', 'benjamin', 'charles', 'claire', 'david', 'diana',
    'zh_female_vv_uranus_bigtts',
})
EDGE_TTS_VOICE = re.compile(r'[a-z]{2,3}(?:-[A-Za-z]{2,16}){1,3}-[A-Z][A-Za-z0-9]{0,37}Neural')
FIRST_ANSWER_BUDGET_S = 5.0
FIRST_AUDIO_RESERVE_S = 0.5


def first_answer_review_deadline(origin):
    return None if origin is None else origin + FIRST_ANSWER_BUDGET_S - FIRST_AUDIO_RESERVE_S


def diagnostic(conn, method, *args):
    observer = getattr(conn, "diagnostics", None)
    if observer is not None:
        result = getattr(observer, method)(*args)
        if method == 'mark' and result and getattr(conn, 's31_pending_question_cue', None):
            from core.utils.s31_question_cue import progress
            progress(conn, *args)
        return result


def report_loaded_voice_config(conn, tts_opening, asr_opening):
    target = getattr(conn, "_device_role_config", None)
    observer = getattr(conn, "diagnostics", None)
    if not isinstance(target, dict) or observer is None or conn.llm is None:
        return
    selected = conn.config.get("selected_module", {})
    modules = {"asrId": selected.get("ASR"), "llmId": selected.get("LLM"), "ttsId": selected.get("TTS")}
    if any(not actual or (target.get(key) and target[key] != actual) for key, actual in modules.items()):
        return
    receipt = {key: target.get(key) for key in ("bindingId", "agentId", "versionNo", "voiceId")}
    receipt.update(modules)
    openings = (tts_opening, asr_opening)

    def completed(_):
        if conn.stop_event.is_set() or not all(
            item.done() and not item.cancelled() and item.exception() is None for item in openings
        ):
            return
        observer.voice_config_loaded(receipt)

    for opening in openings:
        opening.add_done_callback(completed)


def recording_window(timing, pcm_bytes):
    """Endpoint time follows capture, never completion of a queued decoder."""
    end = timing.get('endpoint_wall') if isinstance(timing, dict) else None
    if (type(end) not in (int, float) or not math.isfinite(end) or end <= 0
            or type(pcm_bytes) is not int or not 0 < pcm_bytes <= 960000 or pcm_bytes % 2):
        return None
    return {'startedAt': end - pcm_bytes / 32000, 'endedAt': end,
            'durationMs': pcm_bytes / 32, 'clock': 'SERVER_RECEIVED_PCM_ENDPOINT'}


class ConnectionDiagnostics:
    def __init__(self, mac, connection_id, clock=time.monotonic, wall=time.time):
        self.mac, self.connection_id = mac.lower(), connection_id
        self.clock, self.wall = clock, wall
        self.started_at = int(wall() * 1000)
        self.last_seen = self.started_at
        self.last_activity = self.started_at
        self.state, self.reason = "CONNECTING", None
        self.sequence = 0
        self.lock = threading.RLock()
        self.events = deque(maxlen=100)
        self.owner_event_ids = OrderedDict()
        self.turn = None
        self.reply = None
        self.reply_progress = None
        self.voice_at = None
        self.speech_end = None
        self.pending_output = OrderedDict()
        self.last_wake_for_latency = None
        self.model_turns = 0
        self.voice_config = None
        self.voice_config_recorded = False

    def voice_config_loaded(self, receipt):
        with self.lock:
            if self.state == "READY" and not self.voice_config_recorded:
                self.voice_config = {**receipt, "loadedAt": int(self.wall() * 1000)}
                self.voice_config_recorded = True

    def latency_wake(self):
        with self.lock:
            self.last_wake_for_latency = self.clock()

    def ordinary_input(self, sentence, question, profile, interrupted):
        with self.lock:
            if (self.mac != S31_DEVICE_MAC or not self.turn or self.turn.get('source') != 'AUDIO'
                    or (sentence and self.turn.get('sentence') not in (None, sentence))
                    or self.turn.get('ordinaryInput') is not None or not isinstance(question, str) or not question):
                return
            from core.utils.s31_latency_receipts import question_key, record
            after_wake = self.last_wake_for_latency is not None and self.clock() - self.last_wake_for_latency < 60
            self.last_wake_for_latency = None
            self.model_turns += 1
            fields = dict(questionKey=question_key(question, profile), afterWake=after_wake,
                          afterInterrupt=bool(interrupted), firstOnConnection=self.model_turns == 1)
            self.turn['ordinaryInput'] = fields
            record(self.connection_id, self.turn['id'], self.turn['at'], 'attempt', fields)

    def input_decision(self, sentence, decision):
        with self.lock:
            if (not self.turn or not self.turn.get('ordinaryInput') or self.turn.get('sentence') != sentence
                    or decision not in ('ALLOW', 'BLOCK', 'CLARIFY', 'HELP', 'UNAVAILABLE', 'SUPERSEDED')):
                return
            from core.utils.s31_latency_receipts import record
            record(self.connection_id, self.turn['id'], self.turn['at'], 'admission', {'decision': decision})

    def model_input(self, sentence, question, profile, interrupted):
        with self.lock:
            self.ordinary_input(sentence, question, profile, interrupted)
            if not self.turn or self.turn.get('sentence') != sentence or not self.turn.get('ordinaryInput'):
                return
            from core.utils.s31_latency_receipts import first_seen, record
            fields = {**self.turn['ordinaryInput'], 'firstSeen': first_seen(question, profile)}
            record(self.connection_id, self.turn['id'], self.turn['at'], 'input', fields)

    def audio_source(self, sentence, source, voice):
        with self.lock:
            if (not self.turn or self.turn.get('sentence') != sentence
                    or source not in ('CLOUD_TTS', 'RECORDING')):
                return
            old = self.turn.get('audioSource')
            self.turn['audioSource'] = source if old in (None,source) else 'MIXED'
            if isinstance(voice, str) and (voice in PUBLIC_TTS_VOICES or (
                    source == 'CLOUD_TTS' and len(voice) <= 64 and EDGE_TTS_VOICE.fullmatch(voice))):
                self.turn['voice'] = voice

    def expect_output_receipt(self, sentence, has_capture_time):
        with self.lock:
            if not self.turn or not sentence or self.turn.get('sentence') != sentence:
                return
            self.turn['expectsPlayback'] = True
            self.pending_output.setdefault(sentence,(self.turn['id'], self.clock(), has_capture_time))
            if len(self.pending_output) > 32:
                self.pending_output.popitem(last=False)

    def output_written(self, sentence, elapsed_ms):
        with self.lock:
            if not isinstance(sentence,str) or sentence not in self.pending_output:
                return
            if elapsed_ms is not None and (type(elapsed_ms) is not int or not 0 <= elapsed_ms <= 120000):
                return
            turn_id, sent, has_capture_time = self.pending_output.pop(sentence)
            if self.clock() - sent > 120:
                return
            # The separate receipt can arrive after TURN was already persisted.
            durations = {'deviceWriteMs': elapsed_ms} if has_capture_time and elapsed_ms is not None else {}
            self.events.append({'id':turn_id + '-1', 'turnId':turn_id, 'kind':'PLAYBACK',
                                'at':int(self.wall()*1000),'durations':durations})
            if self.mac == S31_DEVICE_MAC and durations:
                from core.utils.s31_latency_receipts import record
                record(self.connection_id, turn_id, int(self.wall()*1000), 'board', durations)
                import logging
                logging.getLogger(__name__).info(
                    "S31_REPLY_BOARD_RECEIPT connection=%s turn=%s sentence=%s elapsedMs=%d",
                    self.connection_id, turn_id, sentence, elapsed_ms)

    def touch(self):
        with self.lock:
            self.last_seen = int(self.wall() * 1000)

    def activity(self):
        with self.lock:
            self.touch()
            self.last_activity = self.last_seen

    def ready(self):
        with self.lock:
            if self.state != "DISCONNECTED":
                self.state = "READY"

    def voice(self):
        with self.lock:
            self.voice_at = self.clock()
            self.speech_end = None

    def end_speech(self):
        with self.lock:
            self.speech_end = self.clock()

    def capture_asr(self):
        """Detached acoustic timing must not interrupt an audible reply."""
        with self.lock:
            now = self.clock()
            origin = (self.speech_end if self.speech_end is not None else
                      self.voice_at if self.voice_at is not None else now)
            kind = ('SERVER_MANUAL_STOP' if self.speech_end is not None else
                    'SERVER_VAD_FRAME' if self.voice_at is not None else 'UNKNOWN')
            self.voice_at = self.speech_end = None
            return {'origin': max(now - 30, min(origin, now)), 'origin_kind': kind,
                    'asr_queued': now, 'endpoint_wall': self.wall()}

    def asr_mark(self, timing, stage):
        if isinstance(timing, dict) and stage in ('asr_start', 'asr_done'):
            timing[stage] = self.clock()

    def accept_asr(self, timing):
        """Only validated, admitted speech starts the next business turn."""
        if not isinstance(timing, dict):
            return
        with self.lock:
            self.finish('INTERRUPTED')
            marks = dict(timing)
            marks['origin'] = marks.get('origin', self.clock())
            durations = {}
            for start, end, name in (('origin', 'asr_queued', 'vadMs'),
                    ('asr_queued', 'asr_start', 'asrQueueMs'),
                    ('asr_start', 'asr_done', 'asrMs')):
                if start in marks and end in marks:
                    durations[name] = max(0, round((marks[end] - marks[start]) * 1000))
            if marks.get('origin_kind') == 'UNKNOWN':
                durations.pop('vadMs', None)
            for field, key in (('capture_ms', 'captureMs'), ('vad_quiet_ms', 'vadQuietMs')):
                if field in marks:
                    durations[key] = marks[field]
            if 'asr_done' in marks:
                durations['routingQueueMs'] = max(0, round((self.clock() - marks['asr_done']) * 1000))
            for key in ('cloudMs', 'challengeMs', 'asrInputMs'):
                if type(marks.get(key)) is int:
                    durations[key] = marks[key]
            segment = marks.get('asr_segment') if self.mac == S31_DEVICE_MAC else None
            self.turn = {'id': segment or uuid.uuid4().hex, 'kind': 'TURN', 'at': int(self.wall() * 1000),
                'source': 'AUDIO', 'replyKind': 'UNKNOWN', 'marks': marks, 'durations': durations}

    def owner_elapsed(self, segment, name, elapsed_ms):
        with self.lock:
            if (self.turn and self.turn['id'] == segment and name in
                    ('ownerPolicyMs', 'ownerGrantMs', 'screenWaitMs', 'replyQueueMs')):
                self.turn['durations'][name] = max(0, round(elapsed_ms))

    def owner_stage(self, segment, stage, outcome, metrics=None):
        if self.mac != S31_DEVICE_MAC or not isinstance(segment, str) or not re.fullmatch('[a-f0-9]{32}', segment):
            return
        suffix = {'VOICE': '-2', 'WORDS': '-3', 'CAPTURE': '-4', 'EXIT': '-5', 'CUE': '-6', 'ASR': '-7'}[stage]
        key = segment + suffix
        with self.lock:
            if key in self.owner_event_ids:
                return
            self.owner_event_ids[key] = None
            if len(self.owner_event_ids) > 512:
                self.owner_event_ids.popitem(last=False)
            event = dict(id=key, kind='OWNER', at=int(self.wall()*1000), source=stage, outcome=outcome, turnId=segment)
            if metrics:
                event['durations'] = dict(metrics)
            self.events.append(event)

    def asr_fault(self, code):
        # An empty/noisy next capture must not fail the currently playing turn.
        with self.lock:
            self.events.append({'id': uuid.uuid4().hex, 'kind': 'FAULT',
                'at': int(self.wall() * 1000), 'code': code})

    def begin(self, source="TEXT"):
        with self.lock:
            self.finish("INTERRUPTED")
            now = self.clock()
            marks = {"origin": now}
            durations = {}
            if source == "AUDIO":
                marks = self.capture_asr()
                marks["asr_start"] = now
                marks.pop("asr_queued", None)
                if marks["origin_kind"] != "UNKNOWN":
                    durations["vadMs"] = round((now-marks["origin"])*1000)
            self.turn = {"id": uuid.uuid4().hex, "kind": "TURN", "at": int(self.wall()*1000),
                         "source": source, "replyKind": "UNKNOWN", "marks": marks, "durations": durations}
            self.reply_progress = None
            self.voice_at = self.speech_end = None

    def mark(self, stage, sentence=None):
        with self.lock:
            if self.state == "DISCONNECTED":
                return
            if stage in ("llm_start", "tts_start") and self.reply is None:
                self.reply = (sentence, self.clock())
            if self.turn is None:
                if stage != "policy_start":
                    return
                self.begin("TEXT")
            marks = self.turn["marks"]
            if sentence and self.turn.get("sentence") not in (None, sentence):
                return
            if sentence:
                self.turn["sentence"] = sentence
            reply_kinds = {"ordinary_reply": "MODEL", "model_request": "MODEL",
                           "fixed_reply": "FIXED", "fallback_reply": "FALLBACK", "arithmetic_answer": "ARITHMETIC",
                           "device_reply": "CONTROL", "education_reply": "EDUCATION",
                           "standby_reply": "STANDBY", "end_chat": "END_CHAT"}
            if stage in reply_kinds:
                self.turn["replyKind"] = reply_kinds[stage]
            if stage in marks:
                return
            marks[stage] = self.clock()
            intervals = {"asr_done": ("asr_start", "asrMs"),
                         "policy_done": ("policy_start", "policyMs"),
                         "llm_first": ("llm_start", "llmFirstTokenMs"),
                         "tts_start": ("llm_first", "llmToTtsMs"),
                         "first_audio": ("tts_start", "ttsFirstPacketMs")}
            if stage in intervals:
                start, key = intervals[stage]
                if start in marks:
                    self.turn["durations"][key] = max(0, round((marks[stage]-marks[start])*1000))
            if stage == "first_audio":
                durations = self.turn["durations"]
                if marks.get('origin_kind') != 'UNKNOWN':
                    durations["firstPacketMs"] = max(0, round((marks[stage]-marks["origin"])*1000))
                if 'asr_queued' in marks:
                    durations['endpointToFirstPacketMs'] = max(0, round((marks[stage]-marks['asr_queued'])*1000))
            return True

    def first_review_deadline(self, sentence=None, capture=False):
        with self.lock:
            if capture:
                origin = self.voice_at
            elif (self.turn and self.turn['source'] == 'AUDIO'
                    and self.turn.get('sentence') in (None, sentence)
                    and self.turn['marks'].get('origin_kind') != 'UNKNOWN'
                    and not self.turn['marks'].get('challengeMs')):
                origin = self.turn['marks']['origin']
            else:
                return None
            return first_answer_review_deadline(origin)

    def terminal_outcome(self, sentence, outcome):
        with self.lock:
            if self.turn and self.turn.get('sentence') == sentence:
                self.turn['terminal_outcome'] = outcome

    def pending_first_audio_deadline(self, sentence):
        with self.lock:
            if not self.turn or self.turn.get('sentence') != sentence:
                return None
            marks = self.turn['marks']
            if ('first_answer_budget' in marks and 'first_audio' not in marks
                    and 'terminal_outcome' not in self.turn):
                return marks['origin'] + FIRST_ANSWER_BUDGET_S

    def formal_capture_sample(self, sentence):
        with self.lock:
            if self.turn and self.turn.get('sentence') == sentence:
                marks = self.turn['marks']
                if ('first_unit_allowed' in marks and
                        (self.turn['replyKind'] == 'MODEL' or 'arithmetic_answer' in marks)):
                    return marks.get('vad_end_sample')
        return None

    def question_cue_origin(self, sentence):
        with self.lock:
            if self.turn and self.turn.get('sentence') == sentence and self.turn.get('source') == 'AUDIO':
                marks = self.turn['marks']
                sample, origin = marks.get('vad_end_sample'), marks.get('origin')
                if (marks.get('origin_kind') == 'SERVER_VAD_FRAME' and type(sample) is int
                        and 0 <= sample <= 0xffffffff and isinstance(origin, (int, float))):
                    return sample, origin, self.turn['id'], marks.get('asr_segment')
        return None

    def question_cue_remaining(self):
        with self.lock:
            timing = getattr(self, 'latest_formal_timing', {})
            keys = ('firstOutputReviewMs', 'approvedToCloudAudioMs', 'vadToCloudAudioMs', 'vadToFirstPacketMs')
            if (timing.get('replyKind') != 'MODEL' or timing.get('outcome') != 'SENT'
                    or any(type(timing.get(key)) is not int for key in keys)):
                return 850
            review, synthesis, pcm, packet = (timing[key] for key in keys)
        # Estimate only the remaining, audited audio path at first-unit review.
        downstream = max(0, packet - pcm) + 70
        return min(1320, max(620, review + synthesis + downstream))

    def question_cue_forecast(self, sentence, transport):
        with self.lock:
            turn = self.turn
            if (not turn or turn.get('sentence') != sentence or turn['replyKind'] != 'MODEL'
                    or self.state == 'DISCONNECTED'):
                return 'FINISHED', None
            marks = turn['marks'].copy()
            if 'cloud_pcm_start' in marks or 'first_audio' in marks:
                return 'ANSWER_READY', None
            recent = tuple(getattr(self, 'question_cue_model_timings', ()))
            now = self.clock()

        def usual(key, default, low, high):
            values = sorted(t[key] for t in recent if type(t.get(key)) is int)
            typical = values[(len(values) - 1) // 2] if values else default
            if len(values) < 3:
                typical = (typical * len(values) + default * (3 - len(values)) + 1) // 3
            return min(high, max(low, typical))

        def remaining(duration, mark):
            return max(0, duration - round((now - marks[mark]) * 1000))

        # Use model-only timings. A fast fixed/local answer must not replace
        # the forecast for the next model turn.
        model = usual('modelTokenToUnitMs', 700, 200, 1800)
        review = usual('firstOutputReviewMs', 500, 200, 850)
        synth = usual('approvedToCloudAudioMs', 360, 200, 700)
        wire = usual('cueDeliveryMs', 75, 45, 170) + 25
        warm = (0 if transport == 'READY' else
                usual('cueWarmMs', 280, 120, 450))
        if 'tts_task_sent' in marks:
            pcm = usual('ttsSubmitToPcmMs', 345, 170, 680)
            return 'SYNTHESIS', remaining(pcm, 'tts_task_sent') + wire
        if 'first_unit_allowed' in marks:
            return 'APPROVED', remaining(synth + warm, 'first_unit_allowed') + wire
        if 'formal_unit_ready' in marks:
            return 'REVIEW', max(remaining(review, 'formal_unit_ready'), warm) + synth + wire
        if 'llm_first' in marks:
            return 'MODEL', max(remaining(model, 'llm_first') + review, warm) + synth + wire
        if 'input_review_done' in marks:
            request = 'model_request' if 'model_request' in marks else 'input_review_done'
            first = usual('modelFirstTokenMs', 950, 350, 1800)
            return 'WAIT_MODEL', max(remaining(first, request) + model + review, warm) + synth + wire
        return 'WAIT_MODEL', None

    def start_policy(self):
        with self.lock:
            if self.turn is None or "policy_start" in self.turn["marks"]:
                self.begin("TEXT")
            self.mark("policy_start")

    def audio_progress(self, sentence):
        """Only a successfully sent audio packet extends the reply watchdog."""
        with self.lock:
            expected = self.turn.get("sentence") if self.turn else self.reply[0] if self.reply else None
            if self.state != "DISCONNECTED" and expected is not None and expected == sentence:
                self.reply_progress = self.clock()

    def finish(self, outcome="SENT", sentence=None):
        with self.lock:
            if self.reply and (sentence is None or sentence == self.reply[0]):
                self.reply = None
                self.reply_progress = None
            if self.turn is None or (sentence and self.turn.get("sentence") != sentence):
                return
            turn = self.turn
            turn["durations"]["totalMs"] = max(0, round((self.clock()-turn["marks"]["origin"])*1000))
            # A TTS stop without any audio is not a successful audio reply.
            if outcome == "SENT":
                outcome = turn.get('terminal_outcome', 'SENT' if 'first_audio' in turn['marks'] else 'NO_AUDIO')
            turn["outcome"] = outcome
            if turn.get('source') == 'AUDIO' and 'formal_unit_ready' in turn['marks']:
                # Keep the bridge independent of the manager's negotiated fields.
                marks = turn['marks']
                intervals = (('origin','asr_queued','endpointMs'),
                             ('asr_start','asr_done','recognitionMs'),
                             ('input_review_wait','input_review_done','inputReviewWaitMs'),
                             ('model_request','llm_first','modelFirstTokenMs'),
                             ('model_request','formal_unit_ready','modelFirstSentenceMs'),
                             ('llm_first','formal_unit_ready','modelTokenToUnitMs'),
                             ('first_output_review_start','first_output_review_done','firstOutputReviewMs'),
                             ('origin','input_review_done','inputApprovedMs'),
                             ('origin','formal_unit_ready','firstSentenceMs'),
                             ('origin','first_unit_allowed','outputApprovedMs'),
                             ('tts_start','first_unit_fresh_mp3','edgeFirstMp3Ms'),
                             ('first_unit_fresh_mp3','edge_decoded_pcm','mp3ToPcmMs'),
                             ('edge_decoded_pcm','first_audio','pcmToSentMs'),
                             ('tts_start','private_packet_ready','synthesisFirstPacketMs'),
                             ('tts_start','cloud_pcm_start','cloudFirstNonSilentPcmMs'),
                             ('first_unit_allowed','cloud_pcm_start','approvedToCloudAudioMs'),
                             ('first_unit_allowed','tts_task_sent','approvalToTtsSubmitMs'),
                             ('tts_task_sent','cloud_pcm_start','ttsSubmitToPcmMs'),
                             ('origin','cloud_pcm_start','vadToCloudAudioMs'),
                             ('origin','first_audio','vadToFirstPacketMs'))
                self.latest_formal_timing = {key:max(0, round((marks[end]-marks[start])*1000))
                    for start,end,key in intervals if start in marks and end in marks}
                origin_kind = marks.get('origin_kind', 'UNKNOWN')
                if origin_kind == 'UNKNOWN':
                    for key in ('endpointMs', 'vadToCloudAudioMs', 'vadToFirstPacketMs'):
                        self.latest_formal_timing.pop(key, None)
                details = turn['durations']
                self.latest_formal_timing.update(
                    turnId=turn['id'], replyKind=turn['replyKind'], outcome=turn['outcome'], source='SERVER_AUDIO',
                    acousticVerified=False, endpointOrigin=origin_kind,
                    preparedPcmPipeline='tts_prepared_pipeline' in marks,
                    captureMs=details.get('captureMs'), vadQuietMs=details.get('vadQuietMs'),
                    serverVoiceToEndpointMs=details.get('vadMs'),
                    endpointToFirstPacketMs=details.get('endpointToFirstPacketMs'))
                if 'asr_segment' in marks:
                    self.latest_formal_timing['asrSegment'] = marks['asr_segment']
                if 'arithmetic_answer' in marks:
                    self.latest_formal_timing['answerKind'] = 'LOCAL_ARITHMETIC'
                if turn['replyKind'] == 'MODEL' and turn['outcome'] == 'SENT':
                    timing = self.latest_formal_timing
                    if not hasattr(self, 'question_cue_model_timings'):
                        self.question_cue_model_timings = deque(maxlen=5)
                    sample = {k: timing[k] for k in ('modelFirstTokenMs', 'modelTokenToUnitMs', 'firstOutputReviewMs',
                                'approvedToCloudAudioMs', 'ttsSubmitToPcmMs') if k in timing}
                    if 'vadToFirstPacketMs' in timing and 'vadToCloudAudioMs' in timing:
                        sample['cueDeliveryMs'] = max(0, timing['vadToFirstPacketMs'] -
                                                      timing['vadToCloudAudioMs']) + 60
                    if 'approvalToTtsSubmitMs' in timing and timing['approvalToTtsSubmitMs'] >= 120:
                        sample['cueWarmMs'] = timing['approvalToTtsSubmitMs']
                    self.question_cue_model_timings.append(sample)
                from loguru import logger
                logger.bind(tag=__name__).info('formal_reply_timing {}', self.latest_formal_timing)
            if self.mac == S31_DEVICE_MAC and turn.get('source') == 'AUDIO':
                from core.utils.s31_latency_receipts import record
                marks = turn['marks']
                formal = self.latest_formal_timing if 'formal_unit_ready' in marks else {}
                record(self.connection_id, turn['id'], turn['at'], 'finished', dict(
                    timing=formal, outcome=turn['outcome'], kind=turn['replyKind'],
                    audioSource=turn.get('audioSource'), modelRequested='model_request' in marks,
                    route='local' if 'local_model_route' in marks else 'configured' if 'configured_model_route' in marks else 'unknown',
                    audio='cached' if 'first_unit_cached_mp3' in marks else 'fresh' if 'first_unit_fresh_mp3' in marks else 'unknown',
                    skippedOpeningRestatement='opening_restatement_skipped' in marks,
                    preparedDecoder='prepared_decoder_claimed' in marks,
                    synthesisSpareSent='first_synthesis_spare' in marks,
                    synthesisSpareWon='first_synthesis_spare_won' in marks))
            if self.mac == S31_DEVICE_MAC and turn.get('source') == 'AUDIO':
                marks = turn['marks']
                for begin, end, key in (('asr_done','formal_unit_ready','postAsrFirstMs'),
                                         ('edge_decoded_pcm','private_packet_ready','pcmToQueueMs'),
                                         ('private_packet_ready','first_audio','queueToWireMs'),
                                         ('input_review_wait','input_review_done','inputReviewMs'),
                                         ('first_output_review_start','first_output_review_done','outputReviewMs')):
                    if begin in marks and end in marks:
                        turn['durations'][key] = max(0, round((marks[end] - marks[begin]) * 1000))
            self.events.append({k: copy.deepcopy(turn[k]) for k in
                                ("id", "kind", "at", "source", "replyKind", "durations", "outcome",
                                 "audioSource", "voice", "expectsPlayback") if k in turn})
            self.turn = None

    def fault(self, code):
        with self.lock:
            self.events.append({"id": uuid.uuid4().hex, "kind": "FAULT", "at": int(self.wall()*1000), "code": code})
            if code != "DIAGNOSTICS_RECOVERED":
                self.finish("ERROR")

    def disconnect(self, reason="CLIENT_CLOSED"):
        with self.lock:
            if self.state == "DISCONNECTED":
                return
            self.finish("DISCONNECTED")
            self.state, self.reason = "DISCONNECTED", reason

    def snapshot(self):
        with self.lock:
            self.sequence += 1
            snapshot = {"mac": self.mac, "connectionId": self.connection_id, "startedAt": self.started_at,
                    "sequence": self.sequence, "state": self.state, "lastSeenAt": self.last_seen,
                    "lastActivityAt": self.last_activity, "reason": self.reason,
                    "events": copy.deepcopy(list(self.events))}
            if self.voice_config is not None:
                snapshot["voiceConfig"] = self.voice_config.copy()
            return snapshot

    def expire_turn(self, seconds=120, max_seconds=600):
        with self.lock:
            origin = self.turn["marks"]["origin"] if self.turn else self.reply[1] if self.reply else None
            progress = max(origin, self.reply_progress or origin) if origin is not None else None
            if origin is not None and (self.clock()-progress > seconds or self.clock()-origin > max_seconds):
                self.fault("TURN_TIMEOUT")
                return True
            return False

    def acknowledge(self, ids, voice_config=None):
        with self.lock:
            self.events = deque((e for e in self.events if e["id"] not in ids), maxlen=100)
            if voice_config is not None and voice_config == self.voice_config:
                self.voice_config = None


def _legacy_timing(event):
    if event.get('kind') != 'TURN':
        return event
    extra = {'captureMs', 'vadQuietMs', 'endpointToFirstPacketMs'}
    return {**event, 'durations': {key: value for key, value in event['durations'].items()
                                   if key not in extra}}


class DeviceDiagnostics:
    def __init__(self, config, logger):
        settings = config.get("manager-api", {})
        self.url = str(settings.get("url", "")).rstrip("/")
        self.secret = settings.get("secret", "")
        self.logger = logger
        self.connections = OrderedDict()
        self.extended_timing = False
        self.task = None
        self.client = None

    def connect(self, mac, connection_id):
        if not isinstance(mac, str) or not re.fullmatch(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}", mac):
            return None
        item = ConnectionDiagnostics(mac, connection_id)
        self.connections[connection_id] = item
        # Bound retained disconnected sessions during manager outages.
        if len(self.connections) > 500:
            for key, value in list(self.connections.items()):
                if value.state == "DISCONNECTED":
                    del self.connections[key]
                    break
        return item

    def start(self):
        if self.url and self.secret and self.task is None:
            self.task = asyncio.create_task(self._run())

    async def flush(self):
        if not self.url or not self.secret:
            return []
        delivered = []
        for key, item in list(self.connections.items()):
            if item.state == "DISCONNECTED" and item.last_seen < int(time.time()*1000)-7*86400000:
                self.connections.pop(key, None)
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=httpx.Timeout(3, connect=1), trust_env=False)
        # Acknowledged disconnected entries are removed below. Slice a stable
        # list so those removals cannot shift later batches past the offset.
        # Connections arriving during an awaited POST belong to the next flush.
        pending = list(self.connections.values())
        for offset in range(0, len(pending), 25):
            items = pending[offset:offset+25]
            snapshots = [item.snapshot() for item in items]
            if not snapshots:
                continue
            headers = {"Authorization": "Bearer " + self.secret}
            for extended in (True, False) if self.extended_timing else (False,):
                outgoing = snapshots if extended else [
                    {**{k: v for k, v in s.items() if k != "voiceConfig"},
                     "events": [_legacy_timing(e) for e in s["events"]]} for s in snapshots
                ]
                response = await self.client.post(self.url + "/config/device-diagnostics",
                                                  json={"devices": outgoing}, headers=headers)
                response.raise_for_status()
                result = response.json()
                if result.get("code") == 0:
                    break
                # A rolling downgrade can reject the new fields. Re-submit the
                # same idempotent events using the known v1 wire contract.
                self.extended_timing = False
            else:
                raise ValueError("DIAGNOSTICS_UNAVAILABLE")
            self.extended_timing = getattr(response, "headers", {}).get("X-Voice-Timing-Schema") == "2"
            for item, snapshot in zip(items, snapshots):
                delivered.append(item)
                item.acknowledge({e["id"] for e in snapshot["events"]},
                                 snapshot.get("voiceConfig") if extended else None)
                if (snapshot["state"] == "DISCONNECTED" and item.state == "DISCONNECTED"
                        and not item.events and (item.voice_config is None or not self.extended_timing)):
                    self.connections.pop(item.connection_id, None)
        return delivered

    async def _run(self):
        failed = False
        try:
            while True:
                try:
                    delivered = await self.flush()
                    if failed:
                        for item in delivered:
                            item.fault("DIAGNOSTICS_RECOVERED")
                            self.connections[item.connection_id] = item
                    failed = False
                except Exception:
                    if not failed:
                        self.logger.bind(tag=__name__).warning("DIAGNOSTICS_UNAVAILABLE")
                    failed = True
                await asyncio.sleep(5)
        finally:
            if self.client:
                await self.client.aclose()

    async def close(self):
        if self.task:
            self.task.cancel()
            try:
                await self.task
            except asyncio.CancelledError:
                pass
            self.task = None
            self.client = None
        for item in list(self.connections.values()):
            item.disconnect("SERVER_SHUTDOWN")
        try:
            await asyncio.wait_for(self.flush(), timeout=3)
        except Exception:
            pass
        finally:
            if self.client:
                await self.client.aclose()
                self.client = None

    async def probe(self, conn):
        """WebSocket control ping; application traffic is not required for liveness."""
        try:
            while not conn.stop_event.is_set():
                await asyncio.sleep(15)
                pong = await conn.websocket.ping()
                await asyncio.wait_for(pong, timeout=10)
                diagnostic(conn, "touch")
                if not conn.stop_event.is_set() and diagnostic(conn, "expire_turn"):
                    conn.diagnostic_close_reason = "TURN_TIMEOUT"
                    await conn.close()
                    return
        except asyncio.CancelledError:
            raise
        except Exception:
            if not conn.stop_event.is_set():
                conn.diagnostic_close_reason = "HEARTBEAT_TIMEOUT"
                diagnostic(conn, "fault", "HEARTBEAT_TIMEOUT")
                await conn.close()

