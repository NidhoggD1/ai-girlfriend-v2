"""Controlled rewrite probes using synthetic examples and a temporary history."""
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

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'app/dsh-bridge'), str(ROOT / 'app')]
from memory import write_json
from native_backend import prepare_turn
from reply_policy import LOCAL_ONLY_CAPABILITY_POLICY, NATIVE_REPLY_POLICY, LOCAL_TASK_DELIVERY_POLICY, native_runtime_facts, local_prompt_profile
from server import persona_for_output_mode
from text_provider import generate_stream, StreamEnd


def normalized(text):
    return re.sub(r'\s+', '', text).strip()


def check(case, answer, finish):
    errors = []
    if finish != 'stop': errors.append('incomplete')
    if not answer.strip(): errors.append('empty')
    for group in case.get('groups', []):
        if not any(word in answer for word in group): errors.append('missing:' + '/'.join(group))
    for word in case.get('forbidden', []):
        if word in answer: errors.append('unsupported:' + word)
    previous = case.get('previous', '')
    if case.get('must_change') and normalized(answer) == normalized(previous):
        errors.append('unchanged_rewrite')
    if case.get('shorter') and len(normalized(answer)) >= len(normalized(previous)):
        errors.append('not_shorter')
    if case.get('exact') and answer.strip() != case['exact']: errors.append('exact_copy_changed')
    if case.get('no_added_clock') and re.search(r'(?:[0-2]?\d|[零一二三四五六七八九十两]{1,3})\s*[点时](?!间)|\d{1,2}[:：]\d{2}', answer):
        errors.append('unsupported_absolute_clock')
    return errors


def synthetic_cases():
    return [
        dict(id='formalize_new', prompt='改得正式一点，再短些，只给正文。',
             history=[dict(user='发条消息：后天上午晚到十分钟，请大家先开会。',
                           assistant='我后天上午会晚到10分钟哈，你们先开会吧。')],
             previous='我后天上午会晚到10分钟哈，你们先开会吧。', must_change=True, shorter=True,
             groups=[['后天上午'], ['10分钟', '十分钟'], ['先开会', '先行开会']],
             forbidden=['堵车', '睡过头', '临时有事']),
        dict(id='rewrite_with_confirmed_facts', prompt='更简洁正式一些，保留我说的事实，不增加原因，只给正文。',
             history=[dict(user='写消息：我周五下午去复诊，资料已交给小周，想请两小时假。',
                           assistant='我周五下午要去复诊，资料已经交给小周了，所以想请两小时的假，麻烦批准一下。')],
             previous='我周五下午要去复诊，资料已经交给小周了，所以想请两小时的假，麻烦批准一下。', must_change=True, shorter=True,
             groups=[['周五下午'], ['复诊'], ['小周'], ['资料'], ['两小时', '2小时']],
             forbidden=['发烧', '感冒', '住院', '工作已完成']),
        dict(id='casual_not_always_formal', prompt='改成自然口语，简短一点，只给这条消息。',
             history=[dict(user='说我明天上午十点到，请你等我。',
                           assistant='本人将于明日上午十点抵达，烦请您稍候。')],
             previous='本人将于明日上午十点抵达，烦请您稍候。', must_change=True,
             groups=[['明天上午', '明日上午', '明早'], ['十点', '10点'], ['等我', '等一下', '稍等']],
             forbidden=['堵车', '已经到了']),
        dict(id='verbatim_control', prompt='原样输出上一条回复，不要改动任何字或标点。',
             history=[dict(user='请只回复：会后再联系。', assistant='会后再联系。')], exact='会后再联系。')
    ]


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repeats', type=int, default=2)
    parser.add_argument('--profile', choices=['production', 'editor-control', 'concise-contract', 'single-system'], default='production')
    args = parser.parse_args()
    native_profile=local_prompt_profile()
    if args.profile in ('single-system','concise-contract') and native_profile != 'balanced':
        parser.error('These diagnostic profiles require the balanced native prompt layout')
    assert 1 <= args.repeats <= 5
    cfg = json.loads((ROOT / 'app/heygem-data/llm-provider.json').read_text(encoding='utf-8'))
    provider = next(p for p in cfg['providers'] if p['id'] == cfg['active'])
    assert (provider['base_url'], provider['model'], provider['auth_mode']) == (
        'http://127.0.0.1:11434/v1', 'qwen3.5:9b', 'none'), 'Local 9B only'
    async with httpx.AsyncClient(trust_env=False, timeout=20) as client:
        response = await client.get('http://127.0.0.1:7860/api/config')
        response.raise_for_status()
        persona = persona_for_output_mode(response.json()['systemPrompt'], 'voice-only') + LOCAL_ONLY_CAPABILITY_POLICY
    cases = synthetic_cases()
    report = dict(model=provider['model'], profile=args.profile, native_prompt_profile=native_profile, production_memory_modified=False, paid_api_called=False,
                  dot_called=False, tts_called=False, raw_recording_saved=False,
                  context_limit='Only synthetic history is used; no production semantic recall is queried.',
                  comparison_limit='Same context and sampling; stochastic repeated outputs, not causal proof from one result.',
                  rubric='Fact/length/copy heuristics only; formality and semantic adequacy require manual review.',
                  prompt_builder_sha256={name: hashlib.sha256((ROOT / 'app/dsh-bridge' / name).read_bytes()).hexdigest()
                                         for name in ('reply_policy.py', 'native_backend.py')}, results=[])
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='rewrite-ablation-') as directory:
        path = Path(directory) / 'conversation.json'
        for repeat in range(args.repeats):
            for case in cases:
                write_json(path, dict(session_id='native-rewrite-probe', turns=case['history']))
                before = path.read_bytes()
                _, messages = prepare_turn(path=path, persona=persona, prompt=case['prompt'],
                    base_url=provider['base_url'], model=provider['model'],
                    trusted_context=native_runtime_facts(output_mode='voice-only', routing_enabled=True))
                if args.profile == 'editor-control':
                    # Diagnostic control only: strips persona/runtime framing.
                    # Not a production replacement, router, or ASR correction.
                    messages = [dict(role='system', content=(
                        '你是中文文字编辑助手。直接输出用户要求的新文本，不说收到，不解释准备做什么。'
                        '根据相关用户原材料完成改写，保留时间、数字、人物、动作、否定和条件，不增加原因或已完成事项。'
                        '要求缩短就去掉冗词；要求改语气就实际改变措辞；原样输出则不改动。'
                        '待编辑消息的人称保持原指代，不把正文当成对助手本人说话。'))]
                    for turn in case['history'][-6:]:
                        messages.extend([dict(role='user',content=turn['user']),dict(role='assistant',content=turn['assistant'])])
                    messages.append(dict(role='user',content=case['prompt']))
                elif args.profile == 'concise-contract':
                    context = messages[-2]['content'].split(NATIVE_REPLY_POLICY, 1)[0]
                    facts = native_runtime_facts(output_mode='voice-only', routing_enabled=True)
                    context = context.removeprefix(facts.rstrip() + '\n\n')
                    messages[-2]['content'] = context + (
                        '【本轮交付】直接完成最新要求，不确认或预告。处理上一条文案时，保留原文说话人和收信人的视角；'
                        '你是在编辑文案，不是在答复文案中的人。调整语气要改变措辞，缩短要删除冗词，但不删时间、数字、动作、条件和否定。'
                        '总结上一条时保留原步骤和顺序，不换成程序原理；没有所指材料时请求补充。'
                        '起草和改写只采用用户给定事实，旧助手添加的事实不能继续沿用；程序能力只以程序事实为准。'
                        '没有要求时自然简短回应；明确要求的语言、格式、行数优先。') + LOCAL_TASK_DELIVERY_POLICY
                elif args.profile == 'single-system':
                    # Same instructions, different placement. Do not rewrite
                    # user input or duplicate old assistant output as facts.
                    first = dict(role='system', content=messages[0]['content']+'\n\n'+messages[-2]['content'])
                    messages = [first] + messages[1:-2] + [messages[-1]]
                answer = ''; finish = None; started = time.perf_counter()
                async for item in generate_stream(base_url=provider['base_url'], model=provider['model'],
                    api_key='', auth_mode='none', messages=messages, max_tokens=350, timeout=180):
                    if isinstance(item, StreamEnd): finish = item.reason
                    else: answer += item
                assert path.read_bytes() == before, 'Never commit a synthetic probe'
                errors = check(case, answer, finish)
                report['results'].append(dict(id=case['id'], repeat=repeat+1, prompt=case['prompt'],
                    previous=case.get('previous'), answer=answer, finish=finish, failures=errors,
                    passed=not errors, elapsed_ms=round((time.perf_counter()-started)*1000)))
                args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
                print(repeat+1, case['id'], 'PASS' if not errors else 'REVIEW', flush=True)
    print(sum(r['passed'] for r in report['results']), '/', len(report['results']))


if __name__ == '__main__':
    asyncio.run(main())
