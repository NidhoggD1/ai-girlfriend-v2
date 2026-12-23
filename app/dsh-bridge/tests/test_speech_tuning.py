import json
from pathlib import Path
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from source_runtime import pipeline_config

class SpeechTuningTests(unittest.TestCase):
    def test_defaults_and_validated_local_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);config=root/'app/config';config.mkdir(parents=True)
            (config/'pipeline-realtime.json').write_text('{"min_speech_ms":200,"thresh":0.3}')
            (config/'characters.json').write_text('{"xiaoman":{"system_prompt":"persona"}}')
            self.assertEqual(pipeline_config(root,'cpu')['min_silence_ms'],1000)
            self.assertEqual(pipeline_config(root,'cpu')['stt_gen_max_new_tokens'],256)
            path=config/'speech-tuning.local.json'
            path.write_text('{"min_silence_ms":1400}')
            self.assertEqual(pipeline_config(root,'cpu')['min_silence_ms'],1400)
            path.write_text(json.dumps({'stt_initial_prompt':'Dot、API'}))
            self.assertEqual(pipeline_config(root,'cpu')['stt_initial_prompt'],'Dot、API')
            for bad in [{'unknown':1},{'min_silence_ms':True},{'thresh':1},{'stt_gen_num_beams':1.5},{'stt_initial_prompt':False},{'stt_initial_prompt':'x'*201}]:
                path.write_text(json.dumps(bad))
                with self.assertRaises(ValueError):pipeline_config(root,'cpu')
