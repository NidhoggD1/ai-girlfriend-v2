"""Actual sidecar API with fake model; no GPU, network, real voice or playback."""
import importlib.util
from pathlib import Path
import tempfile
import sys
from types import SimpleNamespace
from unittest.mock import patch
import numpy as np
from fastapi.testclient import TestClient

ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('tts_sidecar_cache_probe',ROOT/'app/omnivoice/server.py')
server=importlib.util.module_from_spec(spec);sys.modules[spec.name]=server;spec.loader.exec_module(server)


class FakeModel:
    sampling_rate=16000
    def __init__(self):self.prepared=[];self.generated=[]
    def create_voice_clone_prompt(self,**kwargs):
        value=SimpleNamespace(**kwargs);self.prepared.append(value);return value
    def generate(self,**kwargs):
        self.generated.append(kwargs);return [np.zeros(1600,dtype=np.float32)]


def main():
    with tempfile.TemporaryDirectory() as directory:
        server._voices_dir=Path(directory)
        voice=Path(directory)/'fixture';voice.mkdir()
        (voice/'ref_audio.wav').write_bytes(b'not-a-real-recording')
        text=voice/'ref_text.txt';text.write_text('参考文本。',encoding='utf-8')
        server._default_voice='fixture';server._default_speed=.85
        server._active_file=Path(directory)/'.active'
        server._prompt_cache.clear();model=FakeModel()
        with patch.object(server,'_load_model',return_value=model), TestClient(server.app) as client:
            a=client.post('/tts',json={'text':'第一段文字。'})
            b=client.post('/tts',json={'text':'完全不同的下一段。','speed':1.0})
            assert a.status_code==b.status_code==200
            assert a.headers['X-TTS-Reference-Cache']=='miss'
            assert b.headers['X-TTS-Reference-Cache']=='hit'
            assert len(model.prepared)==1 and len(model.generated)==2
            assert model.generated[0]['voice_clone_prompt'] is model.generated[1]['voice_clone_prompt']
            assert model.generated[1]['text']=='完全不同的下一段。' and model.generated[1]['speed']==1.0
            assert 'ref_audio' not in model.generated[1]
            text.write_text('更新的参考文本。',encoding='utf-8')
            c=client.post('/tts',json={'text':'第三段。'})
            assert c.headers['X-TTS-Reference-Cache']=='miss' and len(model.prepared)==2
            d=client.post('/tts',json={'text':'旁路验证。','reference_cache':False})
            assert d.headers['X-TTS-Reference-Cache']=='bypass' and len(model.prepared)==3
            with patch.dict(server.os.environ,{'OMNIVOICE_PROMPT_CACHE':'0'}):
                e=client.post('/tts',json={'text':'关闭缓存。'})
                assert e.headers['X-TTS-Reference-Cache']=='bypass'
            assert client.post('/tts',json={'text':' '}).status_code==400
            assert client.get('/health').json()['voice_prompt_cache_entries']==1
            assert client.post('/memory/trim',json={}).status_code==422
            assert client.post('/memory/trim',json={'confirm':'project-tts-idle-cache'}).json()['weights_unloaded'] is False
        server._prompt_cache.clear()
        legacy=SimpleNamespace(sampling_rate=16000,generate=lambda **kw:[np.zeros(1600,dtype=np.float32)])
        with patch.object(server,'_load_model',return_value=legacy), TestClient(server.app) as client:
            assert client.post('/tts',json={'text':'兼容旧接口。'}).headers['X-TTS-Reference-Cache']=='unsupported'
        # No real torch/GPU operation: verify thresholds, active-generation
        # exclusion, one trim per idle period, and retained live allocations.
        values={'allocated':100*1024**2,'reserved':1000*1024**2,'trimmed':0}
        def empty():values['reserved']=values['allocated'];values['trimmed']+=1
        cuda=SimpleNamespace(memory_allocated=lambda device:values['allocated'],
                             memory_reserved=lambda device:values['reserved'],empty_cache=empty)
        fake_torch=SimpleNamespace(cuda=cuda)
        with patch.dict(server.sys.modules,{'torch':fake_torch}), \
             patch.object(server,'_model',SimpleNamespace(device='cuda:0')), \
             patch.object(server,'_last_generation_end',100.0), \
             patch.object(server,'_last_idle_trim_generation',None):
            assert server._idle_trim_once(now=159) is None
            server._generation_lock.acquire()
            try:assert server._idle_trim_once(now=161) is None
            finally:server._generation_lock.release()
            result=server._idle_trim_once(now=161)
            assert result['released_mib']==900 and not result['weights_unloaded']
            assert values['allocated']==100*1024**2 and values['trimmed']==1
            assert server._idle_trim_once(now=300) is None
    print('Actual TTS API: shared conditioning not speech, voice update invalidation, bypass/env disable, speed and legacy fallback: PASS')


if __name__=='__main__':main()
