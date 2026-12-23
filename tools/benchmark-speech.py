"""Synthetic, repeatable STT A/B. No chat requests, user recordings or memory edits."""
import io, json, re, time
from pathlib import Path
import sys
import httpx
import numpy as np
import soundfile as sf
import torch
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'runtime/speech-benchmark'; OUT.mkdir(parents=True,exist_ok=True)
PHRASES = ['这是第一轮语音测试，请告诉我你听到了什么，简短回答。',
           '这是第二轮语音闭环测试，请只回复第二轮语音回传成功，不要执行其他任务。',
           '先不要转发给 Dot，等我确认之后再发送。',
           '本地模型负责日常聊天，复杂任务交给 Dot，DeepSeek API 作为备用。']
GLOSSARY = '普通话，简体中文。术语：Dot、GPT、DeepSeek、API、本地模型、语音识别。'
def normalized(text): return re.sub(r'[^\w]','',text.lower())
def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]

def main():
    with httpx.Client(timeout=120,trust_env=False) as c:
        for i,text in enumerate(PHRASES):
            path=OUT/f'fixture-{i}.wav'
            if not path.exists():
                r=c.post('http://127.0.0.1:8791/tts',json={'text':text});r.raise_for_status();path.write_bytes(r.content)
    device='cuda' if torch.cuda.is_available() else 'cpu'
    dtype=torch.float16 if device=='cuda' else torch.float32
    path=ROOT/'AI-Girlfriend-Models/stt/whisper-large-v3-turbo'
    processor=AutoProcessor.from_pretrained(path,local_files_only=True)
    model=AutoModelForSpeechSeq2Seq.from_pretrained(path,torch_dtype=dtype,local_files_only=True).to(device).eval()
    prompt=processor.get_prompt_ids(GLOSSARY,return_tensors='pt').to(device)
    rows=[]
    for i,text in enumerate(PHRASES):
        audio,sr=sf.read(OUT/f'fixture-{i}.wav',dtype='float32');assert sr==16000
        features=processor(audio,sampling_rate=sr,return_tensors='pt').input_features.to(device,dtype=dtype)
        for name,kwargs in [('baseline',{'num_beams':1}),('beam3',{'num_beams':3}),('glossary',{'num_beams':3,'prompt_ids':prompt})]:
            times=[]
            for _ in range(3):
                started=time.perf_counter()
                with torch.inference_mode(): ids=model.generate(features,language='zh',task='transcribe',max_new_tokens=256,do_sample=False,**kwargs)
                transcript=processor.batch_decode(ids,skip_special_tokens=True)[0].strip()
                times.append(round((time.perf_counter()-started)*1000))
            a,b=normalized(text),normalized(transcript)
            row={'fixture':i,'profile':name,'expected':text,'transcript':transcript,'edit_errors':distance(a,b),'characters':len(a),'median_ms':sorted(times)[1]}
            rows.append(row);print(json.dumps(row,ensure_ascii=True),flush=True)
    result={'synthetic_only':True,'device':device,'rows':rows,'summary':{}}
    for name in ('baseline','beam3','glossary'):
        subset=[r for r in rows if r['profile']==name]
        result['summary'][name]={'cer':round(sum(r['edit_errors'] for r in subset)/sum(r['characters'] for r in subset),4),'mean_median_ms':round(sum(r['median_ms'] for r in subset)/len(subset))}
    (OUT/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result['summary']),flush=True)
if __name__=='__main__':main()
