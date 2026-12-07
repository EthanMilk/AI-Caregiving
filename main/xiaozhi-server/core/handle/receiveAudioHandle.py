from core.utils.s31_device_scope import S31_DEVICE_MAC
import time
import uuid
import json
import asyncio
from dataclasses import replace
from core.utils.device_diagnostics import diagnostic
from core.utils.audio_input import (AudioInputFrame, consume_resync, preroll_playback_reference,
                                    dialogue_input_current, enter_standby, schedule_standby_close)
from core.utils.turn_dispatcher import submit_monitor_turn
from core.utils.speech_input import PlaybackSnapshot, extend_capture_playback
from core.utils.s31_owner_voiceprint import requires_owner_voice
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.connection import ConnectionHandler
from core.utils.util import audio_to_data
from core.handle.abortHandle import handleAbortMessage
from core.handle.intentHandler import handle_user_intent
from core.utils.output_counter import check_device_output_limit
from core.handle.sendAudioHandle import send_stt_message, SentenceType
from core.handle.monitorHandle import prepare_monitor_turn, chat_with_monitor
from core.handle.educationHandle import prepare_education_turn, learning_acknowledgement
from core.utils.learning_intents import reading_intent

TAG = __name__


async def handleAudioMessage(conn: "ConnectionHandler", pcm_frame):
    task = asyncio.current_task()
    conn.audio_processing_task = task
    try:
        await _handle_audio_message(conn, pcm_frame)
    finally:
        if getattr(conn, 'audio_processing_task', None) is task:
            conn.audio_processing_task = None


async def _handle_audio_message(conn: "ConnectionHandler", pcm_frame):
    input_frame = pcm_frame if isinstance(pcm_frame, AudioInputFrame) else None
    generation = input_frame.generation if input_frame is not None else None
    if not dialogue_input_current(conn, generation):
        return
    owner_required = requires_owner_voice(conn)
    if input_frame is not None and getattr(conn,'s31_question_challenge',None) is not None:
        from core.utils.s31_question_challenge import capture_frame
        if capture_frame(conn,input_frame):
            return
    if input_frame is not None and (
            getattr(conn, 's31_supplement_capture', None) is not None
            or getattr(conn, 's31_owner_supplement_request', None) is not None):
        from core.utils.s31_owner_supplement import capture_requested_supplement
        if capture_requested_supplement(conn, input_frame):
            return
    if input_frame is not None:
        if input_frame.after_playback_gap:
            # Playback gates can deliberately omit a run of indexed PCM without
            # changing the device clock. Never crop the new buffer with its old onset.
            conn.reset_audio_states()
            conn.duplex_microphone = None
            conn.asr_preroll_playback = None
        conn.processed_capture_sample_end = pcm_frame.sample_end
        pcm_frame = pcm_frame.pcm
    # 当前片段是否有人说话
    have_voice = conn.vad.is_vad(conn, pcm_frame)
    if input_frame is not None and input_frame.sample_end is not None:
        from core.utils.asr_timing import observe_input_frame
        observe_input_frame(conn, input_frame, have_voice)
    if have_voice and isinstance(getattr(conn, 'audio_input_stats', None), dict):
        conn.audio_input_stats['voiceFrames'] += 1
    if consume_resync(conn, pcm_frame, have_voice):
        await suspend_unrecoverable_capture(conn)
        if getattr(conn, 'audio_input_retry_notice', False):
            conn.audio_input_retry_notice = False
            if not owner_required:
                from core.handle.sendAudioHandle import send_display_message
                await send_display_message(conn, '刚才没听完整，请再说一遍')
        return
    if (getattr(conn, 'audio_input_retry_notice', False) and not have_voice
            and not getattr(conn, 'client_is_speaking', False)):
        conn.audio_input_retry_notice = False
        if not owner_required:
            from core.handle.sendAudioHandle import send_display_message
            await send_display_message(conn, '刚才没处理完整，请再说一遍')
    # Use the wake event time, even if the first audio frame arrives later.
    if time.monotonic() < getattr(conn, "wake_guard_until", 0):
        return
    if (input_frame is not None and input_frame.sample_end is not None
            and getattr(conn, 'voice_frame_ms', 60) == 20
            and str(getattr(conn, 'device_id', '')).lower() == S31_DEVICE_MAC
            and conn.client_listen_mode == 'realtime'
            and getattr(conn, 'interruption_mode', None) == 'asr'):
        from core.utils.duplex_capture import IndexedMicrophone
        microphone = getattr(conn, 'duplex_microphone', None)
        if microphone is None or microphone.generation != input_frame.generation:
            microphone = conn.duplex_microphone = IndexedMicrophone(input_frame.generation)
        if not microphone.add(input_frame.sample_end, pcm_frame):
            from core.utils.audio_input import resync_capture
            resync_capture(conn)
            return
    retained_playback = preroll_playback_reference(conn, input_frame)
    if have_voice:
        if input_frame is not None and owner_required:
            from core.utils.s31_owner_turn import observe_voice
            observe_voice(conn, input_frame)
        if (input_frame is not None and input_frame.playback is not None
                and getattr(conn, 'asr_playback_snapshot', None) is None):
            snapshot = input_frame.playback
            if (retained_playback is not None and isinstance(snapshot, PlaybackSnapshot)
                    and not snapshot.client_is_speaking):
                snapshot = replace(snapshot, preroll_playback_reference=retained_playback)
            conn.asr_playback_snapshot = snapshot
        diagnostic(conn, "voice")
        if not conn.client_is_speaking:
            llm = getattr(conn, "llm", None)
            warm = (getattr(llm, "prewarm_voice", None) if getattr(conn, 's31_quality_session', False)
                    else None) or getattr(llm, "prewarm_http", None)
            if warm:
                warm()
            if input_frame is not None and input_frame.sample_end is not None:
                from core.utils.fast_stop import capture_epoch
                tts = getattr(conn, "tts", None)
                preconnect = (getattr(tts, "prewarm_reviewed_reply", None)
                              if getattr(conn, 's31_quality_session', False) else None)
                # A single attempt per utterance can prepare a voice-only session
                # during speech. Do not spawn a task for every microphone packet.
                epoch = capture_epoch(conn)
                if preconnect and getattr(conn, 's31_warmed_reply_epoch', None) != epoch:
                    conn.s31_warmed_reply_epoch = epoch
                    preconnect()
                preconnect = getattr(tts, "preconnect_http", None) if not preconnect else None
                if preconnect:
                    preconnect()
    if input_frame is not None and getattr(conn, 'asr_playback_snapshot', None) is not None:
        conn.asr_playback_snapshot = extend_capture_playback(conn.asr_playback_snapshot, input_frame.playback)
    if not owner_required and getattr(conn, 'duplex_speech', None) is not None:
        from core.utils.direct_interruption import consider_interruption
        if await consider_interruption(conn, input_frame, pcm_frame, have_voice):
            have_voice = True
        else:
            state = getattr(conn, 'duplex_speech', None)
            if state and state.urgent_snapshot is not None and not state.triggered:
                # VAD and the ring above retain every frame until the marked
                # position. Recognition starts once from its full ADC prefix.
                if getattr(conn, 'playback_abort_boundary', None) == (state.sentence, conn.sentence_id):
                    return
    # 服务端AEC功能需要实时触发打断
    if (not owner_required and (conn.client_aec or conn.client_listen_mode == "realtime")
            and have_voice and getattr(conn, "interruption_mode", "vad") != "asr"):
        if conn.client_is_speaking and conn.client_listen_mode != "manual":
            await handleAbortMessage(conn)
    # 设备长时间空闲检测，用于say goodbye
    await no_voice_close_connect(conn, have_voice)
    if not dialogue_input_current(conn, generation):
        return
    # 接收音频
    await conn.asr.receive_audio(conn, pcm_frame, have_voice)


def recovery_playback_pending(conn):
    if getattr(conn, 'client_is_speaking', False):
        return True
    sentence = getattr(conn, 'sentence_id', None)
    # Sending the last audio packet does not mean the hardware has drained
    # it. Its actual listen.start acknowledgement releases this protection.
    return bool(sentence and getattr(conn, 'playback_echo_current_sentence', None) == sentence
                and getattr(conn, 'device_listening_after_sentence', None) != sentence)


async def suspend_unrecoverable_capture(conn):
    """Leave a stuck capture via the normal cleanup path, preserving playback.

    A capture gap/limit has already invalidated the incomplete utterance. If
    no quiet boundary follows, returning to the local wake detector is more
    useful than silently discarding every future command on this connection.
    """
    if not getattr(conn, 'audio_input_resyncing', False):
        return
    def defer_to_new_reply():
        conn.audio_input_resync_sentence = getattr(conn, 'sentence_id', None)
        conn.audio_input_resync_samples = 0
        conn.audio_input_resync_timed_out = False
        conn.audio_input_recovery_closing = False

    if (getattr(conn, 'audio_input_resync_sentence', getattr(conn, 'sentence_id', None))
            != getattr(conn, 'sentence_id', None)):
        # A reply introduced while we were waiting owns a fresh recovery
        # deadline. Keep discarding truncated input, but do not let an old
        # deadline close the new reply on the very next microphone packet.
        defer_to_new_reply()
        return
    if (not getattr(conn, 'audio_input_resync_timed_out', False)
            or getattr(conn, 'audio_input_recovery_closing', False)
            or recovery_playback_pending(conn)):
        return
    generation = getattr(conn, 'audio_input_generation', 0)
    sentence = getattr(conn, 'sentence_id', None)
    stopped = getattr(conn, 'stop_event', None)
    if stopped is not None and stopped.is_set():
        return
    conn.audio_input_recovery_closing = True
    from core.handle.recognitionHint import show_learning_hint
    notice = '刚才没听完整，已暂停收音。可以再叫我的名字，学习和阅读进度会保留。'
    hint = None
    try:
        hint = await asyncio.wait_for(show_learning_hint(conn,notice), timeout=2)
    except asyncio.CancelledError:
        if generation == getattr(conn, 'audio_input_generation', 0):
            conn.audio_input_recovery_closing = False
        raise
    except Exception:
        # A failed screen transport must not strand the microphone again.
        pass
    if (isinstance(hint,dict) and generation == getattr(conn,'audio_input_generation',0)
            and sentence == getattr(conn,'sentence_id',None)):
        from core.utils.learning_trace import learning_trace
        receipt = getattr(conn,'education_display_receipt',{})
        displayed = (getattr(conn,'education_rpc_status','') == 'CONFIRMED'
            and receipt.get('cardId') == hint.get('id') and receipt.get('lcdReady') is True)
        await learning_trace.record(conn,'','SYSTEM',getattr(conn,'education_mode',{}),
            'CAPTURE_RECOVERY_NOTICE',{'card':hint,'reply':notice},displayed=displayed)
    if (generation != getattr(conn, 'audio_input_generation', 0)
            or sentence != getattr(conn, 'sentence_id', None)
            or not getattr(conn, 'audio_input_resyncing', False)
            or recovery_playback_pending(conn)
            or (stopped is not None and stopped.is_set())):
        if generation == getattr(conn, 'audio_input_generation', 0):
            if sentence != getattr(conn, 'sentence_id', None):
                defer_to_new_reply()
            else:
                conn.audio_input_recovery_closing = False
        return
    conn.diagnostic_close_reason = 'CAPTURE_RECOVERY_TIMEOUT'
    await conn.close()


async def startToChat(conn: "ConnectionHandler", text, monitor_policy=None, capture=None, input_review=None,
                      *, voice_final=False, voiceprint_owner=False, playback_verified=False, voice_turn=None):
    stopped = getattr(conn, "stop_event", None)
    input_generation = getattr(conn, 'audio_input_generation', 0)
    if not dialogue_input_current(conn, input_generation):
        return
    from core.utils.s31_owner_turn import applies as registered_adult
    if voice_final and requires_owner_voice(conn):
        if registered_adult(conn):
            if (voice_turn is None or voice_turn.generation != input_generation
                    or voice_turn.voiceprint is not voiceprint_owner):
                return
        elif not voiceprint_owner:
            return
    anonymous = voice_turn is not None and not voice_turn.voiceprint
    if monitor_policy is not None and monitor_policy.get("superseded"):
        return
    if (voice_final and getattr(conn, 's31_quality_session', False)
            and getattr(conn, 'client_is_speaking', False) and not playback_verified):
        conn.logger.bind(tag=TAG).info('S31_PLAYBACK_INPUT_IGNORED reason=UNCONFIRMED_ROUTE')
        return
    # 检查输入是否是JSON格式（包含说话人信息）
    speaker_name = None
    education_recognition = None
    acoustic_standby = False
    actual_text = text

    try:
        # 尝试解析JSON格式的输入
        if text.strip().startswith("{") and text.strip().endswith("}"):
            data = json.loads(text)
            if voice_final and isinstance(data, dict):
                acoustic_standby = data.get('source') == 'LOCAL_STANDBY'
            if isinstance(data, dict) and isinstance(data.get('englishCandidate'), dict):
                education_recognition = {'englishCandidate': data['englishCandidate']}
            if isinstance(data, dict) and data.get('englishUncertain') is True:
                education_recognition = {**(education_recognition or {}), 'englishUncertain': True}
            if "speaker" in data and "content" in data:
                speaker_name = data["speaker"]
                actual_content = data["content"]
                conn.logger.bind(tag=TAG).info("解析到说话人信息")

                # 仅在该说话人首次出现时保留 {"speaker":...} JSON，让模型自然称呼一次；
                # 后续轮降为纯文本，避免每轮重复出现名字诱导模型反复称呼
                if speaker_name not in conn.introduced_speakers:
                    conn.introduced_speakers.add(speaker_name)
                    actual_text = text
                else:
                    actual_text = actual_content
            elif "content" in data:
                # FunASR 等返回 {"content","language","emotion"}：只把识别正文交给 LLM，
                # 否则整段 JSON 会进入对话历史
                actual_text = data["content"]
    except (json.JSONDecodeError, KeyError):
        # 如果解析失败，继续使用原始文本
        pass

    # 保存说话人信息到连接对象
    if speaker_name:
        conn.current_speaker = speaker_name
    else:
        conn.current_speaker = None

    if conn.need_bind:
        await check_bind_device(conn)
        return

    read_action = reading_intent(actual_text) if monitor_policy is None and not anonymous else None
    mode_kind = getattr(conn, 'education_mode', {}).get('kind')
    if read_action == 'cancelled' or (read_action == 'cancelledTitle' and mode_kind != 'book-confirm' and (
            mode_kind in {'read', 'library'} or '《' in actual_text)):
        diagnostic(conn, 'finish', 'NO_AUDIO')
        return

    from core.utils.device_control_context import take_setting_context, matches_setting_capture, setting_followup
    from core.utils.speech_intents import complete_arithmetic, numeric_reply, pause_remainder
    if (not anonymous and capture is not None and not matches_setting_capture(conn, capture)
            and (setting_followup(actual_text) or numeric_reply(pause_remainder(actual_text) or actual_text) is not None)):
        # The same number cannot answer a newer volume/brightness question
        # created during inference or business-I/O queueing.
        from core.handle.sendAudioHandle import send_display_message
        await send_display_message(conn, '设置上下文已变化，请完整说要调整哪一项和数值')
        diagnostic(conn, 'finish', 'NO_AUDIO')
        return
    control_context = take_setting_context(conn, actual_text, capture=capture) if monitor_policy is None and not anonymous else None
    control_kwargs = {'control_context': control_context} if control_context else {}
    from core.utils.speech_intents import session_control
    control_intent = session_control(actual_text)
    if voice_turn is not None:
        from core.utils.s31_owner_turn import accept_words
        if not isinstance(actual_text, str) or not actual_text.strip():
            return
        arithmetic = complete_arithmetic(actual_text)
        if control_intent is None and (input_review is None or not input_review.matches(
                actual_text, allow_arithmetic=arithmetic)):
            from core.utils.early_input_review import start
            deadline = (diagnostic(conn, 'first_review_deadline') if getattr(conn, 's31_quality_session', False)
                        else None)
            input_review = start(conn, actual_text, allow_arithmetic=arithmetic, deadline=deadline)
        if input_review is not None:
            input_review.retain_for_routing(actual_text, allow_arithmetic=arithmetic)
        began = time.perf_counter()
        monitor_policy = await prepare_monitor_turn(conn, actual_text, voice_turn=voice_turn, **control_kwargs)
        diagnostic(conn, 'owner_elapsed', voice_turn.segment, 'ownerPolicyMs', (time.perf_counter()-began)*1000)
        mode = 'anonymousVoiceTurn' if anonymous else 'adultOwnerTurn'
        if (not monitor_policy or monitor_policy.get(mode) is not True
                or str(monitor_policy.get('voiceModeVersion')) != str(voice_turn.version)
                or not dialogue_input_current(conn, input_generation)):
            return
        if monitor_policy.get('ephemeralChat') or monitor_policy.get('controlIntent') == 'STANDBY':
            from core.utils.child_safety import owner_turn_review_settings
            began = time.perf_counter()
            grant = await owner_turn_review_settings(conn, monitor_policy)
            diagnostic(conn, 'owner_elapsed', voice_turn.segment, 'ownerGrantMs', (time.perf_counter()-began)*1000)
            if not dialogue_input_current(conn, input_generation):
                return
            if grant is None:
                diagnostic(conn, 'fault', 'POLICY_UNAVAILABLE')
                diagnostic(conn, 'finish', 'NO_AUDIO')
                return
            monitor_policy = {**monitor_policy, '_ownerReviewScope': grant}
        accept_words(conn)

    # A backchannel while looking up a word or reading is not a new question.
    # Check BEFORE aborting: a silent policy must not cancel the explanation.
    if not anonymous and learning_acknowledgement(conn, actual_text, capture):
        if (monitor_policy is None and getattr(conn,'education_mode',{}).get('kind')!='lesson'
                and learning_acknowledgement(conn, actual_text)):
            await prepare_education_turn(conn, actual_text)
        diagnostic(conn, "finish", "NO_AUDIO")
        return

    # A late short/noisy fragment must not interrupt an open question to ask
    # for a longer answer. The lesson's own minimum is authoritative; exact
    # questions and explicit controls retain normal interruption behavior.
    from core.handle.educationHandle import incomplete_spoken_lesson_answer
    if monitor_policy is None and capture is not None and incomplete_spoken_lesson_answer(conn, actual_text, capture=capture):
        from core.utils.learning_trace import learning_trace
        await learning_trace.record(conn,actual_text,'AUDIO',getattr(conn,'education_mode',{}),
                                    'IGNORED_INCOMPLETE_LESSON_ANSWER')
        diagnostic(conn,'finish','NO_AUDIO')
        return

    # manual 模式下不打断正在播放的内容
    if conn.client_is_speaking and conn.client_listen_mode != "manual":
        await handleAbortMessage(conn)

    diagnostic(conn, "start_policy")
    policy = monitor_policy
    features = getattr(conn, 'welcome_msg', {}).get('features', {})
    if (voice_final and control_intent == 'STANDBY' and not getattr(conn, 'calling', False)
            and (voice_turn is None or policy.get('controlIntent') == 'STANDBY')
            and not (policy and policy.get('reviewRejection'))):
        diagnostic(conn, 'mark', 'standby_reply')
        if features.get('s31_voice_standby_keep_v1') is True:
            owner_scope = policy.get('_ownerReviewScope') if policy else None
            policy = {'protected': True, 'record': False, 'controlReply': True, 'controlIntent': 'STANDBY',
                      '_ownerReviewScope': owner_scope, 'inputText': actual_text,
                      'clearLearningCard': True, 'forcedReply': '我先待机，想聊的时候请随时叫我'}
        else:
            policy = {'protected': True, 'record': False, 'reviewRejection': {
                'allowed': False, 'decision': 'UNAVAILABLE', 'category': 'UNAVAILABLE',
                'reply': '当前设备无法执行语音待机。'}}
    if policy is None and acoustic_standby and control_intent == 'END_CHAT':
        # The existing local provider emits LOCAL_STANDBY only after both
        # whole-input decoders agree. Standalone companionship has its own
        # ordinary policy and must not turn this control into a model answer.
        policy = await prepare_monitor_turn(conn, actual_text)
        if policy is None:
            policy = {"protected": True, "record": False, "controlReply": True, "controlIntent": "END_CHAT",
                      "closeAfterReply": True, "silent": True, "forcedReply": ""}
    if policy is None:
        from core.handle.petHandle import prepare_pet_turn
        from core.utils.english_lookup import LOOKUP, short_ambiguous_word, validated_english_candidate
        candidate = education_recognition.get('englishCandidate') if education_recognition else None
        candidate_text = data.get('content', actual_text) if education_recognition else actual_text
        dictionary_intent = (getattr(conn, 'education_mode', {}).get('kind') != 'lesson'
            and validated_english_candidate(candidate, 'AUDIO') is not None
            and (short_ambiguous_word(candidate_text) or LOOKUP.fullmatch(candidate_text)))
        # When a microphone tail invalidates an ASR preview, overlap the final
        # exact-text review with pet routing instead of waiting for both in series.
        from core.utils.incremental_asr import complete_question, ordinary_capture
        from core.utils.early_input_review import owner_question
        from core.utils.speech_input import PlaybackSnapshot
        from core.utils.s31_streaming_input import standalone_question
        arithmetic_capture = voice_final and complete_arithmetic(actual_text)
        dictionary_question = (voice_final and voiceprint_owner and getattr(conn, 's31_quality_session', False)
                               and getattr(conn, 'education_mode', {}).get('kind') == 'dictionary'
                               and standalone_question(actual_text))
        if (not dictionary_intent and not control_context and isinstance(capture, PlaybackSnapshot)
                and ordinary_capture(conn, capture, dictionary_question=dictionary_question)
                and (input_review is None or not input_review.matches(actual_text, allow_arithmetic=arithmetic_capture))
                and (arithmetic_capture
                     or (voice_final and voiceprint_owner and getattr(conn, 's31_quality_session', False)
                         and owner_question({'content': actual_text, 'event':'Speech'}, capture,
                                            getattr(conn.asr, 'language', 'auto')))
                     or complete_question({'content': actual_text, 'event': 'Speech'}, capture,
                                          getattr(conn.asr, 'language', 'auto')))):
            from core.utils.early_input_review import start
            input_review = start(conn, actual_text, allow_arithmetic=arithmetic_capture,
                                 deadline=diagnostic(conn, 'first_review_deadline'))
        if input_review is not None and input_review.current() and input_review.text == actual_text:
            control_kwargs['input_review'] = input_review
        policy = (await prepare_pet_turn(conn, actual_text, dictionary_intent=True, **control_kwargs) if dictionary_intent
                  else await prepare_pet_turn(conn, actual_text, **control_kwargs))
        control_kwargs.pop('input_review', None)
    if policy is not None and policy.get('superseded'):
        return
    if policy is None and not isinstance(control_context, dict):
        lookup_text = actual_text
        if voice_final and getattr(conn, 's31_quality_session', False):
            from core.utils.speech_input import ambiguous_character_lookup
            lookup_text = ambiguous_character_lookup(actual_text)
        policy = (await prepare_education_turn(conn, lookup_text, recognition=education_recognition)
                  if education_recognition else await prepare_education_turn(conn, lookup_text))
        if lookup_text != actual_text and policy and policy.get('inputText') == lookup_text:
            policy = {**policy, 'inputText': actual_text}
    if policy is not None and policy.get("superseded"):
        return
    if policy is None:
        from core.handle.petHandle import standalone_policy
        policy = standalone_policy(conn, actual_text)
        if policy is None:
            policy = await prepare_monitor_turn(conn, actual_text, **control_kwargs)
    if not dialogue_input_current(conn, input_generation):
        return
    diagnostic(conn, "mark", "policy_done")
    if policy is not None:
        if (control_intent == 'END_CHAT' and policy.get('closeAfterReply') is True
                and policy.get('controlReply') is True):
            if not enter_standby(conn, closing=True, reason='USER_ENDED_DIALOGUE'):
                return
            diagnostic(conn, 'mark', 'end_chat')
            conn.diagnostic_close_reason = 'USER_ENDED_DIALOGUE'
            if policy.get('silent'):
                diagnostic(conn, 'finish', 'COMPLETED')
                await conn.close()
                return
            schedule_standby_close(conn)
        ordinary_reply = ((policy.get('ephemeralChat') or policy.get('record'))
                          and not policy.get('forcedReply'))
        final_text = policy.get('inputText', actual_text)
        allow_arithmetic = (voice_final and ordinary_reply and final_text == actual_text
                            and complete_arithmetic(final_text)
                            and not policy.get('deviceAction') and not policy.get('practiceInvitation')
                            and not getattr(conn, 'education_mode', {}).get('kind'))
        if allow_arithmetic:
            policy = {**policy, '_allowArithmetic': True}
        if (ordinary_reply and voice_final and voiceprint_owner and not allow_arithmetic
                and not policy.get('silent') and not policy.get('deviceAction')
                and not policy.get('educationReply') and getattr(conn, 's31_quality_session', False)):
            timing_profile = ('anonymous-voice' if anonymous else 'adult-owner' if policy.get('adultOwnerTurn')
                              else getattr(conn, 'pet_settings', {}).get('childId'))
            diagnostic(conn, 'ordinary_input', None, final_text, timing_profile,
                       policy.get('replyInterrupted') or getattr(conn, 'monitor_interruption_pending', False))
        if ordinary_reply and capture is not None and not getattr(capture, 'client_is_speaking', False):
            # Exact final ASR can overlap the remaining verified routing/card work
            # when the microphone carried non-zero audio after the preview.
            from core.utils.early_input_review import start
            if input_review is None or not input_review.matches(final_text, allow_arithmetic=allow_arithmetic):
                input_review = start(conn, final_text, allow_arithmetic=allow_arithmetic,
                                     deadline=diagnostic(conn, 'first_review_deadline'))
        if ((ordinary_reply or policy.get('clearLearningCard'))
                and not policy.get('deviceAction') and not policy.get('silent')):
            from core.handle.educationHandle import _rpc
            generation = getattr(conn, 'pet_input_generation', 0)
            # The physical LCD can retain a lesson/reading card across a socket
            # reconnect even when this new connection has no education_mode.
            # Release it before normal assistant text so the firmware can show
            # the current reply instead of silently keeping an old book page.
            if (policy.get('clearLearningCard') or getattr(conn, 'education_clear_confirmed', False) is not True
                    or getattr(conn, 'pet_card_active', False) or getattr(conn, 'last_education_card', None)):
                if ordinary_reply and voice_turn is not None and not policy.get('clearLearningCard'):
                    from core.handle.educationHandle import clear_before_owner_reply
                    await clear_before_owner_reply(conn, voice_turn.segment)
                else:
                    await _rpc(conn,'self.education.clear_card',{})
            if generation != getattr(conn,'pet_input_generation',0) or (stopped is not None and stopped.is_set()):
                return
            if ordinary_reply and not anonymous:
                from core.utils.companion_facts import companion_fact
                fact = await companion_fact(getattr(conn, 'config', {}), policy.get('inputText', actual_text))
                if generation != getattr(conn, 'pet_input_generation', 0) or (stopped is not None and stopped.is_set()):
                    return
                if fact is not None:
                    from core.handle.companionFactHandle import present_companion_fact
                    policy = await present_companion_fact(conn, policy.get('inputText',actual_text), fact, policy, generation)
                    if policy.get('superseded'):
                        return
        if policy.get('silent') and policy.get('preservePlayback'):
            diagnostic(conn, 'finish', 'NO_AUDIO')
            return
        pet_settings = getattr(conn, 'pet_settings', {})
        if pet_settings.get('bound') and (policy.get('petReply') or policy.get('educationReply')):
            policy.setdefault('childId', pet_settings.get('childId'))
            policy.setdefault('version', pet_settings.get('version') if pet_settings.get('standalone') else pet_settings.get('monitorVersion'))
            policy['preserveContext'] = True
        if policy.get("record") and not policy.get("forcedReply") and not policy.get("deviceAction"):
            # Keep this marker across an intervening hardware command or silent
            # stop, then attach it to exactly the next model turn.
            if getattr(conn, "monitor_interruption_pending", False):
                policy = {**policy, "replyInterrupted": True}
                conn.monitor_interruption_pending = False
        elif policy.get("closeAfterReply"):
            conn.monitor_interruption_pending = False
        education_generation = getattr(conn, "education_generation", 0)
        # Short-frame software and S31 use one ID from START through the last packet.
        wire_sentence = None
        identified_audio = (getattr(conn, 'voice_frame_ms', 60) == 20
                            or getattr(conn, 'features', {}).get('audio_sentence_id') is True)
        if identified_audio and not policy.get('silent'):
            wire_sentence = conn.wire_fenced_sentence = conn.sentence_id = uuid.uuid4().hex
            policy = {**policy, '_wireSentence': wire_sentence}
            conn.client_abort = False
        if not policy.get("silent"):
            display = policy.get("inputText", actual_text) if policy.get("educationReply") or policy.get('petReply') else actual_text
            delivery = {'sentence_id': wire_sentence} if wire_sentence else {}
            if voiceprint_owner and getattr(conn, 's31_quality_session', False):
                policy = {**policy, '_verifiedOwner': True}
                delivery['verified_owner'] = True
            if (wire_sentence and (policy.get('_recognitionClarification')
                    or (ordinary_reply and not policy.get('forcedReply') and not policy.get('deviceAction')))):
                conn.wire_start_pending = wire_sentence
                from core.utils.playback_pause import reserve_ordered_output
                reserve_ordered_output(conn, wire_sentence)
                delivery['defer_audio_start'] = True
            try:
                await send_stt_message(conn, display, **delivery)
            except BaseException:
                from core.utils.playback_pause import end_ordered_output
                end_ordered_output(conn, wire_sentence, completed=False)
                raise
            if wire_sentence and (conn.sentence_id != wire_sentence or conn.client_abort):
                return
        if policy.get("educationReply"):
            stopped = getattr(conn, "stop_event", None)
            if (education_generation != getattr(conn, "education_generation", 0)
                    or (stopped is not None and stopped.is_set())):
                return
        conn.client_abort = False
        conn.monitor_generation = getattr(conn, "monitor_generation", 0) + 1
        owner_scope = policy.get('_ownerReviewScope')
        if owner_scope is not None:
            # This scope belongs to one admitted generation. New questions, interruptions
            # and real settings changes still invalidate pending reviews and playback.
            conn.s31_active_owner_review = (conn.device_id, conn.session_id, conn.monitor_generation, owner_scope)
        if (ordinary_reply and input_review is not None
                and input_review.advance(policy.get('inputText', actual_text), 4, sentence_id=wire_sentence,
                                         allow_arithmetic=policy.get('_allowArithmetic') is True)):
            policy = {**policy, '_inputReview': input_review}
        from core.utils.child_safety import cancel_pending_reviews
        cancel_pending_reviews(conn, stale_only=True)
        if voice_turn is not None:
            policy = {**policy, '_ownerDispatch': (voice_turn.segment, time.perf_counter())}
        submit_monitor_turn(conn, chat_with_monitor, policy, conn.monitor_generation)
        return

    # Consent withdrawal and safety replies remain reachable when regular quotas expire.
    if conn.max_output_size > 0:
        if check_device_output_limit(conn.headers.get("device-id"), conn.max_output_size):
            await max_out_size(conn)
            return

    # 首先进行意图分析，使用实际文本内容
    intent_handled = await handle_user_intent(conn, actual_text)

    if intent_handled:
        # 如果意图已被处理，不再进行聊天
        return

    # 意图未被处理，继续常规聊天流程，使用实际文本内容
    if not dialogue_input_current(conn, input_generation):
        return
    await send_stt_message(conn, actual_text)
    if not dialogue_input_current(conn, input_generation):
        return

    # 准备开始新会话
    conn.client_abort = False

    conn.executor.submit(conn.chat, actual_text)


async def no_voice_close_connect(conn: "ConnectionHandler", have_voice):
    from core.utils.s31_owner_turn import applies as registered_adult
    if registered_adult(conn):
        # Transport inactivity is handled by the connection watchdog. Ambient VAD
        # must never renew the conversation window or create a synthetic goodbye.
        return
    if have_voice:
        conn.last_activity_time = time.time() * 1000
        conn.last_voice_activity_time = conn.last_activity_time
        return
    # 只有在已经初始化过时间戳的情况下才进行超时检查
    if conn.last_activity_time > 0.0:
        no_voice_time = time.time() * 1000 - conn.last_activity_time
        close_connection_no_voice_time = int(
            conn.config.get("close_connection_no_voice_time", 120)
        )
        if (
            not conn.close_after_chat
            and no_voice_time > 1000 * close_connection_no_voice_time
        ):
            conn.close_after_chat = True
            conn.diagnostic_close_reason = "IDLE_TIMEOUT"
            conn.client_abort = False
            if getattr(conn, "monitor_protected", False):
                # An idle timer is not a child's utterance. Do not send the
                # synthetic goodbye prompt through the monitored turn pipeline.
                conn.logger.bind(tag=TAG).info("陪伴会话空闲结束，不生成对话记录")
                await conn.close()
                return
            end_prompt = conn.config.get("end_prompt", {})
            if end_prompt and end_prompt.get("enable", True) is False:
                conn.logger.bind(tag=TAG).info("结束对话，无需发送结束提示语")
                await conn.close()
                return
            prompt = end_prompt.get("prompt")
            if not prompt:
                prompt = "请你以```时间过得真快```未来头，用富有感情、依依不舍的话来结束这场对话吧。！"
            await startToChat(conn, prompt)


def _file_audio_reply_sentence(conn):
    # Fixed audio prompts must own an epoch before their first asynchronous I/O.
    stopped = getattr(conn, 'stop_event', None)
    if stopped is not None and stopped.is_set():
        return None
    # A fresh reminder is a new reply, even after a previous abort. Clearing
    # abort cannot revive an older file conversion because its UUID is stale.
    sentence = conn.sentence_id = uuid.uuid4().hex
    conn.client_abort = False
    return sentence


def _file_audio_reply_current(conn, sentence):
    stopped = getattr(conn, 'stop_event', None)
    return (sentence is not None and sentence == getattr(conn, 'sentence_id', None)
            and not getattr(conn, 'client_abort', False)
            and not (stopped is not None and stopped.is_set()))


async def max_out_size(conn: "ConnectionHandler"):
    # 播放超出最大输出字数的提示
    sentence = _file_audio_reply_sentence(conn)
    if not _file_audio_reply_current(conn, sentence):
        return
    text = "不好意思，我现在有点事情要忙，明天这个时候我们再聊，约好了哦！明天不见不散，拜拜！"
    await send_stt_message(conn, text, sentence_id=sentence)
    if not _file_audio_reply_current(conn, sentence):
        return
    file_path = "config/assets/max_output_size.wav"
    opus_packets = await audio_to_data(file_path)
    if not _file_audio_reply_current(conn, sentence):
        return
    conn.tts.tts_audio_queue.put((SentenceType.LAST, opus_packets, text, sentence))
    conn.close_after_chat = True


async def check_bind_device(conn: "ConnectionHandler"):
    sentence = _file_audio_reply_sentence(conn)
    if not _file_audio_reply_current(conn, sentence):
        return
    bind_code = conn.bind_code
    if bind_code:
        # 确保bind_code是6位数字
        if len(bind_code) != 6:
            conn.logger.bind(tag=TAG).error(f"无效的绑定码格式: {bind_code}")
            text = "绑定码格式错误，请检查配置。"
            await send_stt_message(conn, text, sentence_id=sentence)
            return

        text = f"请登录控制面板，输入{bind_code}，绑定设备。"
        await send_stt_message(conn, text, sentence_id=sentence)
        if not _file_audio_reply_current(conn, sentence):
            return

        # 播放提示音
        music_path = "config/assets/bind_code.wav"
        opus_packets = await audio_to_data(music_path)
        if not _file_audio_reply_current(conn, sentence):
            return
        conn.tts.tts_audio_queue.put((SentenceType.FIRST, opus_packets, text, sentence))

        # 逐个播放数字
        for i in range(6):  # 确保只播放6位数字
            if not _file_audio_reply_current(conn, sentence):
                return
            try:
                digit = bind_code[i]
                num_path = f"config/assets/bind_code/{digit}.wav"
                num_packets = await audio_to_data(num_path)
                if not _file_audio_reply_current(conn, sentence):
                    return
                conn.tts.tts_audio_queue.put((SentenceType.MIDDLE, num_packets, None, sentence))
            except Exception as e:
                conn.logger.bind(tag=TAG).error(f"播放数字音频失败: {e}")
                continue
        if _file_audio_reply_current(conn, sentence):
            conn.tts.tts_audio_queue.put((SentenceType.LAST, [], None, sentence))
    else:
        # 播放未绑定提示
        if not _file_audio_reply_current(conn, sentence):
            return
        text = f"没有找到该设备的版本信息，请正确配置 OTA地址，然后重新编译固件。"
        await send_stt_message(conn, text, sentence_id=sentence)
        if not _file_audio_reply_current(conn, sentence):
            return
        music_path = "config/assets/bind_not_found.wav"
        opus_packets = await audio_to_data(music_path)
        if not _file_audio_reply_current(conn, sentence):
            return
        conn.tts.tts_audio_queue.put((SentenceType.LAST, opus_packets, text, sentence))
