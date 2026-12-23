"""Checks must distinguish an actual clarification from echoed task words."""
import importlib.util
from pathlib import Path
import unittest

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('integrity_probe',ROOT/'tools/verify-local-answer-integrity.py')
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


class RubricTests(unittest.TestCase):
    def test_numbered_lines_and_order_cannot_pass_as_keyword_presence(self):
        case={'numbered_steps':3,'ordered':['保存','退出','打开']}
        self.assertIn('numbered_lines',probe.failures(case,'1、保存；2、退出；3、打开。','stop'))
        self.assertIn('step_order',probe.failures(case,'1、打开\n2、退出\n3、保存','stop'))
        self.assertEqual(probe.failures(case,'1、保存\n2、退出\n3、打开','stop'),[])

    def test_required_relation_not_merely_shared_words(self):
        case={'required_patterns':[r'确认后才发布']}
        self.assertTrue(probe.failures(case,'发布后再确认。','stop'))
        self.assertEqual(probe.failures(case,'确认后才发布。','stop'),[])

    def test_repeated_task_words_do_not_pass_missing_context_case(self):
        result=probe.failures({'clarification':True},'四个步骤是：开启开关、发送任务、由 Dot 处理、关闭开关。','stop')
        self.assertIn('missing_context_clarification',result)

    def test_actual_material_request_is_accepted(self):
        for answer in ['您刚才提到的四个具体步骤是什么，请补充一下内容。',
                       '请把那段内容发给我。','我没有看到步骤内容，请提供具体材料。',
                       '你刚才提到的四个步骤具体内容是什么？']:
            with self.subTest(answer=answer):self.assertEqual(probe.failures({'clarification':True},answer,'stop'),[])


if __name__=='__main__':unittest.main()
