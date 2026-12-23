import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from local_time import clock_extraction
from local_responses import local_response
import native_backend


class LocalTimeTests(unittest.TestCase):
    def test_asr_punctuation_matrix_preserves_single_and_multiple_clocks(self):
        for separator in [',','，',':','：','。','；','\n',' ', '']:
            for ending in ['。','.','', '！']:
                one=clock_extraction('只提取时刻'+separator+'上午九点四十五分开门'+ending)
                self.assertEqual(one.answer,'09:45')
                two=clock_extraction('只提取时刻'+separator+'上午9点45分和10点15分各开一次门'+ending)
                self.assertEqual(two.reason,'multiple')
                self.assertIn('多个时刻',two.answer)
                self.assertNotIn('没有找到',two.answer)
        # Actual failed utterance. "clarification" alone would also pass the
        # broken old implementation: the reason must specifically be multiple.
        result=clock_extraction('只提取时刻,上午9点45分和10点15分各开一次门。')
        self.assertEqual(result.reason,'multiple')

    def test_output_requirements_survive_missing_or_mixed_punctuation(self):
        for text in [
            '只提取时刻输出JSON上午9点45分开门。',
            '只提取时刻，带日期，明天9点45分开门。',
            '只提取时刻9点45分然后不要回答。',
            '只提取时刻上午9点45分用英语输出。',
        ]:
            self.assertIsNone(clock_extraction(text))
        for text in [
            '只提取时刻不要日期和解释我们明天18点30分在门口见。',
            '只提取时刻，不要输出日期，我们明天18点30分见。',
            '只提取时刻，不要带日期：明天18点30分见。',
        ]:
            self.assertEqual(clock_extraction(text).answer,'18:30')

    def test_reason_distinguishes_missing_multiple_invalid_and_ambiguous(self):
        for text,reason in [
            ('只提取时刻，明天开门。','missing'),
            ('只提取时刻，9点和10点开门。','multiple'),
            ('只提取时刻，九点六十分。','invalid'),
            ('只提取时刻，大约9点开门。','ambiguous'),
        ]:
            self.assertEqual(clock_extraction(text).reason,reason)

    def test_explicit_single_clocks(self):
        cases=[
            ('只提取时刻,不要日期和解释。我们明天18点30分在门口见。','18:30'),
            ('只给时刻，不要星期几：周六上午九点四十五分开门。','09:45'),
            ('从这句话中只提取时间，不解释：我们明天18:30在门口见。','18:30'),
            ('只提取时刻：下午三点半见。','15:30'),
            ('只提取时刻：上午九点一刻见。','09:15'),
            ('只提取时刻：晚上十一点三刻。','23:45'),
            ('只提取时刻：凌晨零点半。','00:30'),
            ('只提取时刻：午夜十二点。','00:00'),
            ('只提取时刻：中午12点开门。','12:00'),
            ('只给时刻格式HH:MM：周六上午九点四十五分开门。','09:45'),
            ('请只输出时刻：2026年10月30日09时05分开会。','09:05'),
            ('请只给出时刻：下午六点整。','18:00'),
            ('只提取时间：午后两点。','14:00'),
            ('只提取时刻：晚间八点十分。','20:10'),
        ]
        for prompt,expected in cases:
            with self.subTest(prompt=prompt):
                result=clock_extraction(prompt)
                self.assertIsNotNone(result)
                self.assertEqual(result.answer,expected)

    def test_all_24_hour_numeric_clocks(self):
        for h in range(24):
            for m in range(60):
                clock=f'{h:02d}:{m:02d}'
                self.assertEqual(clock_extraction(f'只提取时刻：会议定在{clock}开始。').answer,clock)

    def test_ambiguity_invalid_and_unrequested_tasks_fall_back(self):
        cases=[
            '翻译：只提取时刻，我们明天18:30见。',
            '解释“只提取时刻：明天18:30见”是什么意思？',
            '不要提取时间：明天18:30见。',
            '只提取时刻，但不要回答：明天18:30见。',
            '只提取时刻并翻译成英语：明天18:30见。',
            '只提取时刻并输出JSON：明天18:30见。',
            '只提取时间，保留原文：上午九点见。',
            '只提取时刻，带日期：明天18:30见。',
            '只提取时刻，输出十二小时制：明天18:30见。',
            '明天18:30见。',
        ]
        for prompt in cases:
            with self.subTest(prompt=prompt):self.assertIsNone(clock_extraction(prompt))

    def test_recognized_but_ambiguous_requests_clarify_without_picking_time(self):
        cases=[
            '只提取时刻：9:45到10:15营业。',
            '只提取时刻：9:45和10:15各开一次门。',
            '只提取时刻：9:45见，记住是9:45。',
            '只提取时刻：明天开会。',
            '只提取时刻：晚上十二点见。',
            '只提取时刻：夜里一点见。',
            '只提取时刻：下午十一点见。',
            '只提取时刻：一百二十三点五分。',
            '只提取时刻：九点六十分。',
            '只提取时刻：25:30。',
            '只提取时刻：123:45。',
            '只提取时刻：09:456。',
            '只提取时刻：9:45:30。',
            '只提取时刻：九点三十分五秒。',
            '只提取时刻：上午十二点。',
            '只提取时刻：大概九点左右。',
            '只提取时刻：三点之后半小时见。',
            '只提取时刻：差一刻四点。',
            '只提取时刻：会议不是18:30。',
            '只提取时刻：9:45pm开门。',
            '只提取时刻：9:45Z开门。',
            '只提取时刻：UTC 9:45。',
            '只提取时刻：__import__("os")',
            '只提取时间',
            '只提取时刻。',
        ]
        for prompt in cases:
            with self.subTest(prompt=prompt):
                result=clock_extraction(prompt)
                self.assertIsNotNone(result)
                self.assertEqual(result.outcome,'clarification')
                self.assertNotRegex(result.answer,r'\d{2}:\d{2}')

    def test_registry_does_not_change_money_result(self):
        self.assertEqual(local_response('三杯饮料每杯18元再加12元配送费总共多少钱只给总价').answer,'66 元')
        self.assertEqual(local_response('只提取时刻：18:30开门。').source,'local-clock-extraction-v2')
        self.assertIsNone(local_response('你好'))

    def test_native_known_local_only_and_one_history_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'conversation.json'
            prompt='只给时刻，不要星期几：周六上午九点四十五分开门。'
            with patch.object(native_backend,'generate',side_effect=AssertionError('No model needed')):
                _,answer=native_backend.complete(path=path,base_url='http://127.0.0.1:11434/v1',
                    api_key='',auth_mode='none',model='qwen3.5:9b',persona='test',prompt=prompt)
            self.assertEqual(answer,'09:45')
            self.assertEqual(len(json.loads(path.read_text(encoding='utf-8'))['turns']),1)
            with patch.object(native_backend,'generate',return_value='REMOTE') as upstream:
                _,answer=native_backend.complete(path=path,base_url='https://example.com/v1',
                    api_key='test',auth_mode='api_key',model='qwen3.5:9b',persona='test',prompt=prompt)
            self.assertEqual(answer,'REMOTE');upstream.assert_called_once()


if __name__=='__main__':unittest.main()
