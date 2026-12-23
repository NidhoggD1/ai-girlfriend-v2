from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from voice_prompt_cache import VoicePromptCache


class VoicePromptCacheTests(unittest.TestCase):
    def test_reuses_only_reference_conditioning(self):
        with tempfile.TemporaryDirectory() as directory:
            audio=Path(directory)/'ref.wav';audio.write_bytes(b'fixture')
            model=SimpleNamespace(create_voice_clone_prompt=Mock(side_effect=[object(),object()]))
            cache=VoicePromptCache()
            first,state=cache.get(model,audio,'reference text')
            second,state2=cache.get(model,audio,'reference text')
            self.assertIs(first,second)
            self.assertEqual((state,state2),('miss','hit'))
            self.assertEqual(model.create_voice_clone_prompt.call_count,1)
            self.assertEqual(list(Path(directory).iterdir()),[audio])

    def test_reference_text_audio_and_model_changes_invalidate(self):
        with tempfile.TemporaryDirectory() as directory:
            audio=Path(directory)/'ref.wav';audio.write_bytes(b'fixture')
            model=SimpleNamespace(create_voice_clone_prompt=Mock(side_effect=lambda **kw:object()))
            cache=VoicePromptCache()
            old,_=cache.get(model,audio,'old')
            changed,_=cache.get(model,audio,'new')
            self.assertIsNot(old,changed);self.assertEqual(len(cache),1)
            audio.write_bytes(b'updated reference, different length')
            newer,state=cache.get(model,audio,'new')
            self.assertEqual(state,'miss');self.assertIsNot(changed,newer);self.assertEqual(len(cache),1)
            other=SimpleNamespace(create_voice_clone_prompt=Mock(return_value=object()))
            _,state=cache.get(other,audio,'new')
            self.assertEqual(state,'miss');self.assertEqual(len(cache),1)

    def test_lru_bounded_bypass_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            files=[Path(directory)/f'{i}.wav' for i in range(3)]
            for file in files:file.write_bytes(b'fixture')
            model=SimpleNamespace(create_voice_clone_prompt=Mock(side_effect=lambda **kw:object()))
            cache=VoicePromptCache(capacity=2)
            for file in files:cache.get(model,file,'text')
            self.assertEqual(len(cache),2)
            _,state=cache.get(model,files[0],'text')
            self.assertEqual(state,'miss')
            _,state=cache.get(model,files[0],'text',enabled=False)
            self.assertEqual(state,'bypass');self.assertEqual(len(cache),2)
            cache.clear();self.assertEqual(len(cache),0)

    def test_failed_preparation_is_not_cached(self):
        with tempfile.TemporaryDirectory() as directory:
            audio=Path(directory)/'ref.wav';audio.write_bytes(b'fixture')
            model=SimpleNamespace(create_voice_clone_prompt=Mock(side_effect=RuntimeError('fixture')))
            cache=VoicePromptCache()
            with self.assertRaises(RuntimeError):cache.get(model,audio,'text')
            self.assertEqual(len(cache),0)


if __name__ == '__main__':unittest.main()
