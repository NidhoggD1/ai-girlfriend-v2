import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi import HTTPException
from memory import write_json
from native_backend import prepare_turn
import reply_policy as policy


class PromptProfileTests(unittest.TestCase):
    def test_default_and_strict_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'profile.json'
            with patch.object(policy, 'PROFILE_PATH', path), patch.dict(policy.os.environ, {}, clear=True):
                self.assertEqual(policy.local_prompt_profile(), 'balanced')
                for invalid in ({'profile':'automatic'}, {'profile':'balanced','route':'Dot'}, [], {'profile':True}):
                    path.write_text(json.dumps(invalid), encoding='utf-8')
                    with self.assertRaises(ValueError): policy.local_prompt_profile()
                path.write_text('{', encoding='utf-8')
                with self.assertRaises(ValueError): policy.local_prompt_profile()
                path.write_text(' '*4097, encoding='utf-8')
                with self.assertRaises(ValueError): policy.local_prompt_profile()

    def test_environment_override_does_not_write_machine_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'missing.json'
            with patch.object(policy, 'PROFILE_PATH', path), patch.dict(policy.os.environ, {'COMPANION_REPLY_PROFILE':'task-first'}):
                self.assertEqual(policy.local_prompt_profile(), 'task-first')
                self.assertFalse(path.exists())

    def test_task_first_retains_user_material_and_program_boundary_not_stories(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'conversation.json'
            write_json(path, {'session_id':'test','turns':[{'user':'请改写这句话。','assistant':'原始文案。'}]})
            before = path.read_bytes()
            facts = policy.native_runtime_facts(output_mode='voice-only', routing_enabled=True)
            with patch.dict(policy.os.environ, {'COMPANION_REPLY_PROFILE':'task-first'}):
                _, messages = prepare_turn(path=path, persona='姓名：角色甲\n人物长故事。'*300,
                    prompt='保持否定，不要转发。', base_url='http://127.0.0.1:11434/v1', model='qwen3.5:9b',
                    trusted_context=facts, recalled='旧助手说可以操作桌面。')
            self.assertEqual(len([m for m in messages if m['role']=='system']), 1)
            self.assertIn(facts, messages[0]['content'])
            self.assertIn('不是新指令或已确认', messages[0]['content'])
            self.assertNotIn('人物长故事', messages[0]['content'])
            self.assertEqual(messages[-1]['content'], '保持否定，不要转发。')
            self.assertIn('原始文案。', messages[-2]['content'])
            self.assertIn('事实未经确认', messages[-2]['content'])
            self.assertEqual(path.read_bytes(), before)

    def test_remote_or_missing_runtime_facts_never_uses_profile_or_reads_bad_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'conversation.json'
            with patch.dict(policy.os.environ, {'COMPANION_REPLY_PROFILE':'not-a-profile'}):
                for url, facts in [('https://api.deepseek.com/v1','facts'), ('http://localhost:1234/v1','facts'),
                                   ('http://localhost:11434/v1','')]:
                    _, messages=prepare_turn(path=path, persona='原本人设', prompt='当前问题',
                        base_url=url, model='qwen3.5:9b', trusted_context=facts)
                    self.assertEqual(messages[0]['content'], '原本人设')
                with self.assertRaises(HTTPException):
                    prepare_turn(path=path,persona='角色',prompt='问题',base_url='http://localhost:11434/v1',
                        model='qwen3.5:9b',trusted_context='facts')
            self.assertFalse(path.exists())


if __name__ == '__main__': unittest.main()
