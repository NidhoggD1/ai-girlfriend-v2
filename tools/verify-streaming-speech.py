"""Voice environment unit checks: no microphone/model/network calls."""
from pathlib import Path
import sys
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app/speech-to-speech/src'))
from speech_to_speech.LLM.sentence_tokenizer import take_ready_speech
from speech_to_speech.LLM.base_openai_compatible_language_model import (
    BaseOpenAICompatibleHandler,TextDelta,StreamTick,_GenState)
from speech_to_speech.pipeline.cancel_scope import CancelScope

assert take_ready_speech('第一句话已经可以播放了。',first=True)==(['第一句话已经可以播放了。'],'')
assert take_ready_speech('请不要',first=True)==([],'请不要')
assert take_ready_speech('请不要立刻创建这个任务。',first=True)==(['请不要立刻创建这个任务。'],'')
text='这句话比较长所以需要先解释一下当前的情况，然后再继续补充后面的内容'
ready,tail=take_ready_speech(text,first=True)
assert len(ready)==1 and ready[0].endswith('，') and ''.join(ready)+tail==text
assert take_ready_speech('GPT 3.5',first=True)==([],'GPT 3.5')

class Handler(BaseOpenAICompatibleHandler):
    def warmup(self,*a):pass
    def _build_compaction_generate_fn(self,*a):pass
    def _serialize(self,*a):pass
    def _request(self,*a):pass
    def _iter_stream_events(self,*a):pass
    def _iter_response_events(self,*a):pass
    def _build_optional_kwargs(self,*a):pass

# Bypass setup, which would create an API client; exercise the actual consumer.
handler=Handler.__new__(Handler)
handler.cancel_scope=CancelScope();handler.speculative_turns=None;handler.stream_batch_sentences=1
handler._chunk=lambda turn,**kw:kw
turn=SimpleNamespace(gen=0,turn_id='t',turn_revision=0,wants_audio=True)
def events():
    yield TextDelta(text='第一句话已经可以播放了。')
    raise AssertionError('Consumer waited for next sentence instead of returning first clause')
it=handler._consume_streaming(events(),_GenState(),turn)
first=next(it);assert first['text']=='第一句话已经可以播放了。';it.close()
handler.cancel_scope.cancel()
assert list(handler._consume_streaming(iter([StreamTick()]),_GenState(),turn))==[]
print('First complete Chinese clause emitted before next token; heartbeat cancellation and semantic boundaries: PASS')
