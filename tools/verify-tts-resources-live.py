"""Owned TTS real allocator trim/recovery; no other model or app is touched."""
import argparse
import io
import json
from pathlib import Path
import time
import wave
import httpx

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--wait-idle',action='store_true');args=parser.parse_args()
    report=dict(physical_audio_playback=False,raw_recording_saved=False,paid_api_called=False,dot_called=False,
                production_memory_modified=False,scope='Own TTS CUDA allocator; not whole GPU',results=[])
    with httpx.Client(trust_env=False,timeout=120) as client:
        status=client.get('http://127.0.0.1:7861/status');status.raise_for_status();status=status.json()
        assert status['app']=='ai-assistant-desktop-v1' and Path(status['root']).resolve()==ROOT and status['owned']
        base='http://127.0.0.1:8791'
        health=client.get(base+'/health').json()
        assert Path(health['voices_dir']).resolve()==ROOT/'app/voices'
        def synth(text):
            started=time.perf_counter();response=client.post(base+'/tts',json={'text':text});response.raise_for_status()
            with wave.open(io.BytesIO(response.content)) as wav:
                assert (wav.getnchannels(),wav.getsampwidth(),wav.getframerate())==(1,2,16000)
                assert wav.getnframes()>0
            report['results'].append({'elapsed_ms':round((time.perf_counter()-started)*1000),
                                      'reference_cache':response.headers.get('X-TTS-Reference-Cache')})
        synth('这是资源回收前的语音检查。')
        before=client.get(base+'/health').json();report['before']=before
        trim=client.post(base+'/memory/trim',json={'confirm':'project-tts-idle-cache'});trim.raise_for_status()
        report['trim']=trim.json()
        after=client.get(base+'/health').json();report['after']=after
        assert after['loaded'] and not report['trim']['weights_unloaded']
        assert after['voice_prompt_cache_entries']==before['voice_prompt_cache_entries']
        if before.get('gpu_allocator'):
            assert after['gpu_allocator']['allocated_mib']==before['gpu_allocator']['allocated_mib'], 'Live weights must remain allocated'
            assert after['gpu_allocator']['reserved_mib']<=before['gpu_allocator']['reserved_mib']
        synth('回收空闲缓存以后，语音服务继续正常工作。')
        assert report['results'][-1]['reference_cache']=='hit', 'Voice conditioning must remain live'
        report['recovery_verified']=True
        current=client.get(base+'/health').json();report['after_recovery']=current
        report['idle_trim_observation']='not requested'
        if args.wait_idle:
            allocator=current.get('gpu_allocator')
            if allocator and allocator['unused_reserved_mib']>=512 and current['idle_cache_trim_seconds']>0:
                deadline=time.monotonic()+current['idle_cache_trim_seconds']+25
                initial=current['idle_cache_trim_count']
                while time.monotonic()<deadline:
                    time.sleep(3);latest=client.get(base+'/health').json()
                    if latest['idle_cache_trim_count']>initial:
                        report['idle_trim_observation']='real idle trim observed'
                        report['after_idle']=latest;break
                else:report['idle_trim_observation']='not observed before deadline; check concurrent requests/idle window'
            else:report['idle_trim_observation']='below idle reclaim threshold or CPU; no trigger expected'
        report['passed']=True
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'released_mib':report['trim']['released_mib'],'recovery_verified':True,
                      'idle_trim':report['idle_trim_observation']},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
