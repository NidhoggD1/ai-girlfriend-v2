"""Explicit single-clock extraction; recognized ambiguous requests ask to clarify.

No relative-date calculation, scheduling, inference from context or LLM calls.
"""
from dataclasses import dataclass
import re
from local_calculation import decimal_number

NUMBER = r'(?:\d{1,2}|[零〇一二两三四五六七八九十]{1,4})'
PERIOD = r'(?:凌晨|清晨|清早|早上|早晨|早间|上午|中午|下午|午后|傍晚|晚上|晚间|夜里|夜间|午夜)'
PATTERN = re.compile(
    rf'(?P<period>{PERIOD})?\s*(?<![\d:])(?P<hour>{NUMBER})\s*'
    rf'(?:(?P<colon>[:：])\s*(?P<colon_minute>\d{{2}})(?!\d|[:：])'
    rf'|(?:点|时)(?:(?P<fraction>半|一刻|三刻)|\s*(?P<minute>{NUMBER})分?)?)')
REQUEST = re.compile(r'^\s*(?:请)?(?:从(?:这句话|下面这句话|下文|以下内容)中)?'
                     r'(?:只|仅)(?:提取|输出|给出|给)(?:二十四小时制的|24小时制的)?(?:时间|时刻)')
REJECT_DIRECTIVE = re.compile(r'翻译|改写|解释这句话|意思|不要提取|不用提取|别提取|不必提取|不是让你提取|不要回答|不用回答|别回答|不要输出')
OTHER_FORMAT = re.compile(r'JSON|原样|原文|保留原|不转换|不转成|英文|英语|汉字|中文数字|12小时|十二小时|带日期|包含日期',re.IGNORECASE)
REJECT_SOURCE = re.compile(rf'(?:到|至)\s*(?:{PERIOD})?\s*{NUMBER}|之间|范围|区间|或者|或是|不确定|大概|大约|左右|前后|可能|最早|最晚|至少|最多|时区|UTC|GMT|北京时间|当地时间|小时|分钟|秒|之后|以后|之前|提前|推迟|延后|过|差|不是|并非|不在|取消|没定|\d{{1,2}}[:：]\d{{2}}[:：]\d{{2}}|\d[:：]\d{{2}}\s*(?:[aApP]\.?[mM]|[Zz])|(?:负|minus)')


@dataclass(frozen=True)
class ClockExtraction:
    answer: str
    source: str = 'local-clock-extraction-v2'
    outcome: str = 'extracted'
    reason: str | None = None


def clarification(reason: str) -> ClockExtraction:
    messages={
        'multiple':'文本中有多个时刻，请说明要提取哪一个，或是否需要全部。',
        'missing':'文本中没有找到明确时刻，请补充具体时间。',
        'ambiguous':'这段时间表述有范围、条件或歧义，请指定一个明确时刻。',
        'invalid':'无法确定有效时刻，请核对小时、分钟和上午或下午的表述。',
    }
    return ClockExtraction(messages[reason],outcome='clarification',reason=reason)


def clock_extraction(prompt: str) -> ClockExtraction | None:
    if not isinstance(prompt,str) or not 1 <= len(prompt) <= 500:
        return None
    match=REQUEST.match(prompt)
    if not match or REJECT_DIRECTIVE.search(prompt[:match.end()]):
        return None
    # The anchored request defines the boundary. ASR punctuation is unstable:
    # never split on a later sentence-final period or a clock's own colon.
    # Keep the complete remaining text and inspect clocks in it, even with no
    # punctuation. These local guard copies never rewrite the user's message.
    source=prompt[match.end():].lstrip(' \t\r\n,，:：。;；')
    candidates=list(PATTERN.finditer(source))
    prefix=prompt[:match.end()] + source[:candidates[0].start() if candidates else len(source)]
    # Negative date-output constraints are allowed, not requests for a date.
    guard=re.sub(r'(?:不要|不需要|无需|不用|不必|不)(?:输出|提供|带|包含)?日期','',prompt)
    prefix_guard=re.sub(r'(?:不要|不需要|无需|不用|不必|不)(?:输出|提供|带|包含)?日期','',prefix)
    if (REJECT_DIRECTIVE.search(guard) or OTHER_FORMAT.search(guard)
        or '秒' in prefix_guard):
        return None  # Unknown/contrary output requirements belong to the model.
    if not source:
        return clarification('missing')
    found=candidates
    if len(found)>1:
        return clarification('multiple')
    if REJECT_SOURCE.search(source):
        return clarification('ambiguous')
    if not found:
        return clarification('missing')
    item=found[0]
    # Reject invalid clocks rather than accepting a valid substring of them.
    numeric_chars='0123456789零〇一二两三四五六七八九十百千万亿'
    if (item.start()>0 and source[item.start()-1] in ('' if item['period'] else numeric_chars)+':：负-'
        or item.end()<len(source) and source[item.end()] in numeric_chars+':：秒'):
        return clarification('invalid')
    try:
        hour=int(decimal_number(item['hour']))
        minute=(int(item['colon_minute']) if item['colon'] else
                {'半':30,'一刻':15,'三刻':45}.get(item['fraction'],0) if item['fraction'] else
                int(decimal_number(item['minute'])) if item['minute'] else 0)
    except (ValueError,TypeError):
        return clarification('invalid')
    period={'清早':'清晨','早间':'早晨','午后':'下午','晚间':'晚上','夜间':'夜里'}.get(item['period'],item['period'])
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        return clarification('invalid')
    if period:
        if not 0 <= hour <= 12 or (hour==0 and period not in ('凌晨','午夜')):
            return clarification('invalid')
        if period in ('凌晨','清晨','早上','早晨','上午','午夜'):
            if hour==12:
                if period in ('凌晨','午夜'):hour=0
                else:return clarification('invalid')
            if period=='午夜' and hour!=0:return clarification('invalid')
        elif period=='中午':
            if hour not in (11,12):return clarification('ambiguous')
        else:
            if hour==12:return clarification('ambiguous')
            if period=='下午' and not 1 <= hour <= 6:return clarification('ambiguous')
            if period=='傍晚' and not 5 <= hour <= 7:return clarification('ambiguous')
            if period in ('晚上','夜里') and not 6 <= hour <= 11:return clarification('ambiguous')
            hour+=12
    return ClockExtraction(f'{hour:02d}:{minute:02d}')
