"""Conservative monetary totals, with Decimal and full numeric coverage.

Not a natural-language classifier or general code executor. Unknown units,
ambiguous discounts/conditions, quotations, and unconsumed numbers fall back
to the normal model path. No eval, shell, files, network or LLM calls.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
import re

NUM = r'(?:\d+(?:\.\d+)?|[零〇一二两三四五六七八九十百千万亿]+(?:点[零〇一二两三四五六七八九]+)?)'
UNIT = r'(?:公斤|千克|件|杯|份|本|包|个|盒|瓶|袋|支|套|斤)'
DIGITS = dict(zip('零〇一二两三四五六七八九', [0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9]))
SMALL = {'十': 10, '百': 100, '千': 1000}
BLOCK = re.compile(r'''翻译|改写|总结|引用|解释|步骤|列式|怎么算|如何|为什么|推导|比较|哪个|分别|不|未|无|免|别算|折|%|％|税|汇率|利息|分期|平方|大约|可能|预计|如果|或者|至少|最多|抵扣|满减|返现|赠|包含|少买|多买|退货|退回|剩下|退掉|第|[“”‘’「」『』"'\[\]{}]''')
INTENT = re.compile(r'总价|总共多少(?:钱|元)|一共多少(?:钱|元)|合计|总金额|应付|最后要付多少')


@dataclass(frozen=True)
class MoneyTotal:
    answer: str
    # Decimal strings, for tests/audit; not chain-of-thought or free-form code.
    terms: tuple[str, ...]
    source: str = 'local-money-total-v1'


def decimal_number(text: str) -> Decimal:
    if re.fullmatch(r'\d+(?:\.\d+)?', text):
        return Decimal(text)
    whole, dot, fraction = text.partition('点')
    if not whole or (dot and (not fraction or any(c not in DIGITS for c in fraction))):
        raise ValueError('Unsupported numeral')
    if all(c in DIGITS for c in whole):
        integer = int(''.join(str(DIGITS[c]) for c in whole))
    else:
        total = section = digit = 0
        last_small = 10000
        for c in whole:
            if c in DIGITS:
                if digit: raise ValueError('Ambiguous numeral')
                digit = DIGITS[c]
            elif c in SMALL:
                unit = SMALL[c]
                if unit >= last_small: raise ValueError('Unordered units')
                section += (digit or 1) * unit
                digit = 0
                last_small = unit
            elif c == '万':
                total += (section + digit) * 10000
                section = digit = 0
                last_small = 10000
            else:
                raise ValueError('Unsupported large numeral')
        if digit and last_small > 10:
            tail = re.split('[十百千万]', whole)[-1]
            if not tail.startswith(('零','〇')):
                raise ValueError('Ambiguous abbreviated numeral')
        integer = total + section + digit
    return Decimal(str(integer) + ('.' + ''.join(str(DIGITS[c]) for c in fraction) if dot else ''))


def money_total(prompt: str) -> MoneyTotal | None:
    if not isinstance(prompt, str) or not 1 <= len(prompt) <= 320 or not INTENT.search(prompt) or BLOCK.search(prompt):
        return None
    if any(c in prompt for c in ('-', '−', '/', '=', '×', '*', '(', ')', '（', '）')):
        return None  # This parser only accepts explicit basket/fee descriptions.
    consumed = []
    terms = []
    amount = Decimal(0)
    try:
        prices = list(re.finditer(rf'每(?P<unit>{UNIT})(?P<price>{NUM})元', prompt))
        if not 1 <= len(prices) <= 5:
            return None
        previous_end = 0
        for price in prices:
            unit = price.group('unit')
            counts = list(re.finditer(rf'(?P<count>{NUM}){re.escape(unit)}', prompt[previous_end:price.start()]))
            if len(counts) != 1:
                return None
            count = counts[0]
            count_start = previous_end + count.start('count')
            count_end = previous_end + count.end('count')
            if price.start() - count_end > 24:
                return None
            quantity, value = decimal_number(count.group('count')), decimal_number(price.group('price'))
            if (not 0 < quantity <= 100000 or not 0 <= value <= 1000000
                or any(len(v.as_tuple().digits)>12 or v.as_tuple().exponent < -4 for v in (quantity,value))):
                return None
            amount += quantity * value
            terms.append(f'{quantity}*{value}')
            consumed.extend([(count_start, count_end), price.span('price')])
            previous_end = price.end()

        for value_match in re.finditer(rf'(?P<value>{NUM})元', prompt):
            span = value_match.span('value')
            if span in consumed:
                continue
            left = prompt[max(0, value_match.start()-10):value_match.start()]
            right = prompt[value_match.end():value_match.end()+10]
            negative = bool(re.search(r'(?:再减|减去|减|优惠|优惠券|立减)\s*$', left)
                            or re.match(r'\s*(?:优惠|优惠券|折扣)', right))
            positive = bool(re.search(r'(?:另加|再加|另收|加上|加|运费|配送费|服务费|包装费)(?:只要|是|为|共|收)?\s*$', left)
                            or re.match(r'\s*(?:配送费|运费|服务费|包装费)', right))
            if negative == positive:
                return None
            value = decimal_number(value_match.group('value'))
            if not 0 <= value <= 1000000 or len(value.as_tuple().digits)>12 or value.as_tuple().exponent < -4:
                return None
            amount += -value if negative else value
            terms.append(('-' if negative else '+') + str(value))
            consumed.append(span)

        # Chinese numeral characters also occur inside ordinary nouns. Only
        # treat an unconsumed Chinese span as a numeric operand when adjacent
        # to a measure/currency or arithmetic marker; Arabic spans are always
        # numeric. This is lexical context, not a product-name whitelist.
        ignored = [m.span() for m in re.finditer('一共|一下|一句话', prompt)]
        for number in re.finditer(NUM, prompt):
            if number.span() in consumed or any(a <= number.start() and number.end() <= b for a,b in ignored):
                continue
            left=prompt[max(0,number.start()-8):number.start()]
            right=prompt[number.end():number.end()+8]
            if (re.search(r'\d',number.group())
                or re.match(rf'(?:{UNIT}|元|块|角|分|箱|张|辆|天|小时|点|分钟|秒|公里|米|倍|折|手续费|费用|价格|成本)',right)
                or re.match(r'^(?:[，。；？！,.!?;]|$)',right)
                or re.search(r'(?:另|再加|加|另收|收|减去|减|优惠|抵|共|合计|还有|要|需|支付|额外)\s*$',left)):
                return None
        if not Decimal(0) <= amount <= Decimal('1000000000') or amount.as_tuple().exponent < -4:
            return None
        text = format(amount, 'f').rstrip('0').rstrip('.') if '.' in format(amount, 'f') else format(amount, 'f')
        return MoneyTotal(text + ' 元', tuple(terms))
    except (ValueError, InvalidOperation, OverflowError):
        return None
