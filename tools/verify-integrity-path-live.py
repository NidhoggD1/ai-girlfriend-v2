"""Isolated actual UI proxy -> native SSE -> local 9B/helper -> real TTS.

Only the temporary bridge/DB/conversation are written. No browser/microphone,
Dot tasks, paid API or production memory changes. Does not play speakers.
"""
import asyncio
import argparse
import io
import json
import os
import re
from pathlib import Path
import socket
import sys
import tempfile
import wave
import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from owned_process import OwnedProcess

BOOTSTRAP='''
import sys,json
from pathlib import Path
sys.path[:0]=[sys.argv[1],str(Path(sys.argv[1]).parent)]
import server,uvicorn,native_stream
from long_term_memory import MemoryStore,LocalEmbeddings
home=Path(sys.argv[2]);port=sys.argv[3]
server._cfg={'backend':'native','native_home':str(home),'routing_home':str(home/'tasks'),'routing_enabled':False}
server._store=MemoryStore(home/'memory.sqlite',LocalEmbeddings(home/'missing'))
counts={'upstream':0,'affinity':0}
real_stream=native_stream.generate_stream
async def counted(**kwargs):
    assert kwargs['base_url']=='http://127.0.0.1:11434/v1'
    counts['upstream']+=1
    async for item in real_stream(**kwargs):yield item
native_stream.generate_stream=counted
import ui.server as ui
ui.DSH_BRIDGE_URL='http://127.0.0.1:'+port+'/v1'
ui.active_llm_provider=lambda:{'id':'isolated-local','label':'isolated-local','model':'qwen3.5:9b','base_url':'http://127.0.0.1:11434/v1','auth_mode':'none'}
ui.lipsync_enabled=lambda:False
ui._affinity_opening_pending=False
def affinity():counts['affinity']+=1
ui.affinity.record_turn=affinity
@server.app.get('/probe/state')
def state():
    p=home/'conversation.json'
    return {**counts,'turns':len(json.loads(p.read_text(encoding='utf-8'))['turns']) if p.exists() else 0}
server.app.mount('/proxy',ui.app)
uvicorn.run(server.app,host='127.0.0.1',port=int(port),log_level='error')
'''

async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--delivery',action='store_true')
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    out=ROOT/'runtime/reply-quality/integrity';out.mkdir(parents=True,exist_ok=True)
    report={'through_actual_ui_proxy':True,'temporary_history_only':True,'production_memory_modified':False,
            'paid_api_called':False,'dot_called':False,'physical_audio_playback_verified':False,'results':[]}
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    async with httpx.AsyncClient(trust_env=False,timeout=120) as client:
        current=await client.get('http://127.0.0.1:7860/api/config');current.raise_for_status()
        persona=current.json()['systemPrompt']
        with tempfile.TemporaryDirectory(prefix='integrity-live-') as directory,(out/'live-bridge.log').open('wb') as log:
            path=Path(directory)/'conversation.json'
            path.write_text(json.dumps({'session_id':'native-integrity-live','turns':[
                {'user':'帮我写一条请假短信说明今天感冒想请一天假。',
                 'assistant':'老板，我今天感冒发烧，怕传染同事，工作已经提交给您，想请一天假。'}]},ensure_ascii=False),encoding='utf-8')
            child=OwnedProcess([str(ROOT/'.venv'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')),
                '-u','-c',BOOTSTRAP,str(ROOT/'app/dsh-bridge'),directory,str(port)],cwd=ROOT,
                env=dict(os.environ,PYTHONIOENCODING='utf-8'),stdout=log,stderr=log)
            try:
                for _ in range(100):
                    try:
                        if (await client.get(base+'/health',timeout=1)).is_success:break
                    except httpx.HTTPError:pass
                    await asyncio.sleep(.2)
                else:raise RuntimeError('Temporary bridge not ready')
                async def ask(prompt):
                    answer='';done=False
                    async with client.stream('POST',base+'/proxy/api/llm/v1/chat/completions',json={
                        'stream':True,'max_tokens':350,'messages':[{'role':'system','content':persona},{'role':'user','content':prompt}]}) as response:
                        response.raise_for_status()
                        async for line in response.aiter_lines():
                            if not line.startswith('data: '):continue
                            if line=='data: [DONE]':done=True;break
                            frame=json.loads(line[6:])
                            assert not frame.get('error'),frame
                            answer+=frame['choices'][0]['delta'].get('content','')
                    assert done
                    state=(await client.get(base+'/probe/state')).json()
                    report['results'].append({'prompt':prompt,'answer':answer,'state':state})
                    return answer,state
                draft,state=await ask('再短一点，更正式一些，只给短信正文，不补充我没有说过的事实。')
                assert not any(w in draft for w in ['发烧','传染','工作已','交接','已提交','已经提交']),draft
                model_calls=state['upstream']
                total,state=await ask('三杯饮料每杯18元再加12元配送费总共多少钱只给总价')
                assert total=='66 元',total
                assert state['upstream']==model_calls,'Verified total must not be guessed by an LLM'
                clock,state=await ask('只给时刻，不要星期几：周六上午九点四十五分开门。')
                assert clock=='09:45',clock
                assert state['upstream']==model_calls,'Explicit clock must not call the model'
                ambiguous,state=await ask('只提取时刻：9:45和10:15各开一次门。')
                assert '多个时刻' in ambiguous and '9:45' not in ambiguous and '10:15' not in ambiguous,ambiguous
                assert state['upstream']==model_calls,'Ambiguity must clarify without guessing'
                for actual in [
                    '只提取时刻,上午9点45分和10点15分各开一次门。',
                    '只提取时刻上午9点45分和10点15分各开一次门',
                ]:
                    clarification,state=await ask(actual)
                    assert clarification==ambiguous,clarification
                    assert state['upstream']==model_calls,'ASR punctuation must not change extraction path'
                workflow,state=await ask('请用一句话说明本框架实际已经启用的语音处理流程。')
                assert '语音' in workflow and ('文字' in workflow or '文本' in workflow),workflow
                assert state['turns']==8 and state['affinity']==7,state
                extra_audio=[]
                if args.delivery:
                    numbered,state=await ask('把下面三步严格按1、2、3编号，每项独占一行：打开页面、按住麦克风说话、松开等待回复。只给清单。')
                    rows=[r.strip() for r in numbered.splitlines() if r.strip()]
                    assert len(rows)==3 and all(re.match(rf'^{i}[、.．\s]',row) for i,row in enumerate(rows,1)),numbered
                    summary,state=await ask('把刚才的三步合成一句话，三个动作都保留，不增加其他步骤。')
                    assert all(word in summary for word in ('页面','麦克风','松开','回复')),summary
                    assert state['turns']==10 and state['affinity']==9,state
                    assert state['upstream']==model_calls+3,state
                    extra_audio=[('delivery-numbered',numbered)]
                report['real_tts_outputs']={}
                for name,text in [('money-total-latest',total),('clock-extracted',clock),('clock-clarification',ambiguous)]+extra_audio:
                    audio=await client.post('http://127.0.0.1:8791/tts',json={'text':text});audio.raise_for_status()
                    with wave.open(io.BytesIO(audio.content)) as wav:
                        assert wav.getframerate()==16000 and wav.getnchannels()==1
                        report['real_tts_outputs'][name]=round(wav.getnframes()/wav.getframerate(),3)
                    (out/(name+'.wav')).write_bytes(audio.content)
                report['passed']=True
            except Exception as exc:
                report['passed']=False;report['error']=str(exc);raise
            finally:
                child.stop()
                report['temporary_process_released']=child.process.poll() is not None
                result_path=args.output or out/'live-time-boundary-result.json'
                result_path.parent.mkdir(parents=True,exist_ok=True)
                result_path.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Actual UI proxy/native SSE: grounded revision, totals, clocks/clarification, single commit/affinity and real TTS: PASS')

if __name__=='__main__':asyncio.run(main())
