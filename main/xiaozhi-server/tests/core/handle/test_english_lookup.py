import json
from types import SimpleNamespace
from unittest.mock import MagicMock
import pytest
from core.utils.english_lookup import EnglishLookupRecognizer, english_audio_kind, dictionary_diagram_kind, validated_english_candidate

def recognizer(word='cat', confidence=.86):
    obj=object.__new__(EnglishLookupRecognizer);obj.model=object()
    obj.decoder=MagicMock(return_value=SimpleNamespace(SetWords=MagicMock(),AcceptWaveform=MagicMock(),
        FinalResult=lambda:json.dumps({'result':[{'word':word,'conf':confidence,'start':.9,'end':1.2}]})))
    return obj

def test_explicit_lookup_and_short_ambiguous_audio_get_independent_candidates():
    obj=recognizer()
    assert obj.candidate(b'\0'*32000,'查单词看。')=={'word':'cat','confidence':.86}
    assert obj.candidate(b'\0'*32000,'看。')=={'word':'cat','confidence':.86,'scope':'short'}
    assert obj.candidate(b'\0'*32000,'Sp.')['word']=='cat'
    for text in ['查看食物篮','现在的音量是多少','待机','停一下','好的','不是','继续','嗨','hi','OK','yes','cat','查单词cat','我刚才说查单词看']:
        obj.decoder.reset_mock();assert obj.candidate(b'\0'*32000,text) is None;obj.decoder.assert_not_called()


@pytest.mark.parametrize('text', ['你是谁？', '我是谁。'])
def test_complete_chinese_identity_questions_skip_optional_english_models(text):
    obj = recognizer()
    obj.verifier = SimpleNamespace(read_word=MagicMock())
    assert obj.analyze(b'\0' * 32000, text) == (None, None)
    obj.decoder.assert_not_called()
    obj.verifier.read_word.assert_not_called()

def test_short_word_probe_rejects_long_audio_or_multiple_english_words():
    obj=recognizer()
    assert obj.analyze(b'\0'*192002,'看')[1]['status']=='INVALID_AUDIO'
    obj.decoder.assert_not_called()
    obj.decoder.return_value.FinalResult=lambda:json.dumps({'result':[
        {'word':'a','conf':1,'start':0,'end':.2},{'word':'cat','conf':.9,'start':.3,'end':.8}]})
    candidate,diagnostic=obj.analyze(b'\0'*32000,'看')
    assert candidate is None and diagnostic['status']=='NOT_SINGLE_WORD'


def test_one_short_word_with_preroll_and_endpoint_silence_still_reaches_decoders():
    obj=recognizer()
    obj.decoder.return_value.FinalResult=lambda:json.dumps({'result':[{'word':'cat','conf':.9,'start':2,'end':3.2}]})
    candidate,diagnostic=obj.analyze(b'\0'*108800,'看')  # 3.4s including capture context.
    assert candidate['word']=='cat' and diagnostic['status']=='CANDIDATE'


@pytest.mark.parametrize('raw,target',[('airlephone.','elephant'),('win度。','window')])
def test_nonlexical_english_and_mixed_short_results_reach_the_open_bilingual_decoder(raw,target):
    obj=recognizer();obj.verifier=SimpleNamespace(read_word=MagicMock(return_value={'status':'WORD','word':target}))
    candidate,diagnostic=obj.analyze(b'\0'*108800,raw)
    assert candidate['word']==target and candidate['requiresConfirmation'] is True
    assert candidate['verification']['word']==target
    obj.verifier.read_word.assert_called_once()


def test_two_models_agreeing_on_a_complete_english_word_keep_raw_text_without_an_extra_confirmation():
    obj=recognizer();obj.verifier=SimpleNamespace(read_word=MagicMock(return_value={'status':'WORD','word':'banana'}))
    candidate,diagnostic=obj.analyze(b'\0'*108800,'Banana.')
    assert candidate is None and diagnostic['status']=='PRIMARY_BILINGUAL_AGREEMENT'
    obj.decoder.assert_not_called()
    for value in ['A股','B超','现在的音量是多少','打开摄像头','待机','听拼读']:
        assert obj.analyze(b'\0'*32000,value)==(None,None)


@pytest.mark.parametrize('letter', ['I.', 'A。', 'B'])
def test_a_bare_letter_needs_independent_confirmation_instead_of_a_chat_turn(letter):
    obj=recognizer();key=letter[0].lower()
    obj.verifier=SimpleNamespace(read_word=MagicMock(return_value={'status':'WORD','word':key}))
    candidate,diagnostic=obj.analyze(b'\0'*108800,letter)
    assert candidate['word']==key and candidate['requiresConfirmation']
    assert validated_english_candidate(candidate,'AUDIO')['verification']['word']==key
    assert diagnostic['status']=='ISOLATED_LETTER_CONFIRMATION_REQUIRED'
    obj.decoder.assert_not_called()


@pytest.mark.parametrize('readback', [{'status':'NO_TRANSCRIPT'}, {'status':'BUSY'},
    {'status':'UNAVAILABLE'}, {'status':'WORD','word':'apple'}])
def test_noise_or_disagreement_cannot_supply_a_bare_letter_or_another_word(readback):
    obj=recognizer();obj.verifier=SimpleNamespace(read_word=MagicMock(return_value=readback))
    candidate,diagnostic=obj.analyze(b'\0'*108800,'I.')
    assert candidate is None and diagnostic['status']=='ISOLATED_LETTER_UNVERIFIED'
    obj.decoder.assert_not_called()

def test_diagnostic_explains_rejection_without_changing_the_primary_result():
    obj=recognizer('cat',.6)
    candidate,diagnostic=obj.analyze(b'\0'*32000,'查单词看')
    assert candidate is None and diagnostic=={'scope':'explicit','status':'REJECTED','word':'cat','confidence':.6,'decoder':'vosk-vocabulary'}
    obj.decoder.return_value.FinalResult=lambda:json.dumps({'result':[]})
    assert obj.analyze(b'\0'*32000,'看')[1]['status']=='NO_WORDS'

def test_vocabulary_decoder_has_unknown_token_and_short_tail_without_relaxing_score():
    obj=recognizer('cat',.577)
    assert obj.analyze(b'\0'*32000,'看。')[0] is None
    assert obj.candidate(b'\0'*32000,'查单词看。') is None
    obj=recognizer('cat',.92);pcm=b'\0'*32000
    candidate,diagnostic=obj.analyze(pcm,'看。')
    assert candidate=={'word':'cat','confidence':.92,'scope':'short'}
    assert diagnostic['status']=='CANDIDATE'
    assert '[unk]' in json.loads(obj.decoder.call_args.args[2])
    assert obj.decoder.return_value.AcceptWaveform.call_args.args[0]==b'\0'*9600+pcm+b'\0'*9600

def test_padding_cannot_turn_silence_after_the_original_recording_into_a_word():
    obj=recognizer()
    obj.decoder.return_value.FinalResult=lambda:json.dumps({'result':[{'word':'cat','conf':1,'start':1.35,'end':1.55}]})
    assert obj.candidate(b'\0'*32000,'看') is None
    obj.decoder.return_value.FinalResult=lambda:json.dumps({'result':[{'word':'cat','conf':1,'start':.9,'end':1.34}]})
    assert obj.candidate(b'\0'*32000,'看')['word']=='cat'

@pytest.mark.parametrize('word,confidence', [('sex',1),('unknown',1),('cat',.79),('cat',True),('cat',float('nan')),('cat',2)])
def test_unknown_low_confidence_or_malformed_candidates_are_not_proposed(word,confidence):
    assert recognizer(word,confidence).candidate(b'\0'*32000,'查单词看') is None

def test_audio_and_decoder_failures_leave_original_transcription_untouched():
    obj=recognizer()
    for pcm in [b'',b'\0'*5758,b'\0'*480002,b'\0'*31999]:assert obj.candidate(pcm,'查单词看') is None
    obj.decoder.side_effect=RuntimeError('optional model unavailable')
    assert obj.candidate(b'\0'*32000,'查单词看') is None


@pytest.mark.parametrize('text,kind', [('听拼写','spell'),('听听读','phonics'),('听拼读','phonics'),('请再拼读一遍吧','phonics'),('这个单词怎么拼写','spell'),('它怎么读','word'),('读单词','word')])
def test_dictionary_audio_controls_never_turn_into_new_english_acoustic_candidates(text,kind):
    obj=recognizer('dog',1)
    assert english_audio_kind(text)==kind
    assert obj.analyze(b'\0'*32000,text)==(None,None)
    obj.decoder.assert_not_called()


@pytest.mark.parametrize('text,kind', [('有图示吗？','overview'),('有没有图？','overview'),('图','overview'),('显示拼读图','phonics'),('请给我看拼写图','spell'),('看笔顺图','steps')])
def test_diagram_controls_do_not_trigger_a_new_english_candidate(text,kind):
    obj=recognizer('dog',1)
    assert dictionary_diagram_kind(text)==kind
    assert obj.analyze(b'\0'*32000,text)==(None,None)
    obj.decoder.assert_not_called()


def test_natural_confirmations_are_not_redecoded_as_another_word():
    obj=recognizer('dog',1)
    for text in ['嗯，对的。','哦，好的','是的，就是这个','不','不要','Yes.','yep','yeah','no']:
        assert obj.candidate(b'\0'*32000,text) is None
    obj.decoder.assert_not_called()
    for text in ['不要听拼读','故事中的拼写很好看','拼写和拼读','停一下']:
        assert english_audio_kind(text) is None


@pytest.mark.parametrize('status,expected',[('MATCH','verified'),('PRIMARY_CHINESE','veto'),('UNRESOLVED','confirmation'),('BUSY','confirmation'),('UNAVAILABLE','confirmation')])
def test_independent_bilingual_verification_does_not_silently_rewrite_the_primary(status,expected):
    obj=recognizer('cat',.99);obj.verifier=SimpleNamespace(verify=MagicMock(return_value=status))
    candidate,diagnostic=obj.analyze(b'\0'*32000,'看。')
    assert diagnostic['bilingualStatus']==status
    if expected=='veto':assert candidate is None
    elif expected=='verified':assert candidate['verification']=={'engine':'qwen3_asr','word':'cat'}
    else:assert candidate['word']=='cat' and 'verification' not in candidate
    # An explicit English lookup remains a candidate even if both general
    # Chinese decoders transcribe the requested English syllable as a Han word.
    if status=='PRIMARY_CHINESE':assert obj.candidate(b'\0'*32000,'查单词看。')['word']=='cat'


def test_optional_verifier_failure_cannot_discard_an_existing_candidate():
    obj=recognizer();obj.verifier=SimpleNamespace(verify=MagicMock(side_effect=RuntimeError('unavailable')))
    candidate,diagnostic=obj.analyze(b'\0'*32000,'看。')
    assert candidate['word']=='cat' and 'verification' not in candidate
    assert diagnostic['bilingualStatus']=='UNAVAILABLE'


def test_weak_dog_audio_reaches_independent_verification_without_inflating_its_score():
    obj=recognizer('dog',.3763);obj.verifier=SimpleNamespace(verify=MagicMock(return_value='MATCH'))
    candidate,diagnostic=obj.analyze(b'\0'*32000,'道割。')
    obj.verifier.verify.assert_called_once_with(b'\0'*32000,'道割。','dog')
    assert candidate['word']=='dog' and candidate['confidence']==.3763
    assert candidate['requiresConfirmation'] is True
    assert candidate['verification']=={'engine':'qwen3_asr','word':'dog'}
    assert diagnostic['status']=='BILINGUAL_CONFIRMATION_REQUIRED'
    assert validated_english_candidate(candidate,'AUDIO')['confidence']==.3763
    assert validated_english_candidate(candidate,'TEXT') is None


@pytest.mark.parametrize('status',['UNRESOLVED','BUSY','UNAVAILABLE','PRIMARY_CHINESE'])
def test_weak_candidates_are_still_rejected_without_independent_word_agreement(status):
    obj=recognizer('dog',.3763);obj.verifier=SimpleNamespace(verify=MagicMock(return_value=status))
    candidate,diagnostic=obj.analyze(b'\0'*32000,'道割。')
    assert candidate is None and diagnostic['bilingualStatus']==status


@pytest.mark.parametrize('candidate',[
    {'word':'dog','confidence':.3763},
    {'word':'dog','confidence':.3763,'requiresConfirmation':True},
    {'word':'dog','confidence':.3763,'verification':{'engine':'qwen3_asr','word':'dog'}},
    {'word':'dog','confidence':.3763,'requiresConfirmation':True,'verification':{'engine':'qwen3_asr','word':'cat'}},
    {'word':[],'confidence':1},
    {'word':'dog','confidence':True},
    {'word':'dog','confidence':2,'requiresConfirmation':True,'verification':{'engine':'qwen3_asr','word':'dog'}},
])
def test_candidate_transport_never_promotes_a_low_or_malformed_score_by_itself(candidate):
    assert validated_english_candidate(candidate,'AUDIO') is None


@pytest.mark.parametrize('words',[[],[{'word':'[unk]','conf':1,'start':.3,'end':1.1}]])
def test_open_bilingual_word_survives_the_closed_vocabulary_but_still_needs_confirmation(words):
    obj=recognizer();obj.decoder.return_value.FinalResult=lambda:json.dumps({'result':words})
    obj.verifier=SimpleNamespace(read_word=MagicMock(return_value={'status':'WORD','word':'banana'}))
    candidate,diag=obj.analyze(b'\0'*32000,'查单词本案。')
    assert candidate['word']=='banana' and candidate['provenance']=='BILINGUAL_OPEN'
    assert candidate['requiresConfirmation'] is True and 'confidence' not in candidate
    assert diag['decoder']=='qwen3-asr-open'
    assert validated_english_candidate(candidate,'AUDIO')['word']=='banana'
    assert validated_english_candidate(candidate,'TEXT') is None


def test_bilingual_disagreement_uses_the_readback_word_as_a_manual_candidate_without_a_fake_score():
    obj=recognizer('cat',1);read=MagicMock(return_value={'status':'WORD','word':'banana'})
    obj.verifier=SimpleNamespace(read_word=read)
    candidate,_=obj.analyze(b'\0'*32000,'查单词本案。')
    assert candidate['word']=='banana' and 'confidence' not in candidate
    read.assert_called_once()
