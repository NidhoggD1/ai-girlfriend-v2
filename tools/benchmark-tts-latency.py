"""Real loopback TTS A/B, synthesized test text only; never plays or records audio."""
import argparse
import io
import json
from pathlib import Path
from statistics import median
import time
import wave
import httpx

ROOT=Path(__file__).resolve().parents[1]
TEXTS=['明天下午晚到十五分钟，请大家先开始。',
       '先保存文件，再关闭窗口，最后检查刚才的修改。']


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--repeats',type=int,default=3)
    args=parser.parse_args()
    assert 1<=args.repeats<=5
    report=dict(real_tts=True,microphone_used=False,audio_played=False,audio_saved=False,
                paid_api_called=False,dot_called=False,results=[])
    with httpx.Client(trust_env=False,timeout=120) as client:
        health=client.get('http://127.0.0.1:8791/health');health.raise_for_status()
        report['health_before']=health.json()
        for repeat in range(args.repeats):
            for index,text in enumerate(TEXTS):
                for mode in ('bypass','cache'):
                    started=time.perf_counter()
                    response=client.post('http://127.0.0.1:8791/tts',json={'text':text,'reference_cache':mode=='cache'})
                    response.raise_for_status()
                    elapsed=(time.perf_counter()-started)*1000
                    with wave.open(io.BytesIO(response.content)) as wav:
                        assert (wav.getnchannels(),wav.getsampwidth(),wav.getframerate())==(1,2,16000)
                        duration=wav.getnframes()/wav.getframerate()
                        assert duration>0
                    row=dict(repeat=repeat+1,fixture=index,mode=mode,cache=response.headers.get('X-TTS-Reference-Cache'),
                             elapsed_ms=round(elapsed,2),audio_seconds=round(duration,3),rtf=round(elapsed/1000/duration,3))
                    for name,header in [('reference_ms','X-TTS-Reference-Ms'),('generation_ms','X-TTS-Generation-Ms')]:
                        if header in response.headers:row[name]=float(response.headers[header])
                    report['results'].append(row)
                    args.output.parent.mkdir(parents=True,exist_ok=True)
                    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                    print(row,flush=True)
        report['summary']={}
        for mode in ('bypass','cache'):
            rows=[r for r in report['results'] if r['mode']==mode]
            hits=[r for r in rows if r['cache']=='hit']
            report['summary'][mode]=dict(samples=len(rows),median_http_ms=median(r['elapsed_ms'] for r in rows),
                median_rtf=median(r['rtf'] for r in rows),cache_hits=len(hits),
                median_reference_ms=median(r['reference_ms'] for r in rows) if all('reference_ms' in r for r in rows) else None)
        report['limits']='Short synthetic samples, stochastic generation; no physical playback or perceptual quality acceptance. Cache only removes reference preprocessing.'
        args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report['summary'],ensure_ascii=False),flush=True)


if __name__=='__main__':main()
