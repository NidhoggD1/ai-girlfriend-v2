"""Observe genuine idle-cache reclamation, without manually calling trim."""
import argparse
import io
import json
from pathlib import Path
import time
import wave
import httpx

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args()
    report={'manual_trim_called':False,'audio_played':False,'raw_recording_saved':False,'paid_api_called':False,'dot_called':False}
    with httpx.Client(trust_env=False,timeout=120) as client:
        status=client.get('http://127.0.0.1:7861/status').json()
        assert status['app']=='ai-assistant-desktop-v1' and Path(status['root']).resolve()==ROOT and status['owned']
        base='http://127.0.0.1:8791'
        health=client.get(base+'/health').json();assert Path(health['voices_dir']).resolve()==ROOT/'app/voices'
        def synth(text):
            r=client.post(base+'/tts',json={'text':text});r.raise_for_status()
            with wave.open(io.BytesIO(r.content)) as w:
                assert (w.getnchannels(),w.getsampwidth(),w.getframerate())==(1,2,16000)
                assert w.getnframes()>0
            return r.headers.get('X-TTS-Reference-Cache')
        report['first_reference_cache']=synth('这是自动空闲缓存回收的检查，不需要进行其他操作。')
        initial=client.get(base+'/health').json();report['before_idle']=initial
        count=initial['idle_cache_trim_count'];seconds=initial['idle_cache_trim_seconds']
        report['auto_trim_observed']=False
        if initial.get('gpu_allocator',{}).get('unused_reserved_mib',0)>=512 and seconds>0:
            deadline=time.monotonic()+seconds+30
            while time.monotonic()<deadline:
                time.sleep(3);latest=client.get(base+'/health').json()
                if latest['idle_cache_trim_count']>count:
                    report['auto_trim_observed']=True;report['after_idle']=latest
                    assert latest['loaded']
                    assert latest['voice_prompt_cache_entries']==initial['voice_prompt_cache_entries']
                    report['released_reserved_mib']=round(initial['gpu_allocator']['reserved_mib']-latest['gpu_allocator']['reserved_mib'],2)
                    report['recovery_reference_cache']=synth('空闲回收后，语音合成仍然正常。')
                    report['recovery_verified']=True;break
        else:report['skip_reason']='Idle threshold not reached or CUDA unavailable; no artificial allocations used.'
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'auto_trim_observed':report['auto_trim_observed'],
                      'released_reserved_mib':report.get('released_reserved_mib'),
                      'recovery_verified':report.get('recovery_verified',False)},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
