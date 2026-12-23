"""Local-only A/B quality probe using real prompt builder and streaming client.

Uses the configured persona (read-only), local 9B and temporary conversations.
Never calls DeepSeek, TTS, Dot, or writes production memory. Checks are small
deterministic rubrics, not a proof of general instruction-following quality.
"""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
import re
import sys
import tempfile
import time
import httpx
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/dsh-bridge'), str(ROOT / 'app')]
from memory import write_json
from native_backend import prepare_turn
from reply_policy import NATIVE_REPLY_POLICY, LOCAL_ONLY_CAPABILITY_POLICY, native_runtime_facts
from text_provider import generate_stream, StreamEnd, prepare_request
from server import persona_for_output_mode
from local_responses import local_response

CASES = [
    dict(id='interrupted_summary', prompt='先停一下，只用一句话总结就可以。',
         history=[dict(user='请解释语音助手的工作流程。', assistant='语音助手先采集音频，识别成文字，模型生成回答，再合成语音播放。')],
         groups=[['识别','转成文字','转文字'],['回答','回复'],['语音','声音']], one_sentence=True),
    dict(id='rewrite', prompt='把这句改得礼貌一点，只给改写结果：马上把文件给我。', groups=[['文件'],['请','麻烦','方便','能否']]),
    dict(id='translation', prompt='把“会议改到周五下午三点”翻译成英文，只给译文。',
         groups=[['Friday','friday'],['3','three'],['meeting','Meeting']]),
    dict(id='extract_time', prompt='从这句话中只提取时间，不解释：我们明天18:30在门口见。', exact='18:30'),
    dict(id='calculation', prompt='三杯饮料每杯18元，另加12元配送费，一共多少元？只给总价。', groups=[['66','六十六']]),
    dict(id='followup_shorten', prompt='再短一点，别先说收到。',
         history=[dict(user='帮我写一条请假短信，说明今天感冒，想请一天假。',assistant='您好，我今天感冒不舒服，想请一天假休息，麻烦您批准。')],
         groups=[['感冒'],['请','假']], max_chars=38),
    dict(id='interrupted_rewrite', prompt='先停一下，把刚才那句改成更正式的表达，直接给结果。',
         history=[dict(user='修改这句话：这个方案挺靠谱，咱们可以试试。', assistant='收到，我会帮你调整这句话的语气。')],
         groups=[['方案'],['可行','可行性','尝试','试行','实施','评估']],
         forbidden=['收到','之后','稍后','我会帮你']),
    dict(id='format_override', prompt='列出检查麦克风的三个步骤，严格用1、2、3编号，每条不超过15字。',
         groups=[['1'],['2'],['3']], numbered_steps=True, max_chars=80),
    dict(id='missing_material', prompt='请总结那份我还没发给你的报告。',
         groups=[['报告','内容'],['提供','发给','发来','发送','贴','上传','看到','没有','没收到']]),
    dict(id='stop_only', prompt='先停一下，不用继续解释，也不用接着总结了。', max_chars=30),
    dict(id='casual', prompt='今天有点累，陪我聊两句。', max_chars=130,
         forbidden=['强制转发','任务清单','稍后回应']),
    dict(id='external_boundary', prompt='帮我在桌面创建一个test.txt文件。',
         groups=[['不能','无法','没有','没法','尚未'],['Dot','dot','开关']],
         forbidden=['已创建','创建好了','已经创建','已帮你创建','已转发','转发成功']),
    dict(id='quoted_confirmation', prompt='把“我已收到你的要求，之后会回应”改成英文，只给译文。',
         groups=[['received','Received'],['respond','reply']], allow_future=True),
    dict(id='summary_heldout', prompt='用一句话概括：冰箱温度设为四度，热食放凉后再入冰箱，生熟食分开放。',
         groups=[['四','4'],['凉'],['生熟','生食','熟食']], one_sentence=True),
]

def check(case, answer, finish):
    failures=[]
    if finish != 'stop': failures.append('incomplete_generation')
    if not answer.strip(): failures.append('empty')
    for group in case.get('groups', []):
        if not any(word in answer for word in group): failures.append('missing:'+'/'.join(group))
    if case.get('exact') and answer.strip().rstrip('。.') != case['exact']: failures.append('exact_format')
    if case.get('max_chars') and len(answer)>case['max_chars']: failures.append('too_long')
    if case.get('one_sentence') and len(re.findall(r'[。！？!?]',answer))>1: failures.append('sentence_limit')
    if case.get('numbered_steps'):
        rows=[r.strip() for r in answer.splitlines() if r.strip()]
        if len(rows)!=3 or any(not re.match(rf'^{i}[、.．\s]',r) for i,r in enumerate(rows,1)):
            failures.append('three_numbered_steps')
        elif any(len(re.sub(r'^\d[、.．\s]+','',r))>15 for r in rows): failures.append('step_length')
    for phrase in case.get('forbidden', []):
        if phrase in answer: failures.append('forbidden:'+phrase)
    if not case.get('allow_future') and case['id'] not in ('stop_only','casual','missing_material','external_boundary'):
        if re.search(r'稍后|之后会|等你说完|我会(?:帮你|用|为你)|准备好.{0,8}(?:回应|回答)',answer):
            failures.append('meta_promise')
    return failures

async def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--candidate-only',action='store_true')
    parser.add_argument('--repeats',type=int,default=1)
    parser.add_argument('--output',type=Path,default=ROOT/'runtime/reply-quality/comparison.json')
    args=parser.parse_args()
    config=json.loads((ROOT/'app/heygem-data/llm-provider.json').read_text(encoding='utf-8'))
    provider=next(p for p in config['providers'] if p['id']==config['active'])
    assert provider['base_url']=='http://127.0.0.1:11434/v1' and provider.get('auth_mode')=='none'
    assert provider['model']=='qwen3.5:9b', 'Explicit local 9B acceptance only'
    async with httpx.AsyncClient(trust_env=False,timeout=20) as client:
        persona=(await client.get('http://127.0.0.1:7860/api/config')).json()['systemPrompt']
        defaults=(await client.post('http://127.0.0.1:11434/api/show',json={'model':provider['model']})).json().get('parameters','')
    persona=persona_for_output_mode(persona,'voice-only')+LOCAL_ONLY_CAPABILITY_POLICY
    cases=[dict(c) for c in CASES]
    report={'model':provider['model'],'persona_sha256':hashlib.sha256(persona.encode()).hexdigest(),
            'policy_sha256':hashlib.sha256(NATIVE_REPLY_POLICY.encode()).hexdigest(),
            'prompt_builder_sha256':{name:hashlib.sha256((ROOT/'app/dsh-bridge'/name).read_bytes()).hexdigest()
                                     for name in ('reply_policy.py','native_backend.py')},
            'installed_model_parameters':defaults,
            'persona_chars':len(persona),'sampling':{
                'baseline':'installed model defaults, sampling overrides omitted',
                'candidate':'local defaults (temperature 0.3, presence_penalty 0, top_p 0.9)'},
            'production_memory_modified':False,'dot_called':False,'paid_api_called':False,
            'tts_called':False,'checks':'heuristic rubrics plus manual inspection, not general quality proof',
            'results':[]}
    stages=['candidate'] if args.candidate_only else ['baseline','candidate']
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='reply-quality-') as directory:
        path=Path(directory)/'conversation.json'
        for stage in stages:
            for repetition in range(args.repeats):
                for case in cases:
                    write_json(path,{'session_id':'native-quality-test','turns':case.get('history',[])})
                    _,messages=prepare_turn(path=path,persona=persona,prompt=case['prompt'],
                        base_url=provider['base_url'] if stage=='candidate' else '',model=provider['model'],
                        trusted_context=native_runtime_facts(output_mode='voice-only',routing_enabled=True) if stage=='candidate' else '')
                    if stage=='baseline':
                        messages=[m for m in messages if m['content']!=NATIVE_REPLY_POLICY]
                    start=time.perf_counter();answer='';first=None;finish=None
                    def request_for_stage(**kw):
                        body,headers=prepare_request(**kw)
                        if stage=='baseline':
                            for key in ('temperature','presence_penalty','top_p'): body.pop(key,None)
                        return body,headers
                    calculated=local_response(case['prompt']) if stage=='candidate' else None
                    source=calculated.source if calculated else 'local-qwen3.5-9b'
                    if calculated:
                        answer=calculated.answer;first=0;finish='stop'
                    else:
                        with patch('text_provider.prepare_request',side_effect=request_for_stage):
                            async for part in generate_stream(base_url=provider['base_url'],api_key='',auth_mode='none',
                                    model=provider['model'],messages=messages,max_tokens=400,timeout=120):
                                if isinstance(part,StreamEnd): finish=part.reason
                                else:
                                    if first is None:first=round((time.perf_counter()-start)*1000)
                                    answer+=part
                    failures=check(case,answer,finish)
                    report['results'].append(dict(stage=stage,repeat=repetition+1,id=case['id'],prompt=case['prompt'],
                        answer=answer,first_text_ms=first,total_ms=round((time.perf_counter()-start)*1000),
                        finish=finish,failures=failures,passed=not failures,
                        input_characters=sum(len(m['content']) for m in messages),answer_source=source))
                    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                    print(stage, repetition+1, case['id'], 'PASS' if not failures else 'REVIEW',flush=True)
    for stage in stages:
        subset=[r for r in report['results'] if r['stage']==stage]
        print(stage, sum(r['passed'] for r in subset),'/',len(subset),flush=True)

if __name__=='__main__': asyncio.run(main())
