import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import wave
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from speech_capture import capture_pcm

class SpeechCaptureTests(unittest.TestCase):
    def test_capture_requires_consent_expiry_and_hard_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);base=root/'runtime/speech-capture';base.mkdir(parents=True)
            pcm=b'\x01\x00'*16000;meta={'transcript':'测试','turn_id':'t','revision':0,'secret':'not stored'}
            self.assertIsNone(capture_pcm(pcm,meta,root=root))
            now=time.time();s={'enabled':True,'id':'a'*32,'started':now-1,'expires':now+60,'limit':1}
            (base/'session.json').write_text(json.dumps(s))
            path=Path(capture_pcm(pcm,meta,root=root))
            with wave.open(str(path)) as w:self.assertEqual(w.getnframes(),16000)
            self.assertNotIn('secret',path.with_suffix('.json').read_text(encoding='utf-8'))
            self.assertIsNone(capture_pcm(pcm,meta,root=root))
            for change in ({'enabled':False},{'expires':now-1},{'id':'../outside'},{'expires':now+10000}):
                (base/'session.json').write_text(json.dumps({**s,**change}))
                self.assertIsNone(capture_pcm(pcm,meta,root=root))
