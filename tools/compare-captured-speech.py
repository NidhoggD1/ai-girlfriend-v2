"""Local-only ASR comparison on explicitly captured human test clips. No chat calls."""
import argparse
import json
from pathlib import Path
import re
import time
import numpy as np
import soundfile as sf
import torch
from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor

ROOT=Path(__file__).resolve().parents[1]
def norm(text):return re.sub(r'[^\w]','',text.lower())
def distance(a,b):
    row=list(range(len(b)+1))
    for i,x in enumerate(a,1):
        nextrow=[i]
        for j,y in enumerate(b,1):nextrow.append(min(nextrow[-1]+1,row[j]+1,row[j-1]+(x!=y)))
        row=nextrow
    return row[-1]

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--session',required=True);args=parser.parse_args()
    if not re.fullmatch('[a-f0-9]{32}',args.session):raise SystemExit('Invalid capture session')
    directory=ROOT/'runtime/speech-capture'/args.session
    clips=sorted([(p,json.loads(p.with_suffix('.json').read_text(encoding='utf-8'))) for p in directory.glob('*.wav')],key=lambda x:x[1]['created'])
    reference_file=directory/'planned-phrases.json'
    if not reference_file.exists():reference_file=directory.parent/'planned-phrases.json'
    planned=json.loads(reference_file.read_text(encoding='utf-8'))['phrases']
    if len(clips)!=len(planned):raise SystemExit('Clip count differs from script count; manually map clips before scoring')
    path=ROOT/'AI-Girlfriend-Models/stt/whisper-large-v3-turbo'
    processor=AutoProcessor.from_pretrained(path,local_files_only=True)
    model=AutoModelForSpeechSeq2Seq.from_pretrained(path,torch_dtype=torch.float16,local_files_only=True).to('cuda').eval()
    prompt=processor.get_prompt_ids('普通话，简体中文。术语：Dot、GPT、DeepSeek、API、本地模型、语音识别。',return_tensors='pt').to('cuda')
    profiles=[('zh_greedy',{'language':'zh','num_beams':1}),('auto_greedy',{'num_beams':1}),
              ('zh_beam3',{'language':'zh','num_beams':3}),('auto_beam3',{'num_beams':3}),
              ('zh_glossary_greedy',{'language':'zh','num_beams':1,'prompt_ids':prompt}),
              ('zh_glossary_beam3',{'language':'zh','num_beams':3,'prompt_ids':prompt})]
    rows=[];quality=[]
    for index,((file,metadata),reference) in enumerate(zip(clips,planned),1):
        audio,sr=sf.read(file,dtype='float32');assert sr==16000 and audio.ndim==1 and np.isfinite(audio).all()
        rms=float(np.sqrt(np.mean(audio**2)))
        quality.append({'clip':index,'file':str(file),'seconds':round(len(audio)/sr,3),'rms':round(rms,5),'peak':round(float(np.max(np.abs(audio))),5),'clipped_percent':round(float(np.mean(np.abs(audio)>=.995))*100,3),'captured_transcript':metadata['transcript'],'turn_id':metadata['turn_id'],'revision':metadata['revision']})
        features=processor(audio,sampling_rate=sr,return_tensors='pt').input_features.to('cuda',dtype=torch.float16)
        for name,kwargs in profiles:
            # Reset auto mode on each request; a preceding zh request mutates generation_config.
            cfg=model.generation_config.from_dict(model.generation_config.to_dict())
            cfg.language=None;cfg.task=None;cfg.forced_decoder_ids=None
            times=[]
            for repeat in range(3):
                started=time.perf_counter()
                with torch.inference_mode():
                    ids=model.generate(features,generation_config=cfg,task='transcribe',max_new_tokens=256,do_sample=False,**kwargs)
                text=processor.batch_decode(ids,skip_special_tokens=True)[0].strip()
                times.append(round((time.perf_counter()-started)*1000))
            row={'clip':index,'profile':name,'script_reference':reference,'text':text,'edit_errors_against_script':distance(norm(reference),norm(text)),'reference_characters':len(norm(reference)),'median_ms':sorted(times)[1]}
            rows.append(row);print(json.dumps(row,ensure_ascii=True),flush=True)
    summary={}
    for name,_ in profiles:
        subset=[r for r in rows if r['profile']==name]
        summary[name]={'script_CER':round(sum(r['edit_errors_against_script'] for r in subset)/sum(r['reference_characters'] for r in subset),4),'mean_median_ms':round(sum(r['median_ms'] for r in subset)/len(subset)),
                       'english_terms_preserved':all(term in re.sub(r'[\s-]','',row['text']).lower() for row in subset
                           for term in ('dot','gpt','deepseek','api','minimax') if term in row['script_reference'].lower())}
    result={'human_audio':True,'model':'whisper-large-v3-turbo','device':'cuda','references_are_unverified_scripts':True,'note':'CER is provisional until actual spoken words are confirmed; no subjective audio listening performed; post-VAD clips cannot prove microphone onset was retained','quality':quality,'rows':rows,'summary':summary}
    (directory/'comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary),flush=True)
if __name__=='__main__':main()
