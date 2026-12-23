from decimal import Decimal
import json
from pathlib import Path
import random
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from local_calculation import money_total, decimal_number
import native_backend


class MoneyTests(unittest.TestCase):
    def test_varied_baskets_and_fees(self):
        cases=[
            ('三杯饮料每杯18元再加12元配送费总共多少钱只给总价','66 元'),
            ('买五本书，每本16元，另收9元运费。只给总价。','89 元'),
            ('两件商品每件35元，加8元运费，再减10元优惠，总价多少？只给结果。','68 元'),
            ('三包饼干，每包12.5元，配送费7元。总价多少？','44.5 元'),
            ('三杯果汁每杯18元，配送费18元。只说一共多少元。','72 元'),
            ('4本练习册每本13元，运费8元，优惠减6元，最后要付多少？只给金额。','54 元'),
            ('现在改为两份套餐，每份23元，运费只要5元。只给总价。','51 元'),
            ('两杯茶，每杯十八点五元，再加五元包装费。总共多少钱？','42 元'),
            ('两本书每本30元，三杯茶每杯12元，加5元运费。总价多少？','101 元'),
            ('1杯饮料每杯0元。总价多少？','0 元'),
            ('买3包零食，每包12.5元，另收7元配送费。只给总价。','44.5 元'),
            ('买两瓶二锅头，每瓶20元，加5元运费。总价多少？','45 元'),
        ]
        for prompt,expected in cases:
            with self.subTest(prompt=prompt):self.assertEqual(money_total(prompt).answer,expected)

    def test_many_unseen_numeric_combinations(self):
        rng=random.Random(7021)
        for _ in range(100):
            quantity=rng.randint(1,30);price=Decimal(rng.randint(10,900))/10
            fee=rng.randint(0,30);discount=rng.randint(0,5)
            prompt=f'{quantity}本书每本{price}元，加{fee}元运费，再减{discount}元优惠。只给总价。'
            result=money_total(prompt)
            self.assertIsNotNone(result)
            self.assertEqual(Decimal(result.answer.removesuffix(' 元')),quantity*price+fee-discount)

    def test_ambiguous_and_non_calculation_requests_fall_back(self):
        for prompt in [
            '翻译三杯饮料每杯18元再加12元配送费总共多少钱。',
            '不要计算三杯饮料每杯18元再加12元配送费的总价。',
            '“三杯饮料每杯18元再加12元配送费总共多少钱”这句话是什么意思？',
            '三杯饮料每杯18元，不加12元配送费，总共多少钱？',
            '三杯饮料每杯18元，免运费12元，总共多少钱？',
            '第三杯饮料每杯18元，加12元配送费总共多少钱？',
            '两件商品每件100元，打8折，总价多少？',
            '两件商品每件100元，满200减20，总价多少？',
            '如果买两件每件35元或者三件每件30元，总价多少？',
            '三杯饮料每杯18元再加12元配送费和5公里距离，总共多少钱？',
            '三杯饮料每杯18元再加十二手续费，总共多少钱？',
            '三杯饮料每杯18元再加12元配送费，还要五，总共多少钱？',
            '三杯饮料每杯18元再加12元配送费，送到三公里外，总共多少钱？',
            '三杯饮料每杯18元再加12元配送费，共付78元，对吗？',
            '三杯饮料每杯18元，再减100元优惠，总价多少？',
            '三杯饮料每杯18美元，加12美元配送费总共多少钱？',
            '一百二杯茶每杯2元，总价多少？',
            '100001本书每本1元，总价多少？',
            '2本书每本0.123456元，总价多少？',
            '总价多少？__import__("os").system("anything")',
        ]:
            with self.subTest(prompt=prompt):self.assertIsNone(money_total(prompt))

    def test_chinese_numbers_and_ambiguity(self):
        for text,value in [('十八',18),('十二点五',Decimal('12.5')),('一百零二',102),('一千零二十',1020),('二万三千',23000)]:
            self.assertEqual(decimal_number(text),value)
        for text in ['一百二','一千五','一万五','十百','十一二']:
            with self.assertRaises(ValueError):decimal_number(text)

    def test_native_complete_uses_local_result_once_without_upstream(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'conversation.json'
            with patch.object(native_backend,'generate',side_effect=AssertionError('Must not call model')):
                _,answer=native_backend.complete(path=path,base_url='http://127.0.0.1:11434/v1',
                    api_key='',auth_mode='none',model='qwen3.5:9b',persona='test',
                    prompt='三杯饮料每杯18元再加12元配送费总共多少钱只给总价')
            self.assertEqual(answer,'66 元')
            self.assertEqual(len(json.loads(path.read_text(encoding='utf-8'))['turns']),1)

    def test_remote_provider_keeps_normal_model_path(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(native_backend,'generate',return_value='REMOTE') as model:
            _,answer=native_backend.complete(path=Path(directory)/'conversation.json',base_url='https://example.com/v1',
                api_key='test',auth_mode='api_key',model='qwen3.5:9b',persona='test',
                prompt='三杯饮料每杯18元再加12元配送费总共多少钱只给总价')
            self.assertEqual(answer,'REMOTE');model.assert_called_once()


if __name__=='__main__':unittest.main()
