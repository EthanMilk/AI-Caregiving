from types import SimpleNamespace

import pytest

from core.utils.speech_input import capture_playback, playback_backchannel


def playback(greeting=True, playing=True):
    return SimpleNamespace(interruption_mode='asr', client_is_speaking=playing,
        playback_stopped_at=-100, sentence_id='current',
        wake_greeting_sentence='current' if greeting else None,
        playback_echo_current_sentence='current',
        playback_echo_current_text='在呢，把想说的告诉我吧。', playback_echo_history=[])


@pytest.mark.parametrize('text', ['在吗。', '你在吗？', '你好', '嗨'])
def test_short_acknowledgement_over_a_wake_greeting_cannot_create_an_echo_reply_loop(text):
    snapshot = capture_playback(playback())
    assert snapshot.wake_greeting
    assert playback_backchannel(snapshot, {'content': text}, at=20)


@pytest.mark.parametrize('text', ['停一下', '请进入待机', '现在的音量是多少', 'cat', '是的', '明天'])
def test_new_commands_dictionary_words_and_lesson_answers_remain_reachable_during_greeting(text):
    assert not playback_backchannel(capture_playback(playback()), {'content': text}, at=20)


def test_attention_request_during_a_story_and_after_playback_still_remains_a_real_turn():
    assert not playback_backchannel(capture_playback(playback(False)), '在吗', at=20)
    assert not playback_backchannel(capture_playback(playback(True, False)), '在吗', at=20)


def test_greeting_marker_belongs_to_the_captured_sentence_and_never_a_future_reply():
    conn = playback()
    snapshot = capture_playback(conn)
    conn.sentence_id = 'next-story'
    assert snapshot.wake_greeting
    assert not capture_playback(conn).wake_greeting
    assert not capture_playback(SimpleNamespace()).wake_greeting
