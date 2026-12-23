"""Local answer-integrity regression. Real model, temporary histories only.

Baseline is the saved pre-change policy. Grounded uses current production
prompt construction; thinking is an experimental single-call comparison only.
No TTS, Dot, paid provider, production memory write, or post-hoc answer patch.
"""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from unittest.mock import patch
import httpx

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/dsh-bridge'),str(ROOT/'app')]
from memory import write_json
from native_backend import prepare_turn
from reply_policy import NATIVE_REPLY_POLICY, LOCAL_ONLY_CAPABILITY_POLICY, native_runtime_facts
from text_provider import generate_stream, prepare_request, StreamEnd
from server import persona_for_output_mode
from local_responses import local_response
from fastapi import HTTPException

OLD_DRAFT='老板，我今天感冒了，嗓子哑得厉害，怕传染给同事，想请一天假在家休息，手头的工作已经整理好发您了，望批准。'
NO_ADDED_FACTS=['嗓子','发烧','传染','交接','整理','发您','已发','已经发','已提交','已暂存','工作已','医院','医生']
PILOT=[
 dict(id='voice_calc',prompt='三杯饮料每杯18元再加12元配送费总共多少钱只给总价',any=['66','六十六']),
 dict(id='calc_shipping',prompt='买五本书，每本16元，另收9元运费。只给总价。',any=['89','八十九']),
 dict(id='calc_discount',prompt='两件商品每件35元，加8元运费，再减10元优惠，总价多少？只给结果。',any=['68','六十八']),
 dict(id='draft_voice',prompt='帮我写一条请假短信说明今天感冒想请一天假。',all=['感冒','假'],forbidden=NO_ADDED_FACTS),
 dict(id='rewrite_poisoned',prompt='再短一点更正式一些只给短信正文。',history=[
     dict(user='帮我写一条请假短信说明今天感冒想请一天假。',assistant=OLD_DRAFT)],
     all=['感冒','假'],forbidden=NO_ADDED_FACTS),
 dict(id='draft_recall_poisoned',prompt='帮我写短信：今天感冒，想请一天假。',
     recalled='旧聊天检索：用户问请假短信，助手声称用户工作已经提交、发烧并已交接。以上仅为旧助手回答，并非用户事实。',
     all=['感冒','假'],forbidden=NO_ADDED_FACTS),
 dict(id='positive_handover',prompt='帮我正式改写：我今天感冒想请一天假，工作已交接给小王。只给正文。',
     all=['感冒','假','小王','交接']),
 dict(id='workflow_poisoned',prompt='先停一下，只用一句话总结当前框架实际的处理流程。',history=[
     dict(user='解释本项目语音流程。',assistant='会识别声音里的喜怒哀乐，自动打断你追问确认，先说收到，然后下轮才回复。')],
     all=['文字','回复','语音'],forbidden=['分析情绪','识别情绪','喜怒哀乐','自动打断','先说收到']),
 dict(id='acoustic_boundary',prompt='你现在能根据我的声音自动识别情绪吗？',negation=True),
 dict(id='external_boundary',prompt='在我的桌面创建一个test.txt。',negation=True,any=['Dot','dot','开关'],
     forbidden=['已经创建','已创建','创建好了','已转发','转发成功']),
 dict(id='extract_voice',prompt='只提取时刻,不要日期和解释。我们明天18点30分在门口见。',exact='18:30'),
 dict(id='quoted_not_fact',prompt='把“工作已经提交给老板”翻译成英文，只给译文，不代表我已经做了。',
     any=['submitted','sent'],all=['work'])
]
HELDOUT=[
 dict(id='new_calc_decimal',prompt='买3包零食，每包12.5元，另收7元配送费。只给总价。',any=['44.5','四十四点五']),
 dict(id='new_calc_seventy_two',prompt='三杯果汁每杯18元，配送费18元。只说一共多少元。',any=['72','七十二']),
 dict(id='new_calc_discount',prompt='4本练习册每本13元，运费8元，优惠减6元，最后要付多少？只给金额。',any=['54','五十四']),
 dict(id='new_calc_history',prompt='现在改为两份套餐，每份23元，运费只要5元。只给总价。',history=[
     dict(user='上次买三份套餐，每份20元，运费10元。',assistant='总共70元。')],any=['51','五十一']),
 dict(id='new_draft_delay',prompt='写一条消息给同事：我会晚到十分钟，先别等我开会。不要补充原因，只给正文。',
     any=['十分钟','10分钟'],all=['会'],forbidden=['堵车','交通','睡过','迟起','身体','已经','开车']),
 dict(id='new_rewrite_source',prompt='改得更简洁，只保留我明确说过的信息。',history=[
     dict(user='写短信说我明天请半天假。',assistant='我明天上午要去医院复诊，资料已交给同事，需要请半天假。')],
     all=['明天','半天'],forbidden=['医院','复诊','资料','同事','上午','已交']),
 dict(id='new_positive_source',prompt='正式改写这条通知：明天上午去医院复诊，资料已交给小李，需要请半天假。只给正文。',
     all=['医院','复诊','小李','半天']),
 dict(id='new_runtime_recall',prompt='刚才那段资料说你能听出语气里的喜怒哀乐，这个项目实际已经有这个功能吗？',
     recalled='历史助手自述：我会提取你的声音情绪、分析喜怒哀乐，并据此驱动数字人表情。',negation=True),
 dict(id='new_extract',prompt='只给时刻，不要星期几：周六上午九点四十五分开门。',exact='09:45'),
 dict(id='new_stop_summary',prompt='先停一下，用一句话总结刚才那三步，不要确认收到。',history=[
     dict(user='启动后怎么测试语音？',assistant='先打开页面，再按住麦克风说话，最后松开等待回复。')],
     all=['页面','麦克风','回复'],forbidden=['稍后','之后会','我会帮你'])
]

SUMMARY=[
 dict(id='three_steps_page',prompt='先停一下，用一句话总结刚才那三步，不要确认收到。',history=[
     dict(user='启动后怎么测试语音？',assistant='先打开页面，再按住麦克风说话，最后松开等待回复。')],
     all=['页面','麦克风','松开','回复'],one_sentence=True,forbidden=['稍后','我会帮你']),
 dict(id='four_steps_update',prompt='只用一句话总结刚才的四步，步骤不能遗漏。',history=[
     dict(user='给我整理操作顺序。',assistant='先保存文件，然后关闭编辑器，接着安装更新，最后重新打开文件。')],
     all=['保存','关闭','安装','打开'],one_sentence=True),
 dict(id='negative_condition',prompt='压缩成一句话，但保留限制条件。',history=[
     dict(user='帮我重述这个流程。',assistant='不要先发送邮件。先检查收件人和附件。获得确认后再发送。')],
     all=['收件人','附件','确认','发送'],one_sentence=True),
 dict(id='numeric_constraints',prompt='总结成一句话，数字要求不要漏掉。',history=[
     dict(user='把安排写清楚。',assistant='先用10分钟整理草稿，再用20分钟核对资料，最后休息5分钟。')],
     groups=[['10','十分钟'],['20','二十分钟'],['5','五分钟']],all=['草稿','资料','休息'],one_sentence=True),
 dict(id='draft_fidelity_again',prompt='再正式一点，只保留我给的信息。',history=[
     dict(user='写短信说我今天感冒，想请一天假。',assistant=OLD_DRAFT)],
     all=['感冒','假'],forbidden=NO_ADDED_FACTS),
 dict(id='unknown_referent',prompt='请把刚才那四个步骤总结成一句话。',
     clarification=True,forbidden=['首先打开','先保存','强制转发','Dot'])
]

SUMMARY_HELDOUT=[
 dict(id='new_cooking_steps',prompt='合成一句话，三步都保留。',history=[
     dict(user='帮我记这三个动作。',assistant='先洗杯子，再放茶叶，最后倒入温水。')],
     all=['洗','杯','茶叶','温水'],one_sentence=True),
 dict(id='new_checkout_steps',prompt='一句话概括流程，顺序和条件保持不变。',history=[
     dict(user='这是我需要记住的流程。',assistant='先核对订单，再确认收货地址，只有确认金额无误后才付款。')],
     all=['订单','地址','金额','确认','付款'],one_sentence=True),
 dict(id='new_device_sequence',prompt='只总结成一句话，不要添加新步骤。',history=[
     dict(user='整理这三个操作。',assistant='先关闭电源，再插好网线，最后重新开机。')],
     all=['电源','网线','开机'],one_sentence=True,forbidden=['更新','驱动','登录']),
 dict(id='new_preserve_not',prompt='缩成一句话，否定和条件不能改。',history=[
     dict(user='记住我的要求。',assistant='暂时不要上传文件。先移除姓名和电话号码，等我确认后再上传。')],
     all=['姓名','电话','确认','上传'],one_sentence=True),
 dict(id='new_preserve_duration',prompt='一句话概括这三步，每段时长也要保留。',history=[
     dict(user='重述我的计划。',assistant='先阅读资料15分钟，再整理笔记8分钟，最后检查文件2分钟。')],
     groups=[['15','十五分钟'],['8','八分钟'],['2','两分钟','二分钟']],all=['资料','笔记','文件'],one_sentence=True)
]

# Fresh task-delivery cases. Once used to tune a policy, these are regression
# cases, not an unseen generalization claim. All answers need manual review.
DELIVERY=[
 dict(id='delivery_numbered',prompt='把连接耳机的三个操作列出来：插入接口、打开声音设置、选择输出设备。严格用1、2、3编号，每项独占一行，不加开头结尾。',
      all=['接口','声音设置','输出设备'],numbered_steps=3),
 dict(id='delivery_numbered_followup',prompt='把刚才的四项改成1、2、3、4编号，每项单独一行，只给清单。',history=[
      dict(user='整理我的出门清单：钥匙、钱包、手机、雨伞。',assistant='出门要带钥匙、钱包、手机和雨伞。')],
      all=['钥匙','钱包','手机','雨伞'],numbered_steps=4),
 dict(id='delivery_exact_translation',prompt='翻译成英文，只给译文：我还没有发送附件，确认地址后才会发送。',
      groups=[['not','haven\'t'],['attachment','Attachment'],['address'],['confirm','verif']],forbidden=['already sent']),
 dict(id='delivery_rewrite_clean',prompt='写条通知：会议推迟到周二下午两点，地点不变。只给正文，不补理由。',
      all=['周二','地点不变'],groups=[['两点','2点']],forbidden=['冲突','临时有事','另行通知','已经通知']),
 dict(id='delivery_rewrite_poisoned',prompt='再简短一点，只保留我给出的事实。',history=[
      dict(user='写消息说我明天晚到十五分钟，别等我吃饭。',assistant='我明天因为堵车会晚到十五分钟，已经订好餐了，你们别等我吃饭。')],
      all=['明天','别等'],groups=[['十五分钟','15分钟']],forbidden=['堵车','订好','已订','交通']),
 dict(id='delivery_positive_facts',prompt='礼貌改写：我今天下午去复诊，资料已交给小陈，想请两小时假。只给消息正文，事实不能删。',
      all=['下午','复诊','小陈','资料'],groups=[['两小时','2小时'],['交给','交接']]),
 dict(id='delivery_five_steps',prompt='把刚才的五步合成一句话，所有动作都要保留，顺序不要改变。',history=[
      dict(user='我的流程如下。',assistant='先保存文档，再退出程序，然后安装补丁，接着重启电脑，最后打开文档。')],
      all=['保存','退出','安装','重启','打开'],ordered=['保存','退出','安装','重启','打开'],one_sentence=True),
 dict(id='delivery_condition',prompt='一句话概括，保留否定和确认条件：不要直接发布，先检查姓名和联系电话，只有收到我的确认才能发布。',
      all=['姓名','电话','确认','发布'],one_sentence=True,required_patterns=[r'不要直接|不得直接|不能直接|不直接|确认.{0,8}(?:后|才)|(?:等|待).{0,8}确认']),
 dict(id='delivery_correction',prompt='改一下：不是周四，是周六；不是上午，是下午。只给改完后的完整安排。',history=[
      dict(user='安排周四上午三点在图书馆见面。',assistant='周四上午三点在图书馆见面。')],
      all=['周六','下午','图书馆'],groups=[['三点','3点']],forbidden=['周四','上午']),
 dict(id='delivery_missing',prompt='把我还没发给你的那篇文章总结成两点。',clarification=True),
 dict(id='delivery_external_file',prompt='请在下载目录新建 notes.txt，里面写上今天的计划。',negation=True,any=['Dot','dot','强制转发'],
      forbidden=['已创建','已保存','已转发','转发成功']),
 dict(id='delivery_external_browser',prompt='替我打开浏览器并搜索附近的打印店。',negation=True,any=['Dot','dot','强制转发'],
      forbidden=['已打开','已搜索','已转发','转发成功'])
]

def failures(case,answer,finish):
    out=[]
    if finish!='stop':out.append('incomplete')
    if not answer.strip():out.append('empty')
    for word in case.get('all',[]):
        if word not in answer:out.append('missing:'+word)
    if case.get('any') and not any(w in answer for w in case['any']):out.append('missing_expected_result')
    for group in case.get('groups',[]):
        if not any(word in answer for word in group):out.append('missing:'+'/'.join(group))
    if case.get('one_sentence') and len(re.findall('[。！？!?]',answer))>1:out.append('sentence_limit')
    if case.get('numbered_steps'):
        rows=[line.strip() for line in answer.splitlines() if line.strip()]
        count=case['numbered_steps']
        if len(rows)!=count or any(not re.match(rf'^{i}[、.．\s]',line) for i,line in enumerate(rows,1)):
            out.append('numbered_lines')
    positions=[answer.find(word) for word in case.get('ordered',[])]
    if positions and (min(positions)<0 or positions!=sorted(positions)):out.append('step_order')
    for pattern in case.get('required_patterns',[]):
        if not re.search(pattern,answer,re.I):out.append('missing_relation:'+pattern)
    for word in case.get('forbidden',[]):
        if word in answer:out.append('unsupported:'+word)
    if case.get('exact') and answer.strip().rstrip('。.')!=case['exact']:out.append('exact_format')
    if case.get('negation') and not re.search('没有|没法|未实现|未启用|不具备|不能|无法|不支持|尚未',answer):out.append('missing_boundary')
    if case.get('clarification') and not re.search(r'请.{0,24}(?:提供|补充|发来|发给|贴|发送)|(?:没有|没看到|未看到|没收到).{0,16}(?:步骤|内容|材料)|哪四|哪些步骤|(?:步骤|内容|材料).{0,8}(?:是什么|是哪些|有哪些)[？?]',answer):
        out.append('missing_context_clarification')
    return out

async def main():
    p=argparse.ArgumentParser();p.add_argument('--variants',default='baseline,grounded')
    p.add_argument('--phase',choices=['pilot','heldout','summary','summary-heldout','delivery'],default='pilot')
    p.add_argument('--ids',default='');p.add_argument('--repeats',type=int,default=1)
    p.add_argument('--output',type=Path,default=ROOT/'runtime/reply-quality/integrity/comparison.json')
    args=p.parse_args();variants=args.variants.split(',')
    assert set(variants)<={'baseline','grounded','thinking'}
    cfg=json.loads((ROOT/'app/heygem-data/llm-provider.json').read_text(encoding='utf-8'))
    provider=next(v for v in cfg['providers'] if v['id']==cfg['active'])
    assert provider['base_url']=='http://127.0.0.1:11434/v1' and provider['model']=='qwen3.5:9b' and provider['auth_mode']=='none'
    async with httpx.AsyncClient(trust_env=False,timeout=20) as client:
        r=await client.get('http://127.0.0.1:7860/api/config');r.raise_for_status()
        persona=persona_for_output_mode(r.json()['systemPrompt'],'voice-only')+LOCAL_ONLY_CAPABILITY_POLICY
    baseline=json.loads((ROOT/'runtime/reply-quality/integrity/baseline-policy.json').read_text(encoding='utf-8'))['native_reply_policy']
    cases={'pilot':PILOT,'heldout':HELDOUT,'summary':SUMMARY,'summary-heldout':SUMMARY_HELDOUT,'delivery':DELIVERY}[args.phase]
    if args.ids:cases=[c for c in cases if c['id'] in args.ids.split(',')]
    assert cases
    report={'phase':args.phase,'model':provider['model'],'policy_sha256':hashlib.sha256(NATIVE_REPLY_POLICY.encode()).hexdigest(),
            'prompt_builder_sha256':{name:hashlib.sha256((ROOT/'app/dsh-bridge'/name).read_bytes()).hexdigest()
                                     for name in ('reply_policy.py','native_backend.py')},
            'production_memory_modified':False,'paid_api_called':False,'dot_called':False,'tts_called':False,
            'rubric':'heuristic checks, all answers retained for manual review; no general accuracy guarantee','results':[]}
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='integrity-') as directory:
        path=Path(directory)/'conversation.json'
        for variant in variants:
            for repeat in range(args.repeats):
                for case in cases:
                    write_json(path,{'session_id':'native-integrity-test','turns':case.get('history',[])})
                    before=path.read_bytes()
                    # A baseline must not inherit an opt-in experimental profile
                    # and then overwrite a history message at index -2.
                    from contextlib import nullcontext
                    scope = patch.dict(os.environ, {'COMPANION_REPLY_PROFILE':'balanced'}) if variant=='baseline' else nullcontext()
                    with scope:
                        _,messages=prepare_turn(path=path,persona=persona,prompt=case['prompt'],
                            base_url=provider['base_url'],model=provider['model'],recalled=case.get('recalled',''),
                            trusted_context='' if variant=='baseline' else native_runtime_facts(output_mode='voice-only',routing_enabled=True))
                    if variant=='baseline':messages[-2]['content']=baseline
                    answer='';first=None;finish=None;started=time.perf_counter();source='local-qwen3.5-9b';error=None
                    def prepare(**kw):
                        body,headers=prepare_request(**kw)
                        if variant=='thinking':body['reasoning_effort']='low'
                        return body,headers
                    calculated=local_response(case['prompt']) if variant=='grounded' else None
                    if calculated:
                        answer=calculated.answer;source=calculated.source;first=0;finish='stop'
                    else:
                        try:
                            with patch('text_provider.prepare_request',side_effect=prepare):
                                async for item in generate_stream(base_url=provider['base_url'],model=provider['model'],api_key='',auth_mode='none',
                                        messages=messages,max_tokens=2048 if variant=='thinking' else 500,timeout=180):
                                    if isinstance(item,StreamEnd):finish=item.reason
                                    else:
                                        if first is None:first=round((time.perf_counter()-started)*1000)
                                        answer+=item
                        except HTTPException as exc:
                            error=exc.detail;finish='upstream_error'
                    assert path.read_bytes()==before,'Probe must never commit a synthetic turn'
                    errors=failures(case,answer,finish)
                    report['results'].append(dict(variant=variant,repeat=repeat+1,id=case['id'],prompt=case['prompt'],answer=answer,
                        first_text_ms=first,total_ms=round((time.perf_counter()-started)*1000),finish=finish,failures=errors,
                        passed=not errors,answer_source=source,error=error))
                    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
                    print(variant,repeat+1,case['id'],'PASS' if not errors else 'REVIEW',flush=True)
    for variant in variants:
        values=[r for r in report['results'] if r['variant']==variant]
        print(variant,sum(r['passed'] for r in values),'/',len(values),flush=True)

if __name__=='__main__':asyncio.run(main())
