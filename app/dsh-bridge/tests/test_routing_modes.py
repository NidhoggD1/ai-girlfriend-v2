import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

APP = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(APP / 'dsh-bridge'), str(APP)]
import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
import routing
import server
import ui.server as ui
from routing_policy import RoutingRequest, RoutingDecision, ManualRoutingPolicy, route_request

ASYNC_CLIENT = httpx.AsyncClient


class RoutingModeTests(unittest.TestCase):
    def setUp(self):
        sync = patch.object(server, 'sync_dot_memory', return_value=True)
        notice = patch.object(server, 'delegation_notice', side_effect=lambda task: {'text': task['reply'], 'leadInSource': 'test'})
        sync.start(); notice.start()
        self.addCleanup(sync.stop); self.addCleanup(notice.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.config = self.home / 'dot.json'
        self.tasks = self.home / 'tasks'
        self.token = 'a' * 40
        routing.write_json(self.config, {'mode': 'browser', 'browser_token': self.token})
        self.paths = patch.object(server, 'routing_paths', return_value=(self.config, self.tasks))
        self.cfg = patch.object(server, '_cfg', {'backend': 'native', 'routing_enabled': True})
        self.paths.start(); self.cfg.start()
        self.client = TestClient(server.app)

    def tearDown(self):
        self.client.close(); self.paths.stop(); self.cfg.stop(); self.tmp.cleanup()

    def mode(self, value):
        return routing.set_mode(value, config_path=self.config, task_dir=self.tasks)

    def delegate(self, text='任何消息'):
        return routing.delegate(text, 'manual', config_path=self.config, task_dir=self.tasks)

    def browser(self, action, data=None, **kwargs):
        return routing.browser_action(action, data or {}, self.token,
                                      config_path=self.config, task_dir=self.tasks, **kwargs)

    def test_default_off_and_corrupt_settings_fail_closed(self):
        self.assertEqual(self.client.get('/routing/settings').json()['effectiveMode'], 'off')
        with self.assertRaises(PermissionError): self.delegate('请转给 Dot：测试')
        self.assertFalse(self.tasks.exists())
        routing.settings_path(self.config).write_text('{broken', encoding='utf8')
        state = self.client.get('/routing/settings').json()
        self.assertEqual(state['effectiveMode'], 'off'); self.assertFalse(state['valid'])
        with self.assertRaises(PermissionError): self.delegate()

    def test_persisted_two_modes_and_unknown_modes_are_rejected(self):
        self.assertEqual(self.client.put('/routing/settings', json={'mode': 'force'}).json()['effectiveMode'], 'force')
        self.assertEqual(routing.read_json(routing.settings_path(self.config))['mode'], 'force')
        for payload in [{'mode': 'auto'}, {'mode': True}, {'mode': 'explicit_only'}, {'mode': 'force', 'policy': 'LLM'}]:
            self.assertEqual(self.client.put('/routing/settings', json=payload).status_code, 422)
        self.assertEqual(self.client.get('/routing/settings').json()['mode'], 'force')
        self.assertEqual(self.client.put('/routing/settings', json={'mode': 'off'}).json()['effectiveMode'], 'off')

    def test_manual_decision_never_reads_text_or_calls_network(self):
        with patch.object(httpx, 'Client', side_effect=AssertionError('No classifier/network')):
            for text in ['测试', '可以给dot发一条测试消息吗', '不要转发', '请转给Dot：测试', '普通闲聊', '打开桌面文件']:
                self.assertEqual(routing.decide(text, mode='off')['route'], 'framework')
                self.assertEqual(routing.decide(text, mode='force')['route'], 'dot')
        with self.assertRaises(ValueError): ManualRoutingPolicy('auto')

    def test_reserved_policy_contract_is_separate_from_manual_switch(self):
        class FuturePolicy:
            def decide(self, request): return RoutingDecision('framework', request.source)
        result = route_request(RoutingRequest('data', source='future-test'), FuturePolicy())
        self.assertEqual(result.reason, 'future-test')
        self.assertEqual(result.route, 'framework')

    def test_force_all_chat_formats_bypass_local_model_and_keep_original(self):
        self.mode('force')
        prompts=['可以给dot发一条测试消息吗','测试','不要转发',
                 '只提取时刻：明天18:30见。','三杯饮料每杯18元再加12元配送费总共多少钱只给总价']
        with patch.object(server, 'native_chat_completion', side_effect=AssertionError('No local model')):
            for stream in (False, True):
                for text in prompts:
                    result = self.client.post('/v1/chat/completions', json={
                        'stream': stream, 'model': 'test', 'messages': [{'role': 'user', 'content': text}]})
                    self.assertEqual(result.status_code, 200)
        tasks = [routing.read_json(p) for p in self.tasks.glob('*.json')]
        self.assertEqual(len(tasks), 2*len(prompts))
        self.assertTrue(all(t['status'] == 'queued' for t in tasks))
        self.assertEqual({t['prompt'] for t in tasks},set(prompts))

    def test_off_never_forwards_even_explicit_words_or_client_override(self):
        with patch.object(server, 'native_chat_completion', return_value={'reply': 'local'}) as native, \
                patch.object(routing, 'delegate') as delegate:
            for text in ['请转给Dot：测试', '让dot处理', '可以给dot发一条测试消息吗']:
                result = self.client.post('/v1/chat/completions', json={
                    'routingMode': 'force', 'messages': [{'role': 'user', 'content': text}]})
                self.assertEqual(result.status_code, 200)
                self.assertIn('开关', native.call_args.args[2])
            delegate.assert_not_called()
            self.assertEqual(native.call_count, 3)

    def test_model_error_does_not_enable_forwarding(self):
        with patch.object(server, 'native_chat_completion', side_effect=HTTPException(502, 'model down')), \
                patch.object(routing, 'delegate') as delegate:
            r = self.client.post('/v1/chat/completions', json={'messages': [{'role': 'user', 'content': '测试'}]})
            self.assertEqual(r.status_code, 502); delegate.assert_not_called()

    def test_off_cancels_queued_and_blocks_claim_and_followup(self):
        self.mode('force'); task = self.delegate()
        state = self.client.put('/routing/settings', json={'mode': 'off'}).json()
        self.assertEqual(state['cancelledQueued'], 1)
        self.assertEqual(routing.read_json(self.tasks / (task['id'] + '.json'))['status'], 'cancelled')
        self.assertFalse(self.browser('pending')['pending'])
        self.assertIsNone(self.browser('claim')['task'])
        r = self.client.post('/dot/events/' + 'a' * 32 + '/reply', json={'text': '继续'})
        self.assertEqual(r.status_code, 409)
        self.mode('force'); self.assertIsNone(self.browser('claim')['task'])

    def test_decision_before_off_cannot_enqueue_after_off(self):
        self.mode('force'); self.assertEqual(routing.decide('data', mode='force')['route'], 'dot')
        self.mode('off')
        with self.assertRaises(PermissionError): self.delegate()
        self.assertEqual(list(self.tasks.glob('*.json')), [])

    def test_legacy_pending_tasks_are_not_resurrected_when_enabling(self):
        routing.write_json(self.tasks / '1-aaaaaaaa.json', {'id': '1-aaaaaaaa', 'status': 'queued', 'created': 1})
        state = self.mode('force')
        self.assertEqual(state['cancelledQueued'], 1)
        self.assertIsNone(self.browser('claim')['task'])

    def test_off_does_not_claim_recall_but_continues_incoming_results(self):
        self.mode('force'); task = self.delegate(); self.browser('claim')
        state = self.mode('off'); self.assertEqual(state['inFlight'], 1)
        self.browser('ack', {'id': task['id'], 'status': 'sent_to_dot'})
        self.assertTrue(self.browser('pending')['watching'])
        self.browser('result', {'id': task['id'], 'reply_token': task['reply_token'],
                               'status': 'completed', 'text': 'done', 'message_id': 'known-message'})
        self.assertEqual(len(routing.reply_events(self.tasks)['events']), 1)

    def test_disabled_launcher_cannot_enable_or_deliver(self):
        self.mode('force'); self.delegate()
        with patch.object(server, '_cfg', {'routing_enabled': False}):
            self.assertEqual(self.client.put('/routing/settings', json={'mode': 'force'}).status_code, 409)
            self.assertEqual(self.client.get('/routing/settings').json()['effectiveMode'], 'off')
        self.assertIsNone(self.browser('claim', allow_sending=False)['task'])

    def test_ui_proxy_preserves_status_and_sends_no_model_credentials(self):
        seen = []
        def transport(request):
            seen.append(request)
            return httpx.Response(200, json={'mode': 'off', 'effectiveMode': 'off', 'enabled': True})
        with patch.object(ui.httpx, 'AsyncClient', side_effect=lambda **kw: ASYNC_CLIENT(
                transport=httpx.MockTransport(transport), **kw)):
            client = TestClient(ui.app)
            self.assertEqual(client.get('/api/routing/settings').status_code, 200)
            self.assertEqual(client.put('/api/routing/settings', json={'mode': 'off'}).status_code, 200)
            client.close()
        self.assertTrue(all(r.url.path == '/routing/settings' and 'authorization' not in r.headers for r in seen))
