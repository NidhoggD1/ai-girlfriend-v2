"""Run with the voice interpreter; no models, microphone, network or user data."""
from pathlib import Path
import sys
from types import SimpleNamespace
from threading import Event
from unittest.mock import Mock, patch
import numpy as np
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app/speech-to-speech/src'))
from speech_to_speech.LLM.sentence_tokenizer import sent_tokenize
from speech_to_speech.STT.whisper_stt_handler import WhisperSTTHandler
from speech_to_speech.TTS.omnivoice_handler import OmniVoiceTTSHandler
from speech_to_speech.pipeline.cancel_scope import CancelScope

assert sent_tokenize('第一句。第二句正在说') == ['第一句。','第二句正在说']
assert sent_tokenize('他说：“你好。”接着说话。') == ['他说：“你好。”','接着说话。']
assert sent_tokenize('你好！？这是 GPT 3.5 的版本。') == ['你好！？','这是 GPT 3.5 的版本。']
assert sent_tokenize('Hello world. Another sentence.') == ['Hello world.','Another sentence.']
assert ''.join(sent_tokenize('这是没有句号的长句'))=='这是没有句号的长句'
stt=WhisperSTTHandler.__new__(WhisperSTTHandler);stt.last_language='zh';stt.model=Mock()
for audio in [np.zeros(16000,dtype=np.float32), np.array([np.nan],dtype=np.float32),np.array([],dtype=np.float32)]:
    result=list(stt.process(SimpleNamespace(audio=audio,turn_id='t',turn_revision=0,created_at_s=1.0)))
    assert len(result)==1 and result[0].text=='' and result[0].turn_id=='t'
stt.model.generate.assert_not_called()
import torch
with patch('speech_to_speech.STT.whisper_stt_handler.AutoProcessor.from_pretrained') as load_processor, \
     patch('speech_to_speech.STT.whisper_stt_handler.AutoModelForSpeechSeq2Seq.from_pretrained') as load_model, \
     patch.object(WhisperSTTHandler,'warmup'):
    load_processor.return_value.get_prompt_ids.return_value=torch.tensor([1,2])
    probe=WhisperSTTHandler.__new__(WhisperSTTHandler)
    original={'num_beams':1}
    probe.setup(model_name='test',device='cpu',torch_dtype='float32',language='zh',initial_prompt='Dot、API',gen_kwargs=original)
    assert probe.gen_kwargs['prompt_ids'].tolist()==[1,2]
    assert original=={'num_beams':1}
    load_processor.return_value.get_prompt_ids.assert_called_once_with('Dot、API',return_tensors='pt')
stt.start_language='zh';stt.gen_kwargs={};stt.processor=Mock()
stt.prepare_model_inputs=Mock(return_value=torch.zeros(1))
def generate(*args,**kwargs):
    assert torch.is_inference_mode_enabled()
    return torch.tensor([[1,2]])
stt.model.generate.side_effect=generate
stt.processor.batch_decode.return_value=['好']
spoken=list(stt.process(SimpleNamespace(audio=np.ones(2400,dtype=np.float32)*.01,turn_id='short',turn_revision=0,created_at_s=1.0)))
assert len(spoken)==1 and spoken[0].text=='好'  # No duration/word blacklist.
tts=OmniVoiceTTSHandler.__new__(OmniVoiceTTSHandler);tts.stop_event=Event();tts.cancel_scope=CancelScope();tts.speculative_turns=None;tts.blocksize=1024
generation=tts.cancel_scope.generation
def synth(text):
    tts.cancel_scope.cancel()
    return np.ones(1024,dtype=np.int16)
tts._synthesize=Mock(side_effect=synth)
request=SimpleNamespace(text='这是第一句话。这里是第二句话。',response=None,runtime_config=None,turn_id='t',turn_revision=0,cancel_generation=generation)
assert list(tts.process(request))==[]
assert tts._synthesize.call_count==1
print('Chinese streaming boundaries, silent STT closure, and in-flight TTS cancellation: PASS')
