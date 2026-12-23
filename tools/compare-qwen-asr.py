"""Offline Qwen3-ASR vs saved Whisper results on consented, unchanged human WAVs.

Use runtime/asr-compare-env, never the production Whisper/OmniVoice environments.
"""
import os
os.environ['HF_HUB_OFFLINE']='1'
os.environ['TRANSFORMERS_OFFLINE']='1'
import argparse
import importlib.metadata
import json
from pathlib import Path
import re
import time
import torch
from transformers import AutoProcessor, AutoModelForMultimodalLM

ROOT=Path(__file__).resolve().parents[1]
def norm(text):return re.sub(r'[^\w]','',text.lower())
def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nxt=[i]
        for j,y in enumerate(b,1):nxt.append(min(nxt[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nxt
    return row[-1]

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--sessions',nargs='+',required=True);args=parser.parse_args()
    cases=[]
    for sid in args.sessions:
        if not re.fullmatch('[a-f0-9]{32}',sid):raise ValueError('Invalid session')
        directory=ROOT/'runtime/speech-capture'/sid
        scripts=json.loads((directory/'planned-phrases.json').read_text(encoding='utf-8'))['phrases']
        clips=sorted([(p,json.loads(p.with_suffix('.json').read_text(encoding='utf-8'))) for p in directory.glob('*.wav')],key=lambda x:x[1]['created'])
        if len(clips)!=len(scripts):raise ValueError('Expected script/clip mapping must be reviewed')
        for index,((path,metadata),script) in enumerate(zip(clips,scripts),1):
            cases.append({'session':sid,'clip':index,'file':str(path),'script_reference':script})
    model_path=ROOT/'AI-Girlfriend-Models/stt/qwen3-asr-0.6b-hf'
    processor=AutoProcessor.from_pretrained(model_path,local_files_only=True,trust_remote_code=False)
    torch.cuda.reset_peak_memory_stats()
    model=AutoModelForMultimodalLM.from_pretrained(model_path,local_files_only=True,trust_remote_code=False,
             dtype=torch.bfloat16,device_map='cuda',attn_implementation='sdpa').eval()
    profiles=[('qwen_auto',{}),('qwen_zh',{'language':'Chinese'})]
    # Warm-up reported separately, never folded into steady-state latency.
    started=time.perf_counter()
    inputs=processor.apply_transcription_request(audio=cases[0]['file']).to(model.device,model.dtype)
    with torch.inference_mode():model.generate(**inputs,max_new_tokens=256,do_sample=False)
    torch.cuda.synchronize();warmup_ms=round((time.perf_counter()-started)*1000)
    rows=[]
    for case in cases:
        for name,kwargs in profiles:
            times=[];texts=[]
            for _ in range(3):
                torch.cuda.synchronize();started=time.perf_counter()
                inputs=processor.apply_transcription_request(audio=case['file'],**kwargs).to(model.device,model.dtype)
                with torch.inference_mode():output=model.generate(**inputs,max_new_tokens=256,do_sample=False)
                generated=output[:,inputs['input_ids'].shape[1]:]
                parsed=processor.decode(generated,return_format='parsed')[0]
                torch.cuda.synchronize();times.append(round((time.perf_counter()-started)*1000));texts.append(parsed['transcription'].strip())
            text=texts[-1];reference=case['script_reference']
            row={**case,'profile':name,'text':text,'language':parsed['language'],'all_run_texts':texts,'median_ms':sorted(times)[1],
                 'edit_errors_against_script':distance(norm(reference),norm(text)),'reference_characters':len(norm(reference))}
            rows.append(row);print(json.dumps(row,ensure_ascii=True),flush=True)
    summary={}
    for name,_ in profiles:
        subset=[r for r in rows if r['profile']==name]
        summary[name]={'provisional_script_CER':round(sum(r['edit_errors_against_script'] for r in subset)/sum(r['reference_characters'] for r in subset),4),
                       'mean_median_ms':round(sum(r['median_ms'] for r in subset)/len(subset))}
    result={'model':'Qwen/Qwen3-ASR-0.6B-hf','revision':json.loads((ROOT/'runtime/qwen-asr-install.json').read_text())['revision'],
            'device':torch.cuda.get_device_name(0),'dtype':'bfloat16','transformers':importlib.metadata.version('transformers'),
            'torch':torch.__version__,'warmup_ms':warmup_ms,'peak_allocated_GiB':round(torch.cuda.max_memory_allocated()/1024**3,2),
            'peak_reserved_GiB':round(torch.cuda.max_memory_reserved()/1024**3,2),'audio_uploaded':False,'chat_memory_modified':False,
            'references_are_unverified_scripts':True,'timing_note':'Local independent runs; not a simultaneous controlled end-to-end timing comparison with Whisper',
            'summary':summary,'rows':rows}
    out=ROOT/'runtime/qwen-asr-comparison.json';out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'summary':summary,'peak_allocated_GiB':result['peak_allocated_GiB'],'report':str(out)}),flush=True)
if __name__=='__main__':main()
