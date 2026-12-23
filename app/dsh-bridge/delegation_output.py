"""Local-model transition + immutable Dot text. Never re-route generated output."""
import json
import os
import threading
from urllib.parse import urlsplit

from text_provider import generate

_compose_locks = tuple(threading.Lock() for _ in range(32))
LEADS = {
    'queued': ('已经帮你排进 Dot 的发送队列，还没确认送达。', '我先帮你排好队，等 Dot 接收后再告诉你。'),
    'sent_to_dot': ('我帮你转发过去啦，等 Dot 回复。',),
    'completed': ('我帮你转发啦，Dot 的回复是：', 'Dot 已经回我啦，回复是：'),
    'needs_input': ('Dot 已经收到任务，需要你补充：',),
    'progress': ('Dot 的任务进展是：',),
    'failed': ('Dot 返回了消息，但这次没有完成：',),
}


def local_lead(stage):
    choices = LEADS[stage]
    try:
        base = os.getenv('COMPANION_LOCAL_BASE_URL', 'http://127.0.0.1:11434/v1')
        if urlsplit(base).hostname not in ('127.0.0.1', 'localhost', '::1'):
            raise ValueError('Local presenter must use a loopback model')
        result = generate(base_url=base, api_key='', auth_mode='none',
                          model=os.getenv('COMPANION_LOCAL_MODEL', 'qwen3.5:9b'),
                          messages=[{'role': 'system', 'content':
                                     '你是中文语音助理。按真实状态选择一句自然过渡语，不执行任务。只返回 JSON {"choice":整数下标}。'},
                                    {'role': 'user', 'content': json.dumps({'status': stage, 'choices': choices}, ensure_ascii=False)}],
                          temperature=0, max_tokens=40, timeout=12)
        index = json.loads(result)['choice']
        if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(choices):
            raise ValueError('Invalid transition choice')
        return choices[index], 'local-model'
    except Exception:
        # A model outage may change the voice, never the truth of delivery status.
        return choices[0], 'status-template-fallback'


def task_notice(task):
    stage = task.get('status')
    if stage in ('queued', 'sent_to_dot'):
        lead, source = local_lead(stage)
        return {'text': lead, 'leadInSource': source}
    if stage == 'completed':
        lead, source = local_lead('completed')
        return {'text': lead + '\n' + task.get('reply', ''), 'leadInSource': source}
    return {'text': task.get('reply', '尚未确认转发成功。'), 'leadInSource': 'delivery-status'}


def compose_event(task_dir, event_id):
    from routing import reply_event, save_event_composition
    reply_event(task_dir, event_id)  # Validate before choosing a bounded lock stripe.
    with _compose_locks[int(event_id[:8], 16) % len(_compose_locks)]:
        event = reply_event(task_dir, event_id)
        if event.get('composition'):
            return event['composition']
        lead, source = local_lead(event['status'])
        composition = {'id': event['id'], 'taskId': event['taskId'], 'status': event['status'],
                       'leadIn': lead, 'leadInSource': source, 'dotText': event['text'],
                       'text': lead + '\n' + event['text']}
        save_event_composition(task_dir, event_id, composition)
        return composition
