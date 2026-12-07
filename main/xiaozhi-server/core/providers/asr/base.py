import os
import io
import wave
import uuid
import json
import time
import copy
import queue
import shutil
import asyncio
import tempfile
import traceback
import threading
from core.utils import asr_timing
from core.utils.device_diagnostics import diagnostic, first_answer_review_deadline, recording_window
from core.utils.speech_input import recognition_issue, playback_echo, playback_control_from_mixed_echo, capture_playback, playback_pause_candidate, playback_backchannel
from core.utils.speech_input import standalone_profile_wake
from core.utils.learning_trace import learning_trace
from core.utils.audio_input import (AudioInputUtterance, EndpointContinuation, detach_utterance,
                                    retain_pcm_preroll, endpoint_quiet_preroll, resync_capture)
from core.utils.fast_stop import probe_short_stop, confirmed_stop_result, explicit_stop
from core.utils.recognition_dispatcher import RecognitionDispatcher, capture_exit, current_recognition
from core.utils.recognized_turns import submit_recognized_turn
from core.utils.s31_owner_voiceprint import MAX_SAMPLE_BYTES, PCM_BYTES_PER_SECOND, owner_sample, requires_owner_voice
from core.utils import owner_interruption
from core.utils.s31_owner_turn import VoiceTurn, applies as registered_adult, window_open

from abc import ABC, abstractmethod
from contextvars import ContextVar
from config.logger import setup_logging
from core.providers.asr.dto.dto import InterfaceType
from core.handle.receiveAudioHandle import startToChat
from core.handle.reportHandle import enqueue_asr_report
from core.utils.util import remove_punctuation_and_length
from core.handle.receiveAudioHandle import handleAudioMessage
from typing import Optional, Tuple, List, NamedTuple, TYPE_CHECKING


if TYPE_CHECKING:
    from core.connection import ConnectionHandler

TAG = __name__
logger = setup_logging()
verified_cloud_request = ContextVar('verified_cloud_request', default=None)
verified_cloud_capture = ContextVar('verified_cloud_capture', default=None)


class ASRProviderBase(ABC):
    def __init__(self):
        pass

    async def enrich_lookup(self, pcm, transcript):
        return transcript

    async def finalize_preview(self, pcm, transcript, playback):
        """Apply provider final checks to a byte-identical speculative result."""
        return await self.enrich_lookup(pcm, transcript)

    # 打开音频通道
    async def open_audio_channels(self, conn: "ConnectionHandler"):
        conn.asr_priority_thread = threading.Thread(
            target=self.asr_text_priority_thread, args=(conn,), daemon=True
        )
        conn.asr_priority_thread.start()

    # 有序处理ASR音频
    def asr_text_priority_thread(self, conn: "ConnectionHandler"):
        while not conn.stop_event.is_set():
            try:
                message = conn.asr_audio_queue.get(timeout=1)
                future = asyncio.run_coroutine_threadsafe(
                    handleAudioMessage(conn, message),
                    conn.loop,
                )
                future.result()
            except queue.Empty:
                continue
            except Exception as e:
                logger.bind(tag=TAG).error(
                    f"处理ASR文本失败: {str(e)}, 类型: {type(e).__name__}, 堆栈: {traceback.format_exc()}"
                )
                continue

    # 接收音频
    async def receive_audio(self, conn: "ConnectionHandler", pcm_frame, audio_have_voice):
        continuation = getattr(conn, 's31_endpoint_continuation', None)
        if continuation is not None:
            continuation.observe(conn, pcm_frame, audio_have_voice)
        # Endless noise/manual capture cannot retain minutes of PCM or submit a
        # truncated command. A fresh quiet boundary is required after this cap.
        packet_limit = 1536 if getattr(conn, 'voice_frame_ms', 60) == 20 else 1024
        if len(conn.asr_audio) >= packet_limit or sum(map(len, conn.asr_audio)) + len(pcm_frame) > 960000:
            resync_capture(conn)
            return
        if audio_have_voice:
            quiet_history = getattr(conn, 'asr_endpoint_preroll', b'')
            if quiet_history:
                conn.asr_audio = retain_pcm_preroll([quiet_history, *conn.asr_audio])
                conn.asr_endpoint_preroll = b''
        if audio_have_voice and getattr(conn, 'asr_playback_snapshot', None) is None:
            conn.asr_playback_snapshot = capture_playback(conn)
        if conn.client_listen_mode == "manual":
            # 手动模式：缓存音频用于ASR识别
            conn.asr_audio.append(pcm_frame)
        else:
            # 自动/实时模式：使用VAD检测
            conn.asr_audio.append(pcm_frame)

            capture = getattr(conn, 'duplex_microphone', None)
            active_pause = owner_interruption.capturing(conn)
            if active_pause is not None and active_pause.quiet and audio_have_voice:
                active_pause.post_drain_voice = True
            board_interruption = (getattr(capture, 'device_onset', None) is not None
                                 and capture.generation == conn.audio_input_generation)
            advance_capture = getattr(self, 'advance_verified_capture', None)
            if advance_capture is not None:
                advance_capture(conn, pcm_frame, audio_have_voice, board_interruption)
            if board_interruption:
                # The board already stopped this sentence. Keep its ADC span
                # intact and reserve recognition capacity for the whole turn.
                if capture.defer_endpoint(conn.client_voice_stop, audio_have_voice,
                                         getattr(conn, '_vad_last_probability', 0.),
                                         getattr(conn.vad, 'vad_threshold_low', .2)):
                    conn.client_voice_stop = False
            elif not requires_owner_voice(conn):
                from core.utils.incremental_asr import feed_incremental_control, prepare_audio_while_speaking
                feed_incremental_control(conn, audio_have_voice)
                probe_short_stop(conn, audio_have_voice)
                from core.utils.direct_interruption import preserving_probe_input
                if not preserving_probe_input(conn):
                    prepare_audio_while_speaking(conn, pcm_frame, audio_have_voice)
                    from core.utils.asr_preview import probe_asr_preview
                    probe_asr_preview(conn, audio_have_voice)
            elif owner_interruption.wake_flow_supported(conn) and (not registered_adult(conn) or window_open(conn, sum(map(len, conn.asr_audio)) / PCM_BYTES_PER_SECOND)):
                from core.utils.s31_owner_voiceprint import prepare_owner_comparison
                from core.utils.s31_owner_features import prepare
                prepare_owner_comparison(conn, audio_have_voice, self._pcm_to_wav)
                prepare(conn, self, audio_have_voice)
                from core.utils.s31_streaming_input import prepare as prepare_streaming_input
                prepare_streaming_input(conn, self, audio_have_voice, self._pcm_to_wav)

            # 如果没有语音，且之前也没有声音，缓存部分音频
            if not audio_have_voice and not conn.client_have_voice:
                conn.asr_audio = retain_pcm_preroll(conn.asr_audio)
                return

            # 自动模式下通过VAD检测到语音停止时触发识别
            if conn.asr.interface_type != InterfaceType.STREAM and conn.client_voice_stop:
                owner_pause = owner_interruption.capturing(conn)
                if ((owner_pause is not None and owner_pause.sentence and not owner_pause.quiet)
                        or owner_interruption.defer_endpoint(owner_pause) or
                        (owner_interruption.wake_flow_supported(conn) and
                         owner_interruption.fixed_prompt_playing(conn) and
                         (owner_pause is not None and not owner_pause.quiet or
                          owner_pause is None and not conn.welcome_msg['features'].get('s31_question_cue_v1')))):
                    return
                # 直接使用asr_audio中的PCM数据
                pcm_bytes = b"".join(conn.asr_audio)
                from core.utils.incremental_asr import prepared_endpoint
                utterance = detach_utterance(conn, [pcm_bytes], owner_pause=owner_pause)
                features = getattr(conn, 's31_feature_prefix', None)
                conn.s31_feature_prefix = None
                utterance.streaming_input = getattr(conn, 's31_streaming_input', None)
                from core.utils.s31_streaming_input import owner_left_dictionary, primary_at_endpoint
                utterance.owner_new_topic = owner_left_dictionary(conn)
                utterance.owner_primary = primary_at_endpoint(utterance.streaming_input,
                    getattr(conn, 'asr_vad_position', None), utterance.playback, pcm_bytes)
                conn.s31_streaming_input = None
                if features is not None and features[0] == (utterance.timing or {}).get('capture_epoch'):
                    utterance.owner_features = features
                utterance.owner_preparation = getattr(conn, 's31_owner_preparation', None)
                conn.s31_owner_preparation = None
                utterance.wake_followup = owner_interruption.wake_followup(conn)
                utterance.owner_prompt_end = (getattr(conn, 's31_owner_prompt_end', None)
                                             if utterance.wake_followup and owner_pause is None else None)
                if owner_pause is not None:
                    owner_pause.detached = True
                if not board_interruption and not getattr(utterance, 'interrupt_boundary', None):
                    utterance.prepared_audio = prepared_endpoint(conn, pcm_bytes, utterance)
                confirmed_stop = None if board_interruption else confirmed_stop_result(conn)
                quiet_history = endpoint_quiet_preroll(conn, pcm_bytes) if not confirmed_stop else b''
                # Detach the finished utterance before awaiting recognition.
                # A concurrent listen.stop must not submit this buffer again,
                # and completing old ASR must not erase the next command.
                decision = getattr(conn, 'asr_vad_decision', None)
                quiet_limit = getattr(conn, '_s31_endpoint_continuation_ms', None)
                if (quiet_limit is not None and not confirmed_stop and owner_pause is None
                        and not board_interruption and decision is not None
                        and decision[1] == 'SILERO_CONFIRMED_QUIET'):
                    continuation = EndpointContinuation(conn, utterance, pcm_bytes, quiet_limit)
                    conn.reset_audio_states(preserve_vad_context=True)
                    continuation.attach(conn)
                else:
                    conn.reset_audio_states()
                conn.asr_endpoint_preroll = quiet_history
                # VAD already confirmed speech. A short acknowledgement must
                # not disappear merely because it is shorter than 900 ms.
                if len(pcm_bytes) >= 5760:  # 180 ms, mono PCM16 at 16 kHz
                    if confirmed_stop:
                        await self.dispatch_voice_stop(conn, utterance, confirmed_stop=confirmed_stop)
                    else:
                        await self.dispatch_voice_stop(conn, utterance)
                else:
                    capture_exit(conn, utterance, 'INVALID_CAPTURE')

    async def dispatch_voice_stop(self, conn, utterance, confirmed_stop=None):
        timing = getattr(utterance, 'timing', None) or {}
        end = timing.get('vad_end_sample')
        boundary = getattr(conn, 's31_wake_word_end', None)
        if boundary is not None and not confirmed_stop:
            from core.utils.s31_stream_wake import wake_tail_only
            if wake_tail_only(timing, boundary, getattr(utterance, 'generation', None)):
                continuation = getattr(utterance, 'endpoint_continuation', None)
                if continuation is not None:
                    continuation.resolve(conn, False)
                conn.asr_endpoint_preroll = b''
                trace = getattr(utterance, 'asr_timing', None)
                logger.bind(tag=TAG).info('S31_WAKE_TAIL_ONLY segment={} vadEnd={} wakeEnd={}',
                                          getattr(trace, 'ident', None), end, boundary[1])
                capture_exit(conn, utterance, 'WAKE_ONLY')
                return
        if (type(end) is int and timing.get('origin_kind') == 'SERVER_VAD_FRAME'
                and (getattr(conn, 'welcome_msg', None) or {}).get('features', {}).get('s31_speech_end_v1')):
            try:
                await conn.websocket.send(json.dumps({'type': 's31_speech_end',
                                                      'session_id': conn.session_id, 'speech_end': end}))
            except Exception as exc:
                logger.bind(tag=TAG).debug("S31 speech end timing unavailable: {}", type(exc).__name__)
        refresh = getattr(getattr(conn, "tts", None), "refresh_wake_preconnect", None)
        if refresh:
            refresh()
        # Legacy provider integrations may own their own audio loop. Managed
        # connections detach final ASR so VAD/interrupt capture keeps draining.
        if not hasattr(conn, 'recognition_dispatcher'):
            asr_timing.queued(utterance)
            if confirmed_stop:
                return await self.handle_voice_stop(conn, utterance, confirmed_stop=confirmed_stop)
            return await self.handle_voice_stop(conn, utterance)
        if conn.recognition_dispatcher is None:
            conn.recognition_dispatcher = RecognitionDispatcher(conn, self.handle_voice_stop)
        if conn.recognition_dispatcher.submit(utterance, confirmed_stop):
            asr_timing.queued(utterance)

    # 处理语音停止
    async def handle_voice_stop(self, conn: "ConnectionHandler", asr_audio_task: List[bytes], confirmed_stop=None):
        """Apply the S31's current voice authorization before recognizing a turn."""
        input_generation = getattr(asr_audio_task, 'generation', None)
        if input_generation is None:
            input_generation = getattr(conn, "audio_input_generation", 0)
        stopped = getattr(conn, 'stop_event', None)
        if (getattr(asr_audio_task, 'invalid_duplex_capture', False)
                or not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, 'audio_input_generation', 0)
                or (stopped is not None and stopped.is_set())):
            capture_exit(conn, asr_audio_task, 'INVALID_CAPTURE' if getattr(asr_audio_task, 'invalid_duplex_capture', False) else 'SUPERSEDED')
            return
        playback = getattr(asr_audio_task, 'playback', None) or capture_playback(conn)
        from core.utils.s31_dialogue_ui import begin_recognition, end_unrouted_recognition
        owner_required = requires_owner_voice(conn)
        from core.utils.s31_owner_voiceprint import needs_replay_confirmation, question_acknowledgement_enabled, threshold_for
        verified_cloud = (getattr(self, 'verified_turn_cloud', False)
                          or getattr(self, 'siliconflow', False))
        owner_pause = getattr(asr_audio_task, 'owner_pause', None)
        wake_followup = getattr(asr_audio_task, 'wake_followup', None)
        display_turn = None if owner_required else begin_recognition(conn, asr_audio_task, playback)
        display_routed = False
        exit_reason = None
        voice_reported = False
        words_reported = False
        admitted = False
        voiceprint_skipped = False
        cue_task = None
        verified_asr_status = None
        timing = getattr(asr_audio_task, 'timing', None) or diagnostic(conn, 'capture_asr')
        origin = (timing.get('origin') if timing and timing.get('origin_kind') != 'UNKNOWN'
                  and getattr(conn, 's31_quality_session', False) else None)
        diagnostic(conn, 'asr_mark', timing, 'asr_start')
        handler_started = time.monotonic()
        continuation = getattr(asr_audio_task, 'endpoint_continuation', None)

        async def trace_recognition(text, route, details):
            if not voiceprint_skipped:
                await learning_trace.record(conn, text, 'AUDIO', getattr(conn, 'education_mode', {}), route, details)

        try:
            total_start_time = time.monotonic()

            # 数据已经是PCM直接使用
            combined_pcm_data = b"".join(asr_audio_task)
            if owner_required:
                if getattr(asr_audio_task, 'owner_comparison_started', False):
                    return
                if owner_pause is not None and (
                        not owner_pause.valid(conn) or not owner_pause.quiet or owner_pause.compared):
                    return
                segment = getattr(getattr(asr_audio_task, 'asr_timing', None), 'ident', None)
                owner = getattr(conn, 's31_owner_voiceprint', None)
                if owner is None:
                    diagnostic(conn, 'owner_stage', segment, 'VOICE', 'OWNER_UNAVAILABLE')
                    logger.bind(tag=TAG).info('S31_OWNER_GATE disposition=IGNORE outcome=OWNER_UNAVAILABLE')
                    return
                if (not 5760 <= len(combined_pcm_data) <= MAX_SAMPLE_BYTES
                        or len(combined_pcm_data) % 2):
                    diagnostic(conn, 'owner_stage', segment, 'VOICE', 'INVALID_SAMPLE')
                    logger.bind(tag=TAG).info('S31_OWNER_GATE disposition=IGNORE outcome=INVALID_SAMPLE')
                    return
                if registered_adult(conn):
                    in_window = getattr(asr_audio_task, 'owner_window_open', None)
                    if in_window is None:
                        in_window = window_open(conn, len(combined_pcm_data) / PCM_BYTES_PER_SECOND)
                    if not in_window:
                        exit_reason = 'OUTSIDE_WINDOW'
                        return
                voice_pcm = owner_sample(combined_pcm_data, timing, getattr(asr_audio_task, 'asr_timing_end', None),
                                         getattr(asr_audio_task, 'owner_prompt_end', None))
                bound_cloud_audio = (registered_adult(conn) and verified_cloud
                                     and getattr(asr_audio_task, 'duplex_capture', None) is None)
                review_pcm = voice_pcm if bound_cloud_audio else combined_pcm_data
                # Speaker evidence always uses the original microphone window. Only the
                # local text decoder may discard proven quiet for an ordinary turn.
                if (registered_adult(conn) and owner_pause is None and hasattr(self, 'prepare_owner_primary')
                        and isinstance(asr_audio_task, AudioInputUtterance)):
                    from core.utils.incremental_asr import ordinary_capture
                    from core.utils.s31_owner_voiceprint import local_recognition_pcm
                    if ordinary_capture(conn, playback, dictionary_question=getattr(asr_audio_task,'owner_new_topic',False)):
                        review_pcm = local_recognition_pcm(combined_pcm_data, timing, getattr(asr_audio_task,'asr_timing_end',None))
                        asr_audio_task.local_asr_pcm = review_pcm
                # The comparison service accounts for transport padding separately from captured audio.
                owner_wav = self._pcm_to_wav(voice_pcm)
                if isinstance(asr_audio_task, AudioInputUtterance):
                    asr_audio_task.owner_comparison_started = True
                if owner_pause is not None:
                    owner_pause.compared = True
                    comparison = await owner.compare(owner_wav, during_pause=True)
                    logger.bind(tag=TAG).info('S31_OWNER_PAUSE_COMPARISON ticket={} outcome={} score={}',
                                              owner_pause.ticket, comparison.outcome, comparison.score)
                else:
                    from core.utils.s31_owner_voiceprint import finish_owner_comparison
                    candidate = getattr(asr_audio_task, 'streaming_input', None)
                    from core.utils.s31_streaming_input import local_review_provider
                    local_review = local_review_provider(conn,self)
                    reader = getattr(local_review, 'prepare_full_mandarin_read', None)
                    if (candidate is not None and reader is not None and candidate.work is not None
                            and candidate.owner is owner and candidate.followup == bool(wake_followup)
                            and candidate.epoch == (timing or {}).get('capture_epoch')
                            and combined_pcm_data.startswith(candidate.prefix)):
                        asr_audio_task.streaming_readback = reader(review_pcm, playback)
                        from core.utils.incremental_asr import ordinary_capture
                        prepare = getattr(self, 'prepare_owner_primary', None)
                        if (prepare and not getattr(asr_audio_task, 'owner_primary', None)
                                and ordinary_capture(conn, playback, dictionary_question=getattr(asr_audio_task, 'owner_new_topic', False))):
                            asr_audio_task.owner_full_primary = (review_pcm, asyncio.create_task(
                                prepare(review_pcm, playback, full=True)))
                    comparison = await finish_owner_comparison(
                        owner, owner_wav, bool(wake_followup), asr_audio_task)
                if wake_followup:
                    logger.bind(tag=TAG).info('S31_FLOW_COMPARE wake={} outcome={} score={}',
                                              wake_followup, comparison.outcome, comparison.score)
                if (not current_recognition(conn, asr_audio_task)
                        or input_generation != getattr(conn, "audio_input_generation", 0)
                        or (stopped is not None and stopped.is_set())):
                    return
                passive_outcome = comparison.outcome
                profile_version = comparison.profile_version
                voiceprint_skipped = passive_outcome == 'VOICEPRINT_SKIPPED' and profile_version is not None
                admitted = passive_outcome == 'MATCH' or voiceprint_skipped
                if not voiceprint_skipped:
                    from core.utils.s31_owner_comparison import save_requested_comparison
                    save_requested_comparison(conn, owner, comparison, owner_wav)
                if (needs_replay_confirmation(comparison, owner.device)
                        and owner_pause is None and registered_adult(conn) and isinstance(asr_audio_task, AudioInputUtterance)
                        and await owner.permits(profile_version)):
                    from core.utils.s31_question_challenge import confirm
                    from core.utils.s31_owner_voiceprint import prepare_owner_reply
                    prepare_owner_reply(conn)
                    if verified_cloud:
                        self.prepare_wake_input(conn)
                    confirmation_start = time.monotonic()
                    admitted = await confirm(conn,owner,asr_audio_task,owner_wav,segment,
                                             after_wake=bool(wake_followup), profile_version=profile_version)
                    if isinstance(timing, dict):
                        timing['challengeMs'] = round((time.monotonic() - confirmation_start) * 1000)
                    if (not current_recognition(conn,asr_audio_task) or owner is not getattr(conn,'s31_owner_voiceprint',None)
                            or input_generation != getattr(conn,'audio_input_generation',0)):
                        return
                if admitted and not await owner.permits(profile_version, enabled=not voiceprint_skipped):
                    admitted, passive_outcome = False, 'OWNER_UNAVAILABLE'
                decision = 'MATCH' if admitted and not voiceprint_skipped else passive_outcome
                logger.bind(tag=TAG).info('S31_OWNER_GATE disposition={} outcome={} score={} segment={}',
                                          'ALLOW' if admitted else 'IGNORE', decision, comparison.score, segment)
                from core.utils.s31_owner_voiceprint import owner_signal_levels
                rms, peak, clipped = owner_signal_levels(voice_pcm)
                metrics = dict(comparison.measurements or {})
                metrics.update(rms=rms, peak=peak, clipped=clipped)
                if not voiceprint_skipped:
                    metrics.update(comparedMs=len(voice_pcm)//32, thresholdMilli=round(1000 * threshold_for(owner.device)))
                if comparison.score is not None:
                    metrics['scoreMilli'] = round(1000 * comparison.score)
                if isinstance(timing, dict) and 'challengeMs' in timing:
                    metrics['challengeMs'] = timing['challengeMs']
                receipt = 'MATCH_CODE' if decision == 'MATCH' and passive_outcome != 'MATCH' else decision
                diagnostic(conn, 'owner_stage', segment, 'VOICE', receipt, metrics)
                voice_reported = True
                if comparison.evidence:
                    logger.bind(tag=TAG).info('S31_IDENTITY segment={} primary={} supplement={} cohort={} live={} outcome={} speakerVerified={}',
                        segment, *comparison.evidence, passive_outcome, comparison.identity_matched or passive_outcome=='MATCH')
                if not admitted:
                    return
                if registered_adult(conn):
                    mode = (profile_version, not voiceprint_skipped)
                    if getattr(conn, 's31_question_mode', None) != mode:
                        from core.handle.petHandle import clear_session_context
                        clear_session_context(conn)
                        conn.s31_question_mode = mode
                if owner_pause is not None and not voiceprint_skipped:
                    conn.logger.bind(tag=TAG).info('S31_OWNER_PAUSE_MATCH ticket={} score={}',
                                                  owner_pause.ticket, comparison.score)
                if isinstance(asr_audio_task, AudioInputUtterance):
                    from core.utils.incremental_asr import ordinary_capture
                    asr_audio_task.review_mandarin_question = ordinary_capture(conn, playback,
                        dictionary_question=getattr(asr_audio_task, 'owner_new_topic', False))
                    if owner_pause is None and asr_audio_task.review_mandarin_question:
                        # Open only the synthesis transport while the recognizer decides
                        # whether the owner's sound actually contained words.
                        from core.utils.s31_owner_voiceprint import prepare_owner_reply
                        prepare_owner_reply(conn)
                        from core.utils.s31_streaming_input import final_candidate
                        asr_audio_task.streaming_words = None if voiceprint_skipped else final_candidate(
                            getattr(asr_audio_task, 'streaming_input', None), owner, bool(wake_followup),
                            asr_audio_task, review_pcm if bound_cloud_audio else combined_pcm_data,
                            getattr(local_review, '_stop_recognizer', None))
                        if getattr(conn, 's31_quality_session', False):
                            def review_primary(result):
                                from core.utils.early_input_review import start, owner_question
                                from core.utils.speech_intents import complete_arithmetic, text_content
                                if (not current_recognition(conn, asr_audio_task)
                                        or input_generation != getattr(conn, 'audio_input_generation', 0)
                                        or standalone_profile_wake(conn, result)):
                                    return
                                words = text_content(result)
                                arithmetic = complete_arithmetic(words)
                                if arithmetic or owner_question(result, playback, getattr(self, 'language', 'auto')):
                                    asr_audio_task.prepared_input_review = start(
                                        conn, words, allow_arithmetic=arithmetic,
                                        deadline=first_answer_review_deadline(origin))
                            asr_audio_task.review_primary = review_primary
                            from core.utils.s31_streaming_input import review_agreement
                            asr_audio_task.s31_early_review_open = True
                            if not verified_cloud:
                                review_agreement(asr_audio_task.streaming_words,
                                    getattr(asr_audio_task, 'streaming_readback', None), review_primary,
                                    lambda: asr_audio_task.s31_early_review_open and current_recognition(conn, asr_audio_task)
                                    and getattr(asr_audio_task, 'prepared_input_review', None) is None)
                display_turn = begin_recognition(conn, asr_audio_task, playback)

            capture_window = recording_window(timing, len(combined_pcm_data))
            if not voiceprint_skipped:
                from core.utils.diagnostic_audio import diagnostic_audio
                await diagnostic_audio.capture_utterance(conn, combined_pcm_data, capture_window)
            if not current_recognition(conn, asr_audio_task):
                return

            # 预先准备WAV数据
            wav_data = None
            if (not owner_required and conn.voiceprint_provider and combined_pcm_data
                    and not getattr(conn, "monitor_protected", False)):
                wav_data = self._pcm_to_wav(combined_pcm_data)

            # Speculation may pause playback, but only identical complete PCM
            # can reuse its transcript at the final endpoint.
            preview = getattr(asr_audio_task, "preview", None)
            # New PCM, even when VAD called it silence, can contain a weak
            # suffix/negation. Only byte-identical complete audio is reusable.
            if getattr(asr_audio_task, 'preview_bytes', 0) != len(combined_pcm_data):
                preview = None
            if getattr(playback, 'client_is_speaking', False):
                preview = None  # Full playback-aware recognition owns the acoustic review.
            # Stop probes silence the old playback, but final actions must use
            # the complete audio, including any low-voice trailing correction.
            logger.bind(tag=TAG).info(
                f"本轮录音统计: audioMs={len(combined_pcm_data)//32}, "
                f"previewAudioMs={getattr(asr_audio_task, 'preview_bytes', 0)//32}, reusedPreview={bool(preview)}")

            async def recognize():
                if scope and bound_cloud_audio:
                    # Transcribe exactly the question admitted under the selected mode.
                    # Audio retained from a preceding turn must not be sent as part of the requested words.
                    tail_samples = getattr(self, 'verified_transcription_tail', None)
                    capture_end = getattr(asr_audio_task, 'asr_timing_end', None)
                    vad_end = timing.get('vad_end_sample')
                    if (tail_samples and timing.get('endpoint_reason') != 'SILERO_CONFIRMED_QUIET'
                            and type(capture_end) is int and type(vad_end) is int):
                        # An unconfirmed ending can contain weak speech in the quiet
                        # buffer. Forward those samples already captured at endpoint.
                        captured_tail = (capture_end - vad_end) & 0xffffffff
                        if captured_tail <= min(len(combined_pcm_data) // 2, 19200):
                            tail_samples = max(tail_samples, captured_tail)
                    cloud_pcm = (owner_sample(combined_pcm_data, timing,
                                  capture_end,
                                 getattr(asr_audio_task, 'owner_prompt_end', None),
                                 tail_samples=tail_samples) if tail_samples else voice_pcm)
                    timing['asrInputMs'] = len(cloud_pcm) // 32
                    return await self.speech_to_text_wrapper([cloud_pcm], conn.session_id)
                if getattr(asr_audio_task, 'local_asr_pcm', None) is not None:
                    timing['asrInputMs'] = len(asr_audio_task.local_asr_pcm) // 32
                    if asr_audio_task.local_asr_pcm is not combined_pcm_data:
                        return await self.speech_to_text_wrapper(asr_audio_task, conn.session_id)
                if owner_pause is not None:
                    # A verified hardware pause gives the new sentence its
                    # own capture; retain its prefix and avoid an extra pass.
                    from dataclasses import replace
                    task = copy.copy(asr_audio_task)
                    task.playback = replace(playback, client_is_speaking=False)
                    task.preview = task.prepared_audio = None
                    task.preview_bytes = 0
                    return await self.speech_to_text_wrapper(task, conn.session_id)
                span = getattr(asr_audio_task, 'duplex_capture', None)
                if span is not None:
                    from core.utils.duplex_capture import recognition_pcm
                    try:
                        pcm, first, end = await asyncio.to_thread(recognition_pcm, span, getattr(conn.vad, 'session', None))
                    except Exception as exc:
                        logger.bind(tag=TAG).warning('插话降噪失败，使用连续的原始上行: {}', type(exc).__name__)
                        pcm, first, end = span.pcm, span.first, span.end
                    if not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, 'audio_input_generation', 0):
                        return None, None
                    task = copy.copy(asr_audio_task)
                    task[:] = [pcm]
                    task.preview = task.prepared_audio = None
                    task.preview_bytes = 0
                    task.asr_first_sample, task.asr_end_sample = first, end
                    return await self.speech_to_text_wrapper(task, conn.session_id)
                from core.utils.incremental_asr import reuse_prepared_audio
                prepared = await reuse_prepared_audio(conn, asr_audio_task, combined_pcm_data, playback)
                if prepared is not None:
                    return prepared, None
                if preview:
                    logger.bind(tag=TAG).info("复用本轮稳定预识别，完整录音仍由最终端点确认")
                    return await self.finalize_preview(combined_pcm_data, preview, playback), None
                return await self.speech_to_text_wrapper(asr_audio_task, conn.session_id)

            with asr_timing.attempt(getattr(asr_audio_task, 'asr_timing', None), 'final',
                                    combined_pcm_data, getattr(asr_audio_task, 'asr_timing_end', None),
                                    queued_at=getattr(asr_audio_task, 'asr_dispatch_at', None),
                                    handler_started=handler_started) as work:
                scope = None
                if owner_required and registered_adult(conn) and verified_cloud:
                    def still_current():
                        return (current_recognition(conn, asr_audio_task)
                                and input_generation == getattr(conn, 'audio_input_generation', 0)
                                and (stopped is None or not stopped.is_set())
                                and owner is getattr(conn, 's31_owner_voiceprint', None)
                                and owner.revision == getattr(conn, 'device_credential_revision', None))
                    def cloud_receipt(status, metrics):
                        nonlocal verified_asr_status
                        verified_asr_status = status
                        measures = dict(metrics)
                        uploaded = measures.pop('streamAudioMs', None)
                        final_wait = measures.pop('streamFinalMs', None)
                        final_sample = measures.pop('streamEndSample', None)
                        diagnostic(conn, 'owner_stage', segment, 'ASR', status, measures)
                        connection = getattr(getattr(conn, 'diagnostics', None), 'connection_id', None)
                        if uploaded is not None and segment and connection:
                            from core.utils.s31_latency_receipts import record
                            receipt = {'uploadedBeforeEndpointMs': uploaded, 'finalWaitMs': final_wait}
                            vad_end = timing.get('vad_end_sample')
                            if type(final_sample) is int and type(vad_end) is int:
                                quiet = (final_sample - vad_end) & 0xffffffff
                                receipt.update(finalSample=final_sample, lastVadSample=vad_end)
                                if quiet <= 19200:
                                    receipt['finalTailMs'] = round(quiet / 16)
                                logger.bind(tag=TAG).info(
                                    'S31_ASR_TAIL_FINAL segment={} lastVadSample={} finalSample={} tailMs={} finalWaitMs={}',
                                    segment, vad_end, final_sample, receipt.get('finalTailMs'), final_wait)
                            record(connection, segment, int(time.time()*1000), 'asr_stream', receipt)
                        if isinstance(timing, dict):
                            timing['cloudMs'] = metrics['cloudMs']
                    now = time.monotonic()
                    if voiceprint_skipped:
                        # A valid ordinary capture gets a full cloud request window.
                        # Endpoint silence and mode lookup must not use up that window.
                        deadline = now + 3.0
                    else:
                        deadline = (now if timing.get('challengeMs') else timing.get('origin', now)) + 2.0
                    scope = segment, still_current, cloud_receipt, deadline
                    if (question_acknowledgement_enabled(conn) and owner_pause is None and getattr(asr_audio_task, 'review_mandarin_question', False)
                            and (continuation is None or continuation.accepted is True)
                            and isinstance(timing, dict) and time.monotonic()-timing.get('origin', 0) < 2.2):
                        # A local complete-utterance read can drive only the acknowledgement.
                        # The configured recognizer supplies the final transcript.
                        readback = getattr(asr_audio_task, 'streaming_readback', None)
                        if readback is None and reader:
                            readback = reader(review_pcm, playback)
                            asr_audio_task.streaming_readback = readback
                        if readback is not None:
                            from core.utils.s31_owner_voiceprint import acknowledge_local_question
                            cue_task = asyncio.create_task(acknowledge_local_question(
                                conn, timing, asr_audio_task, playback, readback, still_current))
                token = verified_cloud_request.set(scope)
                live = getattr(asr_audio_task, 'verified_live_capture', None)
                capture_token = verified_cloud_capture.set(
                    (live, profile_version) if live is not None and scope and voiceprint_skipped else None)
                try:
                    if conn.voiceprint_provider and wav_data:
                        voiceprint_task = conn.voiceprint_provider.identify_speaker(wav_data, conn.session_id)
                        asr_result, voiceprint_result = await asyncio.gather(
                            recognize(), voiceprint_task, return_exceptions=True)
                    else:
                        asr_result, voiceprint_result = await recognize(), None
                finally:
                    verified_cloud_capture.reset(capture_token)
                    verified_cloud_request.reset(token)

            if isinstance(asr_audio_task, AudioInputUtterance):
                asr_audio_task.s31_early_review_open = False
            if continuation is not None and not await continuation.ready(conn):
                return
            # 记录识别结果 - 检查是否为异常
            if isinstance(asr_result, Exception):
                logger.bind(tag=TAG).error(f"ASR识别失败: {asr_result}")
                raw_text = ""
            else:
                raw_text, audio_path = asr_result
                if audio_path and getattr(conn, "monitor_protected", False):
                    output_dir = os.path.realpath(getattr(self, "output_dir", "tmp"))
                    candidate = os.path.realpath(audio_path)
                    if os.path.commonpath([candidate, output_dir]) == output_dir and os.path.isfile(candidate):
                        os.remove(candidate)

            if (not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, "audio_input_generation", 0)
                    or (stopped is not None and stopped.is_set())):
                logger.bind(tag=TAG).debug("Discarded ASR from a previous capture boundary")
                return
            cloud_status = raw_text.get('_asrStatus') if isinstance(raw_text, dict) else None
            if scope and not scope[1]():
                return
            if owner_required and not voiceprint_skipped and not await owner.permits(profile_version):
                exit_reason = 'SUPERSEDED'
                return
            if cloud_status == 'SUPERSEDED':
                return
            from core.utils.s31_owner_turn import cold_greeting_overlap, matches_cold_greeting_echo
            if cloud_status in {'CLOUD_TIMEOUT','CLOUD_UNAVAILABLE'} and owner_required and registered_adult(conn):
                if cold_greeting_overlap(conn, asr_audio_task) is not None:
                    exit_reason = 'COLD_GREETING_ASR_UNAVAILABLE'
                    return
                exit_reason = cloud_status
                words_reported = True
                diagnostic(conn, 'owner_stage', segment, 'WORDS', 'REPEAT')
                diagnostic(conn, 'asr_fault', 'ASR_FAILED')
                logger.bind(tag=TAG).info('S31_INPUT_DECISION segment={} action=REPEAT reason={}',segment,cloud_status)
                from core.utils.s31_setup_screen import SetupScreen
                if not conn.client_is_speaking:
                    conn.s31_wake_capture_until = max(getattr(conn, 's31_wake_capture_until', 0.), time.monotonic() + 15)
                    window = getattr(asr_audio_task, 's31_listen_window', None)
                    if window is not None and window.current(conn) and not window.idle:
                        window.deadline = max(window.deadline, conn.s31_wake_capture_until)
                    hint = ('语音识别超时，请再说一次。' if cloud_status == 'CLOUD_TIMEOUT'
                            else '语音识别服务暂时不可用，请稍后再说一次。')
                    await SetupScreen(conn).present('语音识别',hint,4500)
                return
            from core.utils.speech_input import consume_direct_wake_repeat, correct_s31_address, s31_address_review_candidate
            acoustic_confirmation = False
            confirm_address = getattr(self, "confirm_s31_address", None)
            rival = s31_address_review_candidate(conn, raw_text, playback) if callable(confirm_address) else None
            if rival and getattr(asr_audio_task, "duplex_capture", None) is None:
                acoustic_confirmation = await confirm_address(combined_pcm_data, rival)
                if (not current_recognition(conn, asr_audio_task)
                        or input_generation != getattr(conn, "audio_input_generation", 0)
                        or (stopped is not None and stopped.is_set())):
                    return
                logger.bind(tag=TAG).info("S31 ambiguous address acoustic confirmation: {}", acoustic_confirmation)
            corrected = correct_s31_address(conn, raw_text, playback, acoustic_confirmation=acoustic_confirmation)
            if corrected is not raw_text:
                logger.bind(tag=TAG).info("S31 assistant address spelling corrected")
            raw_text = corrected
            if matches_cold_greeting_echo(conn, asr_audio_task, raw_text):
                exit_reason = 'COLD_GREETING_ECHO'
                logger.bind(tag=TAG).info('S31_COLD_GREETING_ECHO segment={} reason=COLD_GREETING_ECHO', segment)
                return
            from core.utils import s31_question_cue
            if s31_question_cue.matches_playback_echo(conn, timing, raw_text):
                return
            if owner_required and not s31_question_cue.supported(conn):
                from core.utils.s31_owner_voiceprint import question_cue_echo
                if question_cue_echo(conn, timing, raw_text):
                    return
            if standalone_profile_wake(conn, raw_text):
                words_reported = True
                duplicate = consume_direct_wake_repeat(conn, raw_text, playback)
                # A pure configured name is a control. It never creates an
                # input review, a question cue, a model turn, or a history entry.
                if (not duplicate and not wake_followup and owner_pause is None
                        and not playback.client_is_speaking
                        and not playback_echo(playback, raw_text)
                        and current_recognition(conn, asr_audio_task)
                        and input_generation == getattr(conn, 'audio_input_generation', 0)):
                    from core.utils.s31_stream_wake import offer_final_wake
                    await offer_final_wake(conn, getattr(asr_audio_task, 'asr_timing_end', None),
                                           first_voice=timing.get('vad_first_window_end'))
                logger.bind(tag=TAG).info('S31_WAKE_ONLY segment={} duplicate={}', segment,
                                          bool(duplicate or wake_followup))
                return
            if wake_followup or (owner_pause is not None and owner_pause.wake):
                from core.utils.speech_input import assistant_name
                content = raw_text.get('content', '') if isinstance(raw_text, dict) else raw_text
                name = getattr(conn, 'monitor_assistant_name', None) or assistant_name(conn)
                if isinstance(content, str) and name and content.startswith(name):
                    remainder = content[len(name):].lstrip('，,、。！!？?：: ')
                    raw_text = {**raw_text, 'content': remainder} if isinstance(raw_text, dict) else remainder
            if consume_direct_wake_repeat(conn, raw_text, playback):
                # The authenticated detect already performed this WAKE. Routing
                # it as AUDIO could claim the one-time spoken rest notice.
                return
            if scope and getattr(asr_audio_task, 'review_mandarin_question', False) and owner_pause is None:
                # Cloud punctuation or a corrected word can invalidate the local early review.
                # Give the authoritative, exact text a head start on the remaining routing work.
                from core.utils.early_input_review import start, owner_question
                from core.utils.speech_intents import complete_arithmetic, text_content
                words = text_content(raw_text)
                arithmetic = complete_arithmetic(words)
                previous = getattr(asr_audio_task, 'prepared_input_review', None)
                matches = previous is not None and previous.matches(words, allow_arithmetic=arithmetic)
                live = getattr(asr_audio_task, 'verified_live_capture', None)
                if previous is not None and previous is getattr(live, 'input_review', None):
                    logger.bind(tag=TAG).info('S31_STREAM_INPUT_REVIEW {}',
                                               'MATCHED' if matches else 'FINAL_RECHECK')
                    if not matches:
                        previous.discard()
                if ((arithmetic or owner_question(raw_text, playback, getattr(self, 'language', 'auto')))
                        and not matches):
                    asr_audio_task.prepared_input_review = start(
                        conn, words, allow_arithmetic=arithmetic,
                        deadline=first_answer_review_deadline(origin))
            diagnostic(conn, 'asr_mark', timing, 'asr_done')
            if work is not None:
                work.text_available(raw_text)
            barge_trace = (getattr(asr_audio_task, 'asr_timing', None)
                           if getattr(asr_audio_task, 'barge_probe_timeout', False) else None)
            if isinstance(raw_text, dict) and raw_text.get('_asrStatus') == 'BUSY':
                if barge_trace is not None:
                    barge_trace.event('BARGE_FINAL_DISPOSITION', action='RETRY', reason='ASR_BUSY')
                await self._notify_recognition_busy(conn, asr_audio_task, input_generation)
                return

            # A verified barge-in owns the reply captured with its PCM. Stop
            # that reply before optional trace I/O or a busy business router;
            # ordinary policy/learning/feed work still uses the original full
            # transcript and its existing authorization checks afterwards.
            early_playback_pause = False
            verified_playback_input = False
            from core.utils.playback_recognition import (
                confirmed_playback_request, pause_captured_playback, owns_playback_boundary,
                s31_playback_proof,
            )
            from core.utils.speech_decision import decide_input
            if owner_pause is not None:
                from core.utils.speech_intents import text_content
                text = text_content(raw_text)
                if (not text or not text.strip() or playback_backchannel(playback, raw_text)
                        or recognition_issue(raw_text, getattr(self, 'language', 'auto'))
                        or playback_echo(playback, raw_text)
                        or not await owner_interruption.accept(conn, owner_pause)):
                    return
                early_playback_pause = bool(owner_pause.sentence)
                verified_playback_input = True
                if early_playback_pause:
                    conn.logger.bind(tag=TAG).info('S31_DUPLEX_HANDOFF ticket={} prior={} segment={}',
                                                  owner_pause.ticket, owner_pause.sentence, segment)
            elif (getattr(playback, 'interruption_mode', None) == 'asr'
                    and getattr(playback, 'client_is_speaking', False)
                    and getattr(playback, 'sentence_id', None)):
                early_decision = decide_input(raw_text, playback, getattr(self, 'language', 'auto'))
                explicit_pause = explicit_stop(raw_text)
                verified_request = (getattr(conn, 'client_listen_mode', 'auto') != 'manual'
                                    and confirmed_playback_request(raw_text, playback))
                proof = explicit_pause or verified_request
                if getattr(conn, 's31_quality_session', False):
                    span = getattr(asr_audio_task, 'duplex_capture', None)
                    proof = s31_playback_proof(raw_text, playback,
                        board_confirmed=type(getattr(span, 'device_onset', None)) is int)
                    if early_decision.action != 'ACCEPT' or not proof:
                        # No unconfirmed overlapped PCM reaches a path which
                        # can abort, write device settings or create a turn.
                        logger.bind(tag=TAG).info('S31_PLAYBACK_INPUT_IGNORED reason={}',
                            early_decision.reason if early_decision.action != 'ACCEPT' else 'UNCONFIRMED')
                        return
                    verified_playback_input = True
                if early_decision.action == 'ACCEPT' and proof:
                    if not await pause_captured_playback(conn, playback):
                        return
                    if (not current_recognition(conn, asr_audio_task)
                            or input_generation != getattr(conn, 'audio_input_generation', 0)
                            or (stopped is not None and stopped.is_set())):
                        return
                    early_playback_pause = True
                    logger.bind(tag=TAG).info('ASR playback preemption: kind={}; stopRequested=True',
                        'EXPLICIT_STOP' if explicit_pause else 'VERIFIED_REQUEST')

            if isinstance(raw_text, dict) and '_playbackAcousticDiagnostic' in raw_text:
                raw_text = dict(raw_text)
                review = raw_text.pop('_playbackAcousticDiagnostic')
                await trace_recognition(raw_text.get('content', ''), 'PLAYBACK_ACOUSTIC',
                    {'playbackAcoustic': review, 'capturePlayback': playback.client_is_speaking})
                if (not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, 'audio_input_generation', 0)
                        or (stopped is not None and stopped.is_set())):
                    return
            if isinstance(raw_text, dict) and raw_text.pop('_playbackEchoConfirmed', False):
                if barge_trace is not None:
                    barge_trace.event('BARGE_FINAL_DISPOSITION', action='IGNORE', reason='ACOUSTIC_ECHO')
                await trace_recognition(raw_text.get('content', ''), 'IGNORED_ACOUSTIC_ECHO',
                    {'capturePlayback': playback.client_is_speaking, 'captureWindow': capture_window,
                     'asrDecision': {'action': 'IGNORE', 'reason': 'ACOUSTIC_ECHO'}})
                return
            if isinstance(raw_text, dict) and raw_text.pop('_playbackUncertain', False):
                retry = raw_text.pop('_playbackPauseRequested', False)
                if barge_trace is not None:
                    barge_trace.event('BARGE_FINAL_DISPOSITION', action='REPEAT' if retry else 'IGNORE',
                                      reason='ACOUSTIC_DISAGREEMENT')
                if not retry:
                    await trace_recognition(raw_text.get('content', ''), 'IGNORED_UNCERTAIN_PLAYBACK',
                        {'capturePlayback': playback.client_is_speaking,
                         'captureWindow': capture_window,
                         'asrDecision': {'action': 'IGNORE', 'reason': 'ACOUSTIC_DISAGREEMENT'}})
                    return
                from core.utils.playback_recognition import pause_captured_playback
                await trace_recognition(raw_text.get('content', ''), 'ASR_DECISION',
                    {'capturePlayback': playback.client_is_speaking, 'captureWindow': capture_window,
                     'asrDecision': {'action': 'REPEAT', 'reason': 'ACOUSTIC_DISAGREEMENT'}})
                if not await pause_captured_playback(conn, playback):
                    return
                from core.handle.sendAudioHandle import send_display_message
                await send_display_message(conn, '刚才没听清，请再说一次')
                return

            # Only the operator-armed local trace receives optional decoder diagnostics.
            # Never send them to history, learning records, the model or general logs.
            if isinstance(raw_text, dict) and '_learningAcousticDiagnostic' in raw_text:
                raw_text = dict(raw_text)
                review = raw_text.pop('_learningAcousticDiagnostic')
                await trace_recognition(review.get('primary', ''), 'LEARNING_ACOUSTIC',
                    {'learningAcoustic': review, 'inputText': raw_text.get('content', ''),
                     'capturePlayback': playback.client_is_speaking})
                if (not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, 'audio_input_generation', 0)
                        or (stopped is not None and stopped.is_set())):
                    return
            if isinstance(raw_text, dict) and '_englishLookupDiagnostic' in raw_text:
                raw_text = dict(raw_text)
                english_diagnostic = raw_text.pop('_englishLookupDiagnostic')
                await trace_recognition(raw_text.get('content', ''), 'ENGLISH_ACOUSTIC',
                    {'englishAcoustic': english_diagnostic, 'capturePlayback': playback.client_is_speaking})
                if (not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, 'audio_input_generation', 0)
                        or (stopped is not None and stopped.is_set())):
                    return

            if isinstance(voiceprint_result, Exception):
                logger.bind(tag=TAG).error(f"声纹识别失败: {voiceprint_result}")
                speaker_name = ""
            else:
                speaker_name = voiceprint_result

            control = playback_control_from_mixed_echo(playback, raw_text)
            if control:
                raw_text = {**raw_text, "content": control} if isinstance(raw_text, dict) else control
                logger.bind(tag=TAG).info("分离当前播报回声与停止/待机指令，不将回声作为用户表达")
            issue = recognition_issue(raw_text, getattr(self, "language", "auto"))
            from core.utils.speech_decision import decide_input, InputDecision
            decision = decide_input(raw_text, playback, getattr(self, 'language', 'auto'))
            from core.utils.speech_input import stale_native_listening_fragment
            if decision.action == 'ACCEPT' and stale_native_listening_fragment(conn, raw_text, playback):
                decision = InputDecision('IGNORE', 'PREVIOUS_LISTENING_FRAGMENT')
            dispute = raw_text.get('_s31MandarinDispute') if isinstance(raw_text, dict) else None
            if decision.action == 'ACCEPT' and dispute is not None:
                decision = InputDecision('REPEAT', 'MANDARIN_WORD_CONFLICT')
            if owner_required:
                words_reported = True
                event = raw_text.get('event') if isinstance(raw_text, dict) else None
                acoustic = event if event in ('Speech', 'Speech_Noise', 'Sneeze', 'Cough', 'Breath',
                                               'Laughter', 'Applause', 'Cry', 'BGM') else 'UNSPECIFIED'
                diagnostic(conn, 'owner_stage', segment, 'WORDS',
                           'NON_SPEECH' if decision.reason == 'NON_SPEECH' else decision.action)
                logger.bind(tag=TAG).info('S31_INPUT_DECISION segment={} action={} reason={} acoustic={}',
                                          segment, decision.action, decision.reason, acoustic)
            if (owner_required and question_acknowledgement_enabled(conn) and decision.action == 'ACCEPT' and owner_pause is None
                    and getattr(asr_audio_task,'review_mandarin_question',False) and current_recognition(conn, asr_audio_task)):
                from core.utils.early_input_review import owner_question
                from core.utils.speech_intents import complete_arithmetic, text_content
                from core.utils.s31_owner_voiceprint import acknowledge_question
                if (complete_arithmetic(text_content(raw_text)) or
                        owner_question(raw_text, playback, getattr(self, 'language', 'auto'))):
                    await acknowledge_question(conn, timing, asr_audio_task)
            if (owner_required and decision.action=='ACCEPT' and getattr(conn,'s31_quality_session',False)
                    and getattr(asr_audio_task,'prepared_input_review',None) is None
                    and getattr(asr_audio_task,'review_mandarin_question',False)):
                from core.utils.early_input_review import start, owner_question
                from core.utils.speech_intents import complete_arithmetic, text_content
                words=text_content(raw_text)
                arithmetic=complete_arithmetic(words)
                if arithmetic or owner_question(raw_text,playback,getattr(self,'language','auto')):
                    asr_audio_task.prepared_input_review = start(
                        conn, words, allow_arithmetic=arithmetic,
                        deadline=first_answer_review_deadline(origin if not (timing or {}).get('challengeMs') else None))
            observed = raw_text.get('content', '') if isinstance(raw_text, dict) else raw_text
            await trace_recognition(observed,
                ('IGNORED_' + decision.reason if decision.action == 'IGNORE' else 'ASR_DECISION'),
                {'capturePlayback': playback.client_is_speaking,
                 'captureSentenceId': playback.sentence_id,
                 'captureWindow': capture_window,
                 'asrDecision': {'action': decision.action, 'reason': decision.reason}})
            # Diagnostics yield to disk. A completed old inference may not
            # pause a newer sentence or consume its hardware-value question.
            if (not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, 'audio_input_generation', 0)
                    or (stopped is not None and stopped.is_set())):
                return
            if decision.action != 'ACCEPT' and barge_trace is not None:
                barge_trace.event('BARGE_FINAL_DISPOSITION', action=decision.action, reason=decision.reason)
            if decision.action == 'IGNORE':
                if (decision.reason == 'NON_SPEECH' and verified_asr_status == 'OK'
                        and not playback.client_is_speaking):
                    from core.utils.s31_owner_turn import offer_repeat
                    if offer_repeat(conn, asr_audio_task):
                        diagnostic(conn, 'asr_fault', 'ASR_EMPTY')
                return
            if decision.action == 'REPEAT':
                if (decision.reason == 'LANGUAGE_MISMATCH' and not owner_required
                        and not playback.client_is_speaking):
                    from core.utils.s31_dialogue_ui import ask_to_repeat
                    if await ask_to_repeat(conn, timing, input_generation):
                        display_routed = True
                        return
                from core.utils.playback_recognition import pause_captured_playback
                if playback.client_is_speaking and not await pause_captured_playback(conn, playback):
                    return
                from core.handle.sendAudioHandle import send_display_message
                if decision.reason == 'MANDARIN_WORD_CONFLICT':
                    from core.utils.s31_mandarin_review import clarification_notice
                    hint = clarification_notice(conn, dispute)
                elif decision.reason == 'DICTIONARY_TARGET_UNCLEAR':
                    hint = '没听清要查的字词，请再说一次。例如：查汉字，明天的明。'
                elif decision.reason == 'LEARNING_CONTROL_UNCLEAR':
                    from core.utils.learning_command_review import review_scope
                    query = getattr(playback, 'dictionary_query', '')
                    if review_scope(observed,playback)=='retell':
                        hint='刚才没听清。可以用「我的复述是」开头，再讲你记得的故事内容。'
                    elif review_scope(observed,playback)=='story':
                        hint='刚才没听清。可以说：请给我讲一个互动故事。'
                    elif getattr(playback,'learning_kind','')=='lesson' and not query:
                        hint='刚才没听清课程指令，请再说一次。可以说继续上课，或讲简单一点。'
                    else:
                        hint = ('刚才没听清。可以说：听拼写，或听拼读。'
                                if query.isascii() and query.isalpha()
                                else '刚才没听清。可以说：听这个字的读音。')
                else:
                    hint = ('请再说一个零到一百之间的数值' if decision.reason == 'SETTING_VALUE_UNCLEAR'
                            else '可以再说一遍完整的问题吗？' if owner_required
                            else '刚才没听清，请再说一次')
                if (decision.reason in {'DICTIONARY_TARGET_UNCLEAR', 'LEARNING_CONTROL_UNCLEAR', 'LEARNING_LANGUAGE_UNCLEAR'}
                        or getattr(playback, 'dictionary_query', '') or getattr(playback, 'lesson_language', '')):
                    from core.handle.recognitionHint import show_learning_hint
                    await show_learning_hint(conn, hint)
                else:
                    await send_display_message(conn, hint)
                return
            if playback.client_is_speaking and explicit_stop(raw_text):
                # A reversible, fully decoded pause needs no model or remote
                # policy round-trip. It must still show the recognized words,
                # and must never become a child's psychological observation.
                from core.utils.playback_recognition import pause_captured_playback
                if ((early_playback_pause and not owns_playback_boundary(conn, playback))
                        or (not early_playback_pause and not await pause_captured_playback(conn, playback))):
                    return
                from core.handle.sendAudioHandle import send_display_message
                diagnostic(conn, 'accept_asr', timing)
                diagnostic(conn, 'mark', 'device_reply')
                text = raw_text.get('content', '') if isinstance(raw_text, dict) else str(raw_text)
                await send_display_message(conn, text)
                diagnostic(conn, 'finish', 'NO_AUDIO')
                return
            if playback_pause_candidate(playback, raw_text):
                # Only stop the reply that was audible when this audio began.
                # A newer reply must not be canceled by a late old ASR result.
                from core.utils.playback_recognition import pause_captured_playback
                if ((early_playback_pause and not owns_playback_boundary(conn, playback))
                        or (not early_playback_pause and not await pause_captured_playback(conn, playback))):
                    return
                from core.handle.sendAudioHandle import send_display_message
                await send_display_message(conn, "暂停播报，正在聆听")
                logger.bind(tag=TAG).info("播报期间短句进入暂停容错；不改写原文，不调用模型或硬件，不生成观察记录")
                return
            if issue == "LANGUAGE_MISMATCH":
                if getattr(conn, "interruption_mode", "vad") == "asr" and conn.client_is_speaking:
                    return
                diagnostic(conn, "asr_fault", "ASR_EMPTY")
                notice = "刚才那句没听清，可以再说一次吗？"
                if getattr(conn, 'read_config_from_api', False) or getattr(conn, 'monitor_protected', False):
                    from core.handle.sendAudioHandle import send_display_message
                    await send_display_message(conn, notice)
                else:
                    await submit_recognized_turn(conn, "", startToChat, {"protected": True, "record": False,
                        "controlReply": True, "forcedReply": notice}, timing, input_generation=input_generation)
                return

            # 判断 ASR 结果类型
            if isinstance(raw_text, dict):
                # FunASR 返回的 dict 格式
                if speaker_name:
                    raw_text["speaker"] = speaker_name

                # 记录识别结果
                if raw_text.get("language"):
                    logger.bind(tag=TAG).info(f"识别语言: {raw_text['language']}")
                if raw_text.get("emotion"):
                    logger.bind(tag=TAG).debug("识别结果含语音标签")
                if raw_text.get("content"):
                    logger.bind(tag=TAG).info(f"识别文本长度: {len(raw_text['content'])}")
                if speaker_name:
                    logger.bind(tag=TAG).info("已识别说话人")

                # 转换为 JSON 字符串用于下游
                enhanced_text = json.dumps(raw_text, ensure_ascii=False)
                content_for_length_check = raw_text.get("content", "")
            else:
                # 其他 ASR 返回的纯文本
                if raw_text:
                    logger.bind(tag=TAG).info(f"识别文本长度: {len(raw_text)}")
                if speaker_name:
                    logger.bind(tag=TAG).info("已识别说话人")

                # 构建包含说话人信息的JSON字符串
                enhanced_text = self._build_enhanced_text(raw_text, speaker_name)
                content_for_length_check = raw_text

            # 性能监控
            total_time = time.monotonic() - total_start_time
            logger.bind(tag=TAG).debug(f"总处理耗时: {total_time:.3f}s")

            # 检查文本长度
            text_len, _ = remove_punctuation_and_length(content_for_length_check)
            self.stop_ws_connection()

            if text_len > 0:
                if not current_recognition(conn, asr_audio_task):
                    return
                # Optional diagnostics may have yielded while a newer response
                # took ownership. A paused old request must not flow back into
                # that newer response's business queue.
                if early_playback_pause and not owns_playback_boundary(conn, playback):
                    return
                from functools import partial
                ticket = getattr(asr_audio_task, 'input_review', None)
                if ticket is None:
                    prepared = getattr(asr_audio_task, 'prepared_input_review', None)
                    if prepared is not None:
                        from core.utils.speech_intents import text_content
                        if prepared.text == text_content(raw_text) and prepared.current():
                            ticket = prepared
                if ticket is None and getattr(conn, 's31_quality_session', False):
                    from core.utils.incremental_asr import complete_question, ordinary_capture
                    from core.utils.speech_intents import text_content, complete_arithmetic
                    recognized = text_content(raw_text)
                    arithmetic = complete_arithmetic(recognized)
                    from core.utils.early_input_review import owner_question
                    if (ordinary_capture(conn, playback)
                            and (arithmetic or (owner_question(raw_text, playback, getattr(self, 'language', 'auto'))
                                 if owner_required else complete_question(raw_text, playback,
                                 getattr(self, 'language', 'auto'), review_quantity=True)))):
                        from core.utils.early_input_review import start
                        ticket = start(conn, recognized, allow_arithmetic=arithmetic,
                                       deadline=first_answer_review_deadline(
                                           origin if not (timing or {}).get('challengeMs') else None))
                options = {'input_review': ticket} if ticket else {}
                if owner_required:
                    # The Manager validates the signed anonymous turn against its
                    # current revision before it can generate or deliver a reply.
                    if not voiceprint_skipped and not await owner.permits(profile_version):
                        exit_reason = 'SUPERSEDED'
                        return
                    options['voiceprint_owner'] = not voiceprint_skipped
                    if registered_adult(conn):
                        from uuid import uuid4
                        options['voice_turn'] = VoiceTurn(segment or uuid4().hex, owner.speaker_id, owner.revision,
                                                         input_generation, profile_version, not voiceprint_skipped)
                if verified_playback_input:
                    options['playback_verified'] = True
                route = partial(startToChat, capture=playback, voice_final=True, **options)
                submitted = await submit_recognized_turn(conn, enhanced_text, route, timing=timing,
                                                         input_generation=input_generation)
                display_routed = submitted
                live = getattr(asr_audio_task, 'verified_live_capture', None)
                # After routing, closing the ASR transport must not cancel
                # the exact-text review now owned by that same question.
                if submitted and live is not None and live.hand_off_review(ticket):
                    logger.bind(tag=TAG).info('S31_STREAM_INPUT_REVIEW HANDED_OFF')
                if not submitted:
                    exit_reason = 'UNROUTED'
                if (submitted and owner_required and current_recognition(conn, asr_audio_task)
                        and input_generation == getattr(conn, 'audio_input_generation', 0)):
                    if wake_followup and owner_interruption.wake_followup(conn) == wake_followup:
                        owner_interruption.finish_wake_followup(conn)
                if barge_trace is not None:
                    barge_trace.event('BARGE_FINAL_DISPOSITION', action='ROUTING_QUEUED' if submitted else 'RETRY',
                                      reason='FINAL_INPUT' if submitted else 'ROUTING_REJECTED')
                if submitted:
                    proof = getattr(conn, 's31_playback_proof', None)
                    if proof is not None:
                        proof.transcript(content_for_length_check, timing, playback)
                    if not voiceprint_skipped:
                        enqueue_asr_report(conn, enhanced_text, asr_audio_task.copy())
            else:
                diagnostic(conn, "asr_fault", "ASR_EMPTY")
        except asyncio.CancelledError:
            exit_reason = 'SUPERSEDED'
            raise
        except Exception as e:
            exit_reason = 'ROUTE_ERROR'
            logger.bind(tag=TAG).error(f"处理语音停止失败: {e}")
            diagnostic(conn, "asr_fault", "ASR_FAILED")
            import traceback

            logger.bind(tag=TAG).debug(f"异常详情: {traceback.format_exc()}")
        finally:
            live = getattr(asr_audio_task, 'verified_live_capture', None)
            if live is not None:
                live.cancel()
            if cue_task is not None and not cue_task.done():
                cue_task.cancel()
            if owner_required and not display_routed:
                if not current_recognition(conn, asr_audio_task) or input_generation != getattr(conn, 'audio_input_generation', 0):
                    exit_reason = 'SUPERSEDED'
                elif exit_reason is None and (not voice_reported or admitted and not words_reported):
                    exit_reason = 'UNROUTED'
                if exit_reason:
                    capture_exit(conn, asr_audio_task, exit_reason)
            if not display_routed:
                end_unrouted_recognition(conn, display_turn)
            if owner_pause is not None and owner_pause.valid(conn):
                from websockets.exceptions import ConnectionClosed
                try:
                    await owner_interruption.resume(conn, owner_pause)
                except (ConnectionClosed, OSError, RuntimeError):
                    pass

    async def _notify_recognition_busy(self, conn, utterance, input_generation):
        from core.handle.sendAudioHandle import send_display_message, send_tts_message
        from core.providers.tts.dto.dto import TTSMessageDTO, SentenceType, ContentType
        import uuid

        text = '识别服务暂时忙，请再说一遍。'
        diagnostic(conn, 'asr_fault', 'ASR_FAILED')
        previous_sentence = getattr(conn, 'sentence_id', None)
        await send_display_message(conn, text)
        if getattr(conn, 'read_config_from_api', False) or getattr(conn, 'monitor_protected', False):
            return
        stopped = getattr(conn, 'stop_event', None)
        if (not current_recognition(conn, utterance)
                or input_generation != getattr(conn, 'audio_input_generation', 0)
                or (stopped is not None and stopped.is_set())
                or getattr(conn, 'client_is_speaking', False)
                or getattr(conn, 'client_abort', False)
                or getattr(conn, 'sentence_id', None) != previous_sentence
                or getattr(conn, 'tts', None) is None):
            return
        now = time.monotonic()
        if now - getattr(conn, 'last_asr_busy_notice_at', float('-inf')) < 10:
            return
        conn.last_asr_busy_notice_at = now
        sentence = uuid.uuid4().hex
        conn.sentence_id = sentence
        conn.client_is_speaking = True
        # This is a fixed retry notice, never a fabricated user transcript or
        # another model request. Do not replace a reply already in progress.
        diagnostic(conn, 'begin', 'TEXT')
        diagnostic(conn, 'mark', 'fallback_reply', sentence)
        queued = False
        try:
            await send_tts_message(conn, 'start', sentence_id=sentence)
            if (not current_recognition(conn, utterance)
                    or input_generation != getattr(conn, 'audio_input_generation', 0)
                    or conn.sentence_id != sentence or getattr(conn, 'client_abort', False)
                    or (stopped is not None and stopped.is_set())):
                return
            conn.tts.tts_text_queue.put(TTSMessageDTO(sentence, SentenceType.FIRST, ContentType.ACTION))
            conn.tts.tts_text_queue.put(TTSMessageDTO(sentence, SentenceType.MIDDLE, ContentType.TEXT, text))
            conn.tts.tts_text_queue.put(TTSMessageDTO(sentence, SentenceType.LAST, ContentType.ACTION))
            queued = True
        finally:
            if not queued and conn.sentence_id == sentence:
                conn.client_is_speaking = False
                diagnostic(conn, 'finish', 'INTERRUPTED', sentence)
                if not (stopped is not None and stopped.is_set()):
                    await send_tts_message(conn, 'stop', sentence_id=sentence)

    def _build_enhanced_text(self, text: str, speaker_name: Optional[str]) -> str:
        """构建包含说话人信息的文本（仅用于纯文本ASR）"""
        if speaker_name and speaker_name.strip():
            return json.dumps(
                {"speaker": speaker_name, "content": text}, ensure_ascii=False
            )
        else:
            return text

    def _pcm_to_wav(self, pcm_data: bytes) -> bytes:
        """将PCM数据转换为WAV格式"""
        if len(pcm_data) == 0:
            logger.bind(tag=TAG).warning("PCM数据为空，无法转换WAV")
            return b""

        # 确保数据长度是偶数（16位音频）
        if len(pcm_data) % 2 != 0:
            pcm_data = pcm_data[:-1]

        # 创建WAV文件头
        wav_buffer = io.BytesIO()
        try:
            with wave.open(wav_buffer, "wb") as wav_file:
                wav_file.setnchannels(1)  # 单声道
                wav_file.setsampwidth(2)  # 16位
                wav_file.setframerate(16000)  # 16kHz采样率
                wav_file.writeframes(pcm_data)

            wav_buffer.seek(0)
            wav_data = wav_buffer.read()

            return wav_data
        except Exception as e:
            logger.bind(tag=TAG).error(f"WAV转换失败: {e}")
            return b""

    def stop_ws_connection(self):
        pass

    async def close(self):
        pass

    class AudioArtifacts(NamedTuple):
        pcm_frames: List[bytes]
        """PCM音频帧列表"""
        pcm_bytes: bytes
        """合并后的PCM音频字节数据"""
        file_path: Optional[str]
        """WAV文件路径"""
        temp_path: Optional[str]
        """临时WAV文件路径"""

    def get_current_artifacts(self) -> Optional["ASRProviderBase.AudioArtifacts"]:
        return self._current_artifacts

    def requires_file(self) -> bool:
        """是否需要文件输入"""
        return False

    def prefers_temp_file(self) -> bool:
        """是否优先使用临时文件"""
        return False

    def build_temp_file(self, pcm_bytes: bytes) -> Optional[str]:
        try:
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_file:
                temp_path = temp_file.name
            with wave.open(temp_path, "wb") as wav_file:
                wav_file.setnchannels(1)
                wav_file.setsampwidth(2)
                wav_file.setframerate(16000)
                wav_file.writeframes(pcm_bytes)
            return temp_path
        except Exception as e:
            logger.bind(tag=TAG).error(f"临时音频文件生成失败: {e}")
            return None

    def save_audio_to_file(self, pcm_data: List[bytes], session_id: str) -> str:
        """PCM数据保存为WAV文件"""
        module_name = __name__.split(".")[-1]
        file_name = f"asr_{module_name}_{session_id}_{uuid.uuid4()}.wav"
        file_path = os.path.join(self.output_dir, file_name)

        with wave.open(file_path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)  # 2 bytes = 16-bit
            wf.setframerate(16000)
            wf.writeframes(b"".join(pcm_data))

        return file_path

    async def speech_to_text_wrapper(
        self, pcm_data: List[bytes], session_id: str
    ) -> Tuple[Optional[str], Optional[str]]:
        file_path = None
        temp_path = None
        try:
            combined_pcm_data = b"".join(pcm_data)

            needs_temp = self.requires_file() and self.prefers_temp_file()
            needs_saved = ((hasattr(self, "delete_audio_file") and not self.delete_audio_file)
                           or (self.requires_file() and not needs_temp))
            if verified_cloud_request.get() is not None and not self.requires_file():
                needs_saved = False
            # Memory-only recognizers do not write a WAV. An unrelated full
            # output volume must not discard their complete in-memory input.
            # File-backed providers still check the volumes they actually use.
            directories = ([tempfile.gettempdir()] if needs_temp else [])
            if needs_saved:
                directories.append(self.output_dir)
            for directory in set(directories):
                if shutil.disk_usage(directory).free < len(combined_pcm_data) * 2:
                    raise OSError("磁盘空间不足")

            if needs_temp:
                temp_path = self.build_temp_file(combined_pcm_data)

            if needs_saved:
                file_path = self.save_audio_to_file(pcm_data, session_id)

            if len(combined_pcm_data) == 0:
                artifacts = None
            else:
                artifacts = ASRProviderBase.AudioArtifacts(
                    pcm_frames=pcm_data,
                    pcm_bytes=combined_pcm_data,
                    file_path=file_path,
                    temp_path=temp_path,
                )

            text, _ = await self.speech_to_text(
                pcm_data, session_id, artifacts
            )
            return text, file_path
        except OSError as e:
            logger.bind(tag=TAG).error(f"文件操作错误: {e}")
            return None, None
        except Exception as e:
            logger.bind(tag=TAG).error(f"语音识别失败: {e}")
            return None, None
        finally:
            try:
                if temp_path and os.path.exists(temp_path):
                    os.unlink(temp_path)
                if (
                    hasattr(self, "delete_audio_file")
                    and self.delete_audio_file
                    and file_path
                    and os.path.exists(file_path)
                ):
                    os.remove(file_path)
            except Exception as e:
                logger.bind(tag=TAG).error(f"文件清理失败: {e}")

    @abstractmethod
    async def speech_to_text(
        self,
        opus_data: List[bytes],
        session_id: str,
        artifacts: Optional[AudioArtifacts] = None,
    ) -> Tuple[Optional[str], Optional[str]]:
        """将语音数据转换为文本

        :param opus_data: 输入的Opus音频数据
        :param session_id: 会话ID
        :param artifacts: 音频工件，包含PCM数据、文件路径等
        :return: 识别结果文本和文件路径（如果有）
        """
        pass
