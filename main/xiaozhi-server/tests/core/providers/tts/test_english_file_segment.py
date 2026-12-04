"""The real FILE -> Opus path must contain sound and retain its learning cue."""
import json
from pathlib import Path
import queue
import struct
import threading
from types import SimpleNamespace

import opuslib_next

from core.providers.tts.base import TTSProviderBase
from core.providers.tts.dto.dto import ContentType, SentenceType, TTSMessageDTO
from core.utils.education_audio import EnglishAudioText
from core.utils.opus_encoder_utils import OpusEncoderUtils


class FileTTS(TTSProviderBase):
    async def text_to_speak(self, text, output_file):
        raise AssertionError('English must use its prepared file, not Chinese synthesis')


def test_english_file_keeps_cue_before_audible_opus_and_last_marker_after_it():
    stopped=threading.Event()
    class Inbox(queue.Queue):
        def get(self, **kwargs):
            if self.empty():stopped.set();raise queue.Empty()
            return queue.Queue.get(self,block=False)
    root=Path(__file__).resolve().parents[4]/'config/assets/education'
    metadata=json.loads((root/'manifest.json').read_text(encoding='utf-8'))['files']['word-cat']
    cue={'word':'cat','kind':'word','cardId':'cat-card','durationMs':metadata['durationMs'],
         'steps':[{'phase':'blend','index':0,'startMs':0,'endMs':metadata['durationMs']}]}
    tts=FileTTS({},False)
    tts.conn=SimpleNamespace(stop_event=stopped,client_abort=False,sentence_id='current',audio_format='opus',sample_rate=16000)
    tts.opus_encoder=OpusEncoderUtils(16000,1,60)
    tts.tts_text_queue=Inbox()
    tts.tts_text_queue.put(TTSMessageDTO('old',SentenceType.MIDDLE,ContentType.FILE,'old',str(root/'word-dog.wav')))
    tts.tts_text_queue.put(TTSMessageDTO('current',SentenceType.FIRST,ContentType.ACTION))
    tts.tts_text_queue.put(TTSMessageDTO('current',SentenceType.MIDDLE,ContentType.FILE,EnglishAudioText('cat',cue),str(root/'word-cat.wav')))
    tts.tts_text_queue.put(TTSMessageDTO('current',SentenceType.LAST,ContentType.ACTION))
    tts.tts_text_priority_thread()
    result=[]
    while not tts.tts_audio_queue.empty():result.append(tts.tts_audio_queue.get_nowait())
    assert result[0][0]==SentenceType.FIRST and result[0][2].cue==cue
    assert result[-1][0]==SentenceType.LAST
    assert all(item[3]=='current' for item in result)
    packets=[item[1] for item in result if isinstance(item[1],bytes)]
    assert packets and abs(len(packets)*60-metadata['durationMs'])<=120
    decoder=opuslib_next.Decoder(16000,1)
    pcm=b''.join(decoder.decode(packet,960) for packet in packets)
    samples=struct.unpack('<'+'h'*(len(pcm)//2),pcm)
    assert max(map(abs,samples))>1000
