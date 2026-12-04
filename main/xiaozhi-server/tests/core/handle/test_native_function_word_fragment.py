from types import SimpleNamespace
import pytest
from core.utils.speech_input import playback_backchannel, capture_playback, remember_playback

def reference(kind='dictionary', speaking=True):
    conn=SimpleNamespace(interruption_mode='asr',client_is_speaking=speaking,sentence_id='demo',
        playback_stopped_at=-100,education_playback_word='apple',education_playback_sentence='demo',
        education_mode={'kind':kind,'query':'apple'})
    remember_playback(conn,'A, P, P, L, E. apple')
    return capture_playback(conn)

@pytest.mark.parametrize('text',['He,.','I','she','it','we','they','you','a','an','the','and','but','so'])
def test_native_dictionary_waits_for_the_rest_of_an_unverified_function_word(text):
    assert playback_backchannel(reference(),{'content':text})
    assert not playback_backchannel(reference(speaking=False),{'content':text})
    assert not playback_backchannel(reference('lesson'),{'content':text})
    assert not playback_backchannel(reference(),{'content':text,'englishCandidate':{'word':text}})

@pytest.mark.parametrize('text',['He?','I？','He needs help','I have a question','book','world','apple','stop','pause','停止播报','不','三'])
def test_native_fragment_guard_preserves_complete_requests_content_words_and_stop(text):
    assert not playback_backchannel(reference(),{'content':text})
