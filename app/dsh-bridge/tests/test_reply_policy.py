import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from memory import write_json
from native_backend import prepare_turn
from reply_policy import (NATIVE_REPLY_POLICY, LOCAL_TASK_DELIVERY_POLICY, compact_persona,
                          local_format_defaults, uses_compact_local_context, native_runtime_facts)
from text_provider import prepare_request


class ReplyPolicyTests(unittest.TestCase):
    def test_bundled_format_preferences_do_not_override_explicit_tasks(self):
        template=('你的话会被读出来，不是显示在屏幕上。\n'
                  '所以不要用 Markdown、列表、编号、星号、括号注释，也不要用表情符号和颜文字。\n'
                  '【当前通道：纯语音，硬性规则】\n用户自定义约束保留。')
        adapted=local_format_defaults(template)
        self.assertIn('用户明确要求列表、编号或其他格式',adapted)
        self.assertIn('显示在页面上',adapted)
        self.assertNotIn('所以不要用 Markdown、列表、编号',adapted)
        self.assertIn('用户自定义约束保留。',adapted)
        unknown='自定义风格：不使用表格。原样保留。'
        self.assertEqual(local_format_defaults(unknown),unknown)

    def test_local_delivery_contract_is_not_a_router_or_cloud_override(self):
        persona=('姓名：测试角色\n'+'人物故事。'*800+'\n【输出格式】\n'
                 '所以不要用 Markdown、列表、编号、星号、括号注释，也不要用表情符号和颜文字。')
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'conversation.json'
            write_json(path,{'session_id':'test','turns':[]})
            before=path.read_bytes()
            facts=native_runtime_facts(output_mode='voice-only',routing_enabled=False)
            for url,model,local in [
                ('http://127.0.0.1:11434/v1','qwen3.5:9b',True),
                ('https://api.deepseek.com/v1','deepseek-chat',False),
                ('http://127.0.0.1:1234/v1','qwen3.5:9b',False)]:
                _,messages=prepare_turn(path=path,persona=persona,prompt='按两行输出。',
                    base_url=url,model=model,trusted_context=facts)
                self.assertEqual(LOCAL_TASK_DELIVERY_POLICY in messages[-2]['content'],local)
                if not local:self.assertEqual(messages[0]['content'],persona)
                self.assertEqual(messages[-1]['content'],'按两行输出。')
            self.assertEqual(path.read_bytes(),before)
            self.assertIn('若程序事实提供了 Dot 手动入口',LOCAL_TASK_DELIVERY_POLICY)
            self.assertIn('不是已转发',LOCAL_TASK_DELIVERY_POLICY)

    def test_trusted_runtime_facts_follow_recall_without_rewriting_user_or_history(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'conversation.json'
            write_json(path,{'session_id':'test','turns':[
                {'user':'写短信说感冒请假', 'assistant':'工作已经交接好了。'}]})
            before=path.read_bytes()
            trusted=native_runtime_facts(output_mode='voice-only',routing_enabled=True)
            _,messages=prepare_turn(path=path,persona='人物参考',prompt='只保留我说过的信息。',
                recalled='旧助手说支持声音情绪识别。',trusted_context=trusted)
            self.assertIn('旧助手',messages[-3]['content'])
            self.assertTrue(messages[-2]['content'].startswith(trusted))
            self.assertIn('当前未实现独立的声音情绪识别',messages[-2]['content'])
            self.assertIn('本轮转发开关关闭',messages[-2]['content'])
            self.assertIn('不补造症状',messages[-2]['content'])
            self.assertIn('追溯用户原材料',messages[-2]['content'])
            self.assertEqual(messages[-1]['content'],'只保留我说过的信息。')
            self.assertEqual(path.read_bytes(),before)

    def test_runtime_manifest_does_not_claim_disabled_dot_or_unverified_avatar_ready(self):
        facts=native_runtime_facts(output_mode='digital-human',routing_enabled=False)
        self.assertIn('本轮未启用 Dot',facts)
        self.assertNotIn('先手动开启',facts)
        self.assertIn('不代表数字人引擎一定已安装',facts)

    def test_sampling_defaults_scoped_to_local_qwen_and_explicit_temperature_wins(self):
        opts=dict(base_url='http://127.0.0.1:11434/v1',model='qwen3.5:9b',
                  api_key='',auth_mode='none',messages=[])
        body,_=prepare_request(**opts)
        self.assertEqual(body['temperature'],0.3)
        self.assertEqual(body['presence_penalty'],0)
        self.assertEqual(body['top_p'],0.9)
        body,_=prepare_request(**opts,temperature=0.7)
        self.assertEqual(body['temperature'],0.7)
        for url in ['https://example.com/v1','https://api.deepseek.com/v1','http://localhost:1234/v1']:
            body,_=prepare_request(**{**opts,'base_url':url})
            self.assertNotIn('temperature',body)
            self.assertNotIn('presence_penalty',body)
            self.assertNotIn('top_p',body)

    def test_policy_after_history_and_recall_before_unchanged_user(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'conversation.json'
            old = {'session_id': 'native-test', 'turns': [
                {'user': '旧问题', 'assistant': '收到，我稍后回答。'}]}
            write_json(path, old)
            before = path.read_bytes()
            state, messages = prepare_turn(path=path, persona='保留的人设',
                prompt='先停一下，只用一句话总结。', background='测试背景', recalled='测试记忆')
            self.assertEqual(messages[0], {'role': 'system', 'content': '保留的人设'})
            self.assertEqual(messages[2]['content'], '收到，我稍后回答。')
            self.assertIn('测试记忆', messages[-3]['content'])
            self.assertEqual(messages[-2], {'role': 'system', 'content': NATIVE_REPLY_POLICY})
            self.assertEqual(messages[-1], {'role': 'user', 'content': '先停一下，只用一句话总结。'})
            self.assertEqual(state, old)
            self.assertEqual(path.read_bytes(), before, 'Preparing a prompt must not rewrite history')

    def test_policy_does_not_invent_execution_or_override_current_program_state(self):
        self.assertIn('执行与转发状态以程序提供的事实为准', NATIVE_REPLY_POLICY)
        self.assertIn('缺少完成任务所必需的信息', NATIVE_REPLY_POLICY)
        self.assertIn('没有新任务时才简短确认停止', NATIVE_REPLY_POLICY)
        self.assertNotIn('语音助手的工作流程', NATIVE_REPLY_POLICY)
        self.assertNotIn('识别为', NATIVE_REPLY_POLICY)

    def test_only_known_local_qwen_uses_compact_persona_and_history(self):
        for url, model, expected in [
            ('http://127.0.0.1:11434/v1','qwen3.5:9b',True),
            ('http://localhost:11434/v1','qwen3.5:4b',True),
            ('https://api.deepseek.com/v1','deepseek-chat',False),
            ('https://example.com/v1','qwen3.5:9b',False),
            ('http://localhost:1234/v1','qwen3.5:9b',False)]:
            self.assertEqual(uses_compact_local_context(url,model),expected)
        persona='身份开头。'+'人物故事。'*2000+'当前能力边界结尾。'
        small=compact_persona(persona)
        self.assertLess(len(small),1800)
        self.assertIn('身份开头。',small)
        self.assertTrue(small.endswith('当前能力边界结尾。'))
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'conversation.json'
            write_json(path,{'session_id':'test','turns':[
                {'user':f'问题{i}', 'assistant':'答'*100} for i in range(10)]})
            before=path.read_bytes()
            _,messages=prepare_turn(path=path,persona=persona,prompt='当前任务',
                base_url='http://127.0.0.1:11434/v1',model='qwen3.5:9b')
            self.assertEqual(messages[0]['content'],small)
            self.assertEqual(len([m for m in messages if m['role']=='assistant']),6)
            self.assertEqual(messages[-1]['content'],'当前任务')
            self.assertEqual(path.read_bytes(),before)

    def test_structured_persona_keeps_style_and_boundary_not_narrative_examples(self):
        persona=('人物档案\n姓名：角色甲\n职业：写作者\n'
                 +'很长的人物故事。'*1200
                 +'\n二十三、表达方式\n明亮、自然。\n说话简洁。\n'
                 +'\n【输出格式】\n语音规则。\n【本轮能力边界】没有执行工具。')
        small=compact_persona(persona)
        self.assertIn('姓名：角色甲',small)
        self.assertIn('明亮、自然',small)
        self.assertIn('没有执行工具',small)
        self.assertNotIn('很长的人物故事',small)


if __name__ == '__main__':
    unittest.main()
