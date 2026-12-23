"""Real local LLM -> incremental clause -> real TTS, using isolated history only."""
import asyncio
import io
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import time
import wave
import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app'),str(ROOT/'app/speech-to-speech/src')]
from owned_process import OwnedProcess
from speech_to_speech.LLM.sentence_tokenizer import take_ready_speech
OUT=ROOT/'runtime/stream-acceptance';OUT.mkdir(exist_ok=True)
BOOTSTRAP='''
import sys
from pathlib import Path
sys.path[:0]=[sys.argv[1],str(Path(sys.argv[1]).parent)]
import server,uvicorn
from long_term_memory import MemoryStore,LocalEmbeddings
home=Path(sys.argv[2])
server._cfg={'backend':'native','native_home':str(home),'routing_home':str(home/'tasks'),'routing_enabled':False}
server._store=MemoryStore(home/'memory.sqlite',LocalEmbeddings(home/'missing'))
import ui.server as ui
ui.DSH_BRIDGE_URL='http://127.0.0.1:'+sys.argv[3]+'/v1'
ui.active_llm_provider=lambda:{'id':'isolated-local','label':'isolated-local','model':sys.argv[4],'base_url':'http://127.0.0.1:11434/v1','auth_mode':'none'}
ui.lipsync_enabled=lambda:False
ui._affinity_opening_pending=False
counts=[]
ui.affinity.record_turn=lambda:counts.append(1)
@server.app.get('/test-proxy-count')
def proxy_count():return {'count':len(counts)}
server.app.mount('/proxy',ui.app)
uvicorn.run(server.app,host='127.0.0.1',port=int(sys.argv[3]),log_level='error')
'''

async def main():
    config=json.loads((ROOT/'app/heygem-data/llm-provider.json').read_text(encoding='utf-8'))
    provider=next(p for p in config['providers'] if p['id']==config['active'])
    assert provider['base_url']=='http://127.0.0.1:11434/v1' and provider.get('auth_mode')=='none','Opt-in local-only test'
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    url=f'http://127.0.0.1:{port}'
    headers={'X-Upstream-Base-Url':provider['base_url'],'X-Upstream-Auth-Mode':'none','X-Companion-Output-Mode':'voice-only'}
    report={'local_model':provider['model'],'production_memory_modified':False,'physical_speaker_verified':False,'avatar_verified':False,'through_ui_proxy':True}
    chat_url=url+'/proxy/api/llm/v1/chat/completions'
    with tempfile.TemporaryDirectory(prefix='stream-acceptance-') as directory, (OUT/'isolated-bridge.log').open('wb') as log:
        home=Path(directory)
        child=OwnedProcess([str(ROOT/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')),
            '-u','-c',BOOTSTRAP,str(ROOT/'app/dsh-bridge'),directory,str(port),provider['model']],cwd=ROOT,
            env=dict(os.environ,PYTHONIOENCODING='utf-8'),stdout=log,stderr=log)
        try:
            async with httpx.AsyncClient(timeout=150,trust_env=False) as client:
                for _ in range(100):
                    try:
                        if (await client.get(url+'/health',timeout=1)).is_success:break
                    except httpx.HTTPError:pass
                    await asyncio.sleep(.2)
                else:raise RuntimeError('Isolated bridge not ready')
                warm=await client.post(provider['base_url']+'/chat/completions',json={'model':provider['model'],
                    'stream':False,'reasoning_effort':'none','max_tokens':8,'messages':[{'role':'user','content':'只回答：就绪。'}]})
                warm.raise_for_status()
                started=time.perf_counter();buffer='';answer='';tts_task=None;done=False
                async def synthesize(text):
                    report['first_tts_started_ms']=round((time.perf_counter()-started)*1000)
                    r=await client.post('http://127.0.0.1:8791/tts',json={'text':text});r.raise_for_status()
                    report['first_audio_ready_ms']=round((time.perf_counter()-started)*1000)
                    with wave.open(io.BytesIO(r.content)) as wav:
                        assert wav.getframerate()==16000 and wav.getnchannels()==1
                        report['first_audio_seconds']=round(wav.getnframes()/wav.getframerate(),2)
                    (OUT/'first-clause.wav').write_bytes(r.content)
                payload={'model':provider['model'],'stream':True,'max_tokens':1200,'temperature':0,
                    'messages':[{'role':'system','content':'你是软件验收助手。严格遵守用户要求，使用简洁中文，每句句末使用中文句号。'},
                    {'role':'user','content':'请详细用十六个独立短句介绍语音对话的处理流程，每句十五到三十字，不要编号，不要合并句子，直接从声音采集开始。必须讲完十六句。'}]}
                async with client.stream('POST',chat_url,headers=headers,json=payload) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        if not line.startswith('data: '):continue
                        if line=='data: [DONE]':done=True;break
                        frame=json.loads(line[6:])
                        if frame.get('error'):raise RuntimeError(frame['error']['message'])
                        text=frame['choices'][0]['delta'].get('content','')
                        if text:
                            report.setdefault('first_text_ms',round((time.perf_counter()-started)*1000))
                            answer+=text;buffer+=text
                            if tts_task is None:
                                ready,tail=take_ready_speech(buffer,first=True)
                                if ready:
                                    report['first_clause']=ready[0]
                                    tts_task=asyncio.create_task(synthesize(ready[0]));buffer=tail
                report['llm_done_ms']=round((time.perf_counter()-started)*1000)
                assert done and tts_task is not None
                await tts_task
                history=json.loads((home/'conversation.json').read_text(encoding='utf-8'))
                assert len(history['turns'])==1 and history['turns'][0]['assistant']==answer
                report['completed_turn_saved_once']=True;report['answer']=answer
                report['tts_started_before_llm_done']=report['first_tts_started_ms']<report['llm_done_ms']
                report['audio_ready_before_llm_done']=report['first_audio_ready_ms']<report['llm_done_ms']
                assert report['tts_started_before_llm_done']
                # Close a genuine long model stream after its first text, then
                # verify partial output never advances the durable conversation.
                cancel_started=None
                async with client.stream('POST',chat_url,headers=headers,json={
                    'model':provider['model'],'stream':True,'max_tokens':1200,
                    'messages':[{'role':'user','content':'这是取消验收，请详细用二十个句子说明流式音频的工程设计。'}]}) as r:
                    r.raise_for_status()
                    async for line in r.aiter_lines():
                        if line.startswith('data: {'):
                            frame=json.loads(line[6:])
                            if frame.get('choices',[{}])[0].get('delta',{}).get('content'):
                                cancel_started=time.perf_counter();break
                for _ in range(100):
                    journal=home/'stream-incomplete.json'
                    if journal.exists():break
                    await asyncio.sleep(.05)
                else:raise RuntimeError('Cancelled stream did not close promptly')
                report['cancel_audit_visible_ms']=round((time.perf_counter()-cancel_started)*1000)
                assert len(json.loads((home/'conversation.json').read_text(encoding='utf-8'))['turns'])==1
                report['cancelled_partial_not_committed']=True
                report['incomplete_audit']=json.loads(journal.read_text(encoding='utf-8'))['turns'][-1]['status']
                assert (await client.get(url+'/test-proxy-count')).json()['count']==1
                report['cancelled_stream_did_not_increment_affinity']=True
                # Reset ONLY this temporary bridge, then compare the old serial
                # schedule using the same prompt and temperature (not user history).
                (await client.post(url+'/reset')).raise_for_status()
                baseline_started=time.perf_counter()
                serial=await client.post(chat_url,headers=headers,json={**payload,'stream':False})
                serial.raise_for_status();serial_text=serial.json()['choices'][0]['message']['content']
                report['serial_llm_done_ms']=round((time.perf_counter()-baseline_started)*1000)
                ready,_=take_ready_speech(serial_text,first=True)
                serial_audio=await client.post('http://127.0.0.1:8791/tts',json={'text':ready[0]})
                serial_audio.raise_for_status()
                report['serial_first_audio_ready_ms']=round((time.perf_counter()-baseline_started)*1000)
                report['serial_same_first_clause']=ready[0]==report['first_clause']
                report['serial_same_full_answer']=serial_text==answer
                report['observed_audio_ready_saving_ms']=report['serial_first_audio_ready_ms']-report['first_audio_ready_ms']
                report['timing_caveat']='One warm local long-answer sample; serial follows streaming so prompt caching/background GPU load may differ; excludes microphone, VAD and physical playback.'
                print(json.dumps(report,ensure_ascii=True),flush=True)
                (OUT/'live-result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        finally:child.stop()

if __name__=='__main__':asyncio.run(main())
