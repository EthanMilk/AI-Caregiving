from types import SimpleNamespace
from unittest.mock import patch
import pytest
from core.utils.monitor_delivery import (bind_monitor_delivery, monitor_tts_sent,
    monitor_device_listening, monitor_interrupted)


def conn():
    return SimpleNamespace(session_id='session', sentence_id='sentence', client_abort=False,
        device_id='device', audio_flow_control={'sentence_id':'sentence','packet_count':3})


def policy():
    return {'record':True,'eventId':'a'*32,'version':2}


def test_transport_and_device_boundaries_are_separate_and_stale_boundaries_are_ignored():
    c=conn();bind_monitor_delivery(c,policy(),'sentence')
    with patch('core.utils.monitor_delivery._submit') as submit:
        monitor_device_listening(c);submit.assert_not_called()
        monitor_tts_sent(c,'stop','old');submit.assert_not_called()
        monitor_tts_sent(c,'stop','sentence');assert submit.call_args.args[2]=='TRANSPORT_COMPLETED'
        c.sentence_id='new';monitor_device_listening(c);assert submit.call_count==1
        c.sentence_id='sentence';monitor_device_listening(c)
        assert submit.call_args.args[2]=='DEVICE_READY'
        assert c.monitor_delivery is None


def test_no_audio_is_not_playback_and_interrupt_is_terminal_for_that_binding():
    c=conn();c.audio_flow_control['packet_count']=0;bind_monitor_delivery(c,policy(),'sentence')
    with patch('core.utils.monitor_delivery._submit') as submit:
        monitor_tts_sent(c,'stop','sentence');submit.assert_not_called()
        monitor_interrupted(c,'sentence');assert submit.call_args.args[2]=='INTERRUPTED'
        monitor_tts_sent(c,'stop','sentence');assert submit.call_count==1


def test_unrecorded_or_notice_turn_cannot_claim_a_child_delivery():
    c=conn();bind_monitor_delivery(c,{**policy(),'record':False},'sentence')
    with patch('core.utils.monitor_delivery._submit') as submit:
        monitor_tts_sent(c,'stop','sentence');monitor_device_listening(c);submit.assert_not_called()


def test_invitation_follows_current_reply_and_is_absent_after_model_failure():
    from test_monitor_handle import connection
    from core.handle.monitorHandle import chat_with_monitor
    from core.providers.tts.dto.dto import ContentType
    c=connection();c.llm.response.return_value=iter(['你可以选择现在愿意说的部分。'])
    p={'record':True,'childId':'child','version':1,'eventId':'b'*32,'inputText':'我想说说感受',
       'prompt':'倾听','practiceInvitation':'愿意试一个小练习吗？'}
    with patch('core.handle.monitorHandle._save_reply'):
        chat_with_monitor(c,p,1)
    spoken=[i.content_detail for i in c.tts.tts_text_queue.queue if i.content_type==ContentType.TEXT]
    assert ''.join(spoken).endswith('愿意试一个小练习吗？不愿意也没关系。')
    c=connection();c.llm.response.side_effect=RuntimeError('unavailable')
    with patch('core.handle.monitorHandle._save_reply'):
        chat_with_monitor(c,p,1)
    spoken=[i.content_detail for i in c.tts.tts_text_queue.queue if i.content_type==ContentType.TEXT]
    assert '愿意试一个小练习吗' not in ''.join(spoken)
