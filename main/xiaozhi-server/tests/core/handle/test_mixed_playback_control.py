from types import SimpleNamespace
import pytest

from core.utils.speech_input import remember_playback, playback_control_from_mixed_echo, capture_playback, playback_echo


def connection(text='小兔子沿着森林里的小路慢慢往家走。'):
    conn=SimpleNamespace(sentence_id='story',client_is_speaking=True,interruption_mode='asr')
    remember_playback(conn,text)
    return conn


@pytest.mark.parametrize('text,command',[
    ('小兔子沿着森林里的小路慢慢往家走。关机。','关机'),
    ('请先待机吧，小兔子沿着森林里的小路慢慢往家走。','请先待机吧'),
    ('小兔子沿着森林里的小路，停一下，慢慢往家走。','停一下'),
])
def test_exact_current_echo_can_leave_one_contiguous_stop_command(text,command):
    assert playback_control_from_mixed_echo(connection(),{'content':text})==command


@pytest.mark.parametrize('text',[
    '小兔子沿着森林里的小路慢慢往家走。',
    '小兔子沿着森林里的小路慢慢往家走，打开摄像头。',
    '小兔子沿着森林里的小路慢慢往家走，把音量调到八十。',
    '关，小兔子沿着森林里的小路慢慢往家走，机。',
    '小兔子沿着森林里的小路慢慢往家走，顶一下。',
    '我昨天沿着森林里的小路走，想象小兔子在旅行。',
    '小兔子沿着森林里的小路慢慢往家走，不要关机。',
])
def test_ambiguity_story_only_and_other_actions_are_not_rewritten(text):
    assert playback_control_from_mixed_echo(connection(),text) is None


def test_stated_story_command_cannot_be_attributed_to_user_or_new_reply():
    conn=connection('小兔子沿着森林里的小路慢慢往家走，最后说关机。')
    assert playback_control_from_mixed_echo(conn,'小兔子沿着森林里的小路慢慢往家走。关机。') is None
    conn=connection()
    conn.sentence_id='new'
    assert playback_control_from_mixed_echo(conn,'小兔子沿着森林里的小路慢慢往家走。关机。') is None
    conn.sentence_id='story'; conn.client_is_speaking=False
    assert playback_control_from_mixed_echo(conn,'小兔子沿着森林里的小路慢慢往家走。关机。') is None


def test_captured_story_reference_is_retained_if_playback_changes_during_asr():
    conn=connection()
    captured=capture_playback(conn)
    conn.client_is_speaking=False
    conn.sentence_id='next'
    remember_playback(conn,'下一个回答不应该改变之前的捕获参考。')
    assert playback_control_from_mixed_echo(captured,'小兔子沿着森林里的小路慢慢往家走。你关机吧。')=='你关机吧'
    assert playback_echo(captured,'小兔子沿着森林里的小路慢慢往家走。')
    assert playback_control_from_mixed_echo(conn,'小兔子沿着森林里的小路慢慢往家走。你关机吧。') is None


def test_mostly_playback_with_small_asr_errors_does_not_become_user_evidence():
    conn=connection('小兔子沿着森林里的小路慢慢往家走，听到了远处传来的笑声。')
    assert playback_echo(conn,'小兔子沿着森林里的小路慢慢往家走，听到了远处传来的叫声。')
    for request in ['请停一下，现在音量是多少','我昨天在森林里和朋友一起玩','为什么小兔子会往家走','打开摄像头看看面前有什么']:
        assert not playback_echo(conn,request)
