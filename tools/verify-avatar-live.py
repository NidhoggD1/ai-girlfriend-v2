"""Real isolated official-engine acceptance; never selects the user's avatar."""
import argparse
import io
import json
from pathlib import Path
import socket
import subprocess
import sys
import time
import uuid
import wave

import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'app'))
from wsl_process import OwnedWslProcess, linux_mount_path


def inspect_render(report):
    # Exercise the actual UI resolver: vendor returns /<code>-r.mp4, with
    # the file under /code/data/temp, not always an absolute container path.
    from ui.server import resolve_heygem_result
    data=report['last_query']['data']
    rendered=resolve_heygem_result(data['code'],data['result'])
    assert rendered and rendered.is_file(),'Renderer result not found by UI path resolver'
    subprocess.run([str(ROOT/'runtime/ffmpeg/ffmpeg.exe'),'-v','error','-i',str(rendered),'-f','null','-'],
                   capture_output=True,check=True)
    report.pop('error',None)
    report.update(render_verified=True,ui_result_resolution_verified=True,
                  render_path=str(rendered),render_bytes=rendered.stat().st_size)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--inspect-saved',action='store_true')
    parser.add_argument('--coexist',action='store_true',help='Also exercise owned local 9B and TTS with the renderer resident')
    args=parser.parse_args()
    out=ROOT/'runtime/avatar-preflight/live';out.mkdir(parents=True,exist_ok=True)
    if args.inspect_saved:
        report=json.loads((out/'report.json').read_text(encoding='utf-8'))
        assert report['last_query']['data']['status']==2
        inspect_render(report)
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
        print(json.dumps({'render_verified':True,'render_path':report['render_path'],'reused_completed_render':True}));return
    data=ROOT/'app/heygem-data';output=ROOT/'app/output'
    fixture=data/'input/technical-fixture';fixture.mkdir(parents=True,exist_ok=True);output.mkdir(exist_ok=True)
    report={'paid_api_called':False,'dot_called':False,'microphone_used':False,
            'user_avatar_selection_changed':False,'technical_fixture':'repository demo-avatar.png, not a selected production avatar'}
    with socket.socket() as s:
        if s.connect_ex(('127.0.0.1',8383))==0:raise RuntimeError('8383 occupied; refusing to adopt or stop it')
    video=fixture/'portrait.mp4';audio=fixture/'speech.wav'
    subprocess.run([str(ROOT/'runtime/ffmpeg/ffmpeg.exe'),'-y','-loop','1','-i',str(ROOT/'docs/assets/demo-avatar.png'),
        '-t','3','-r','25','-vf','scale=360:640','-c:v','libx264','-pix_fmt','yuv420p',str(video)],
        check=True,capture_output=True)
    process=None
    with (out/'engine.log').open('wb') as log,httpx.Client(trust_env=False,timeout=120) as client:
        try:
            def local_reply():
                status=client.get('http://127.0.0.1:7861/status').json()
                assert status['owned'] and Path(status['root']).resolve()==ROOT
                assert status['modelOwnership'].startswith('本面板独占启动')
                started=time.monotonic()
                response=client.post('http://127.0.0.1:11434/api/chat',json={'model':'qwen3.5:9b','stream':False,
                    'think':False,'messages':[{'role':'user','content':'请只回答：本地模型运行正常。'}],
                    'options':{'num_ctx':4096,'num_predict':32,'temperature':0}})
                response.raise_for_status();body=response.json();assert body.get('message',{}).get('content')
                return {'seconds':round(time.monotonic()-started,2),'model':body['model'],
                        'eval_count':body.get('eval_count'),'loaded_models':client.get('http://127.0.0.1:11434/api/ps').json()}
            if args.coexist:report['local_9b_before_renderer']=local_reply()
            health=client.get('http://127.0.0.1:8791/health').json()
            assert Path(health['voices_dir']).resolve()==ROOT/'app/voices'
            r=client.post('http://127.0.0.1:8791/tts',json={'text':'你好，这是数字人口型驱动的本地测试。'})
            r.raise_for_status();audio.write_bytes(r.content)
            with wave.open(io.BytesIO(r.content)) as w:report['audio_seconds']=w.getnframes()/w.getframerate()
            process=OwnedWslProcess(ROOT,['/usr/bin/python',linux_mount_path(ROOT/'app/avatar_vendor_entry.py')],stdout=log,mounts=[
                {'source':data,'target':'/code/data'}, {'source':output,'target':'/code/output'},
                {'source':ROOT/'runtime/avatar-config/config.ini','target':'/code/config/config.ini','read_only':True}])
            start=time.monotonic();deadline=start+240
            while time.monotonic()<deadline:
                if process.process.poll() is not None:raise RuntimeError('Engine exited; inspect engine.log')
                try:
                    r=client.get('http://127.0.0.1:8383/easy/query',params={'code':'readiness-probe'},timeout=2)
                    if r.status_code==200 and r.json().get('code')==10004:break
                except (httpx.HTTPError,ValueError):pass
                time.sleep(.5)
            else:raise RuntimeError('Engine API readiness timed out')
            report['api_ready']=True;report['startup_seconds']=round(time.monotonic()-start,2)
            probe="from pathlib import Path;import json; print(json.dumps([l.split()[1] for l in Path('/proc/net/tcp').read_text().splitlines()[1:] if l.split()[1].endswith(':20BF') and l.split()[3]=='0A']))"
            listeners=subprocess.run(['wsl.exe','-d',process.distro,'--user','root','--exec','/usr/bin/python','-c',probe],capture_output=True,check=True)
            report['linux_listeners']=json.loads(listeners.stdout)
            assert report['linux_listeners']==['0100007F:20BF'],report['linux_listeners']
            print(json.dumps({'api_ready':True,'startup_seconds':report['startup_seconds']}),flush=True)
            code='fixture-'+uuid.uuid4().hex
            payload={'code':code,'audio_url':'/code/data/input/technical-fixture/speech.wav',
                     'video_url':'/code/data/input/technical-fixture/portrait.mp4','chaofen':0,'watermark_switch':0,'pn':1}
            submitted=client.post('http://127.0.0.1:8383/easy/submit',json=payload).json();report['submit']=submitted
            assert submitted.get('code')==10000,submitted
            start=time.monotonic();deadline=start+600
            if args.coexist:
                report['local_9b_during_render']=local_reply()
                started=time.monotonic()
                tts=client.post('http://127.0.0.1:8791/tts',json={'text':'模型和数字人同时驻留时，语音合成测试正常。'})
                tts.raise_for_status()
                with wave.open(io.BytesIO(tts.content)) as w:assert w.getnframes()>0
                report['tts_during_render_seconds']=round(time.monotonic()-started,2)
                report['gpu_during_coexistence']=subprocess.run(['nvidia-smi','--query-gpu=memory.total,memory.used,memory.free',
                    '--format=csv,noheader'],capture_output=True,text=True,check=True).stdout.strip()
            while time.monotonic()<deadline:
                if process.process.poll() is not None:raise RuntimeError('Engine exited during render')
                result=client.get('http://127.0.0.1:8383/easy/query',params={'code':code}).json()
                report['last_query']=result
                state=result.get('data',{}).get('status')
                if state in (2,3):break
                time.sleep(1)
            else:raise RuntimeError('Render timed out')
            report['render_seconds']=round(time.monotonic()-start,2)
            assert state==2,result
            inspect_render(report)
        except BaseException as exc:
            report['error']=type(exc).__name__+': '+str(exc)
            raise
        finally:
            if process:
                process.stop();report['stop_acknowledgement']=process.state()
            (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
