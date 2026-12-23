import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import httpx
from fastapi.testclient import TestClient
import routing
import server

CLIENT = httpx.Client


class RoutingTests(unittest.TestCase):
    def setUp(self):
        sync = patch.object(server, 'sync_dot_memory', return_value=True)
        notice = patch.object(server, 'delegation_notice', side_effect=lambda task: {'text': task['reply'], 'leadInSource': 'test'})
        sync.start(); notice.start()
        self.addCleanup(sync.stop); self.addCleanup(notice.stop)
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = self.root / 'dot.json'
        self.tasks = self.root / 'tasks'
        routing.set_mode('force', config_path=self.config, task_dir=self.tasks)

    def tearDown(self):
        self.temp.cleanup()

    def delegate(self, **kwargs):
        return routing.delegate('这是测试任务', '外部操作', config_path=self.config, task_dir=self.tasks, **kwargs)






    def browser_setup(self):
        self.token = 'test-token-' + 'a' * 40
        self.config.write_text(json.dumps({'mode': 'browser', 'browser_token': self.token}), encoding='utf8')

    def browser(self, action, data=None, token=None):
        return routing.browser_action(action, data or {}, self.token if token is None else token,
                                      config_path=self.config, task_dir=self.tasks)

    def test_browser_queue_requires_auth_and_never_double_claims(self):
        self.browser_setup()
        with patch.object(httpx, 'Client') as network:
            queued = self.delegate()
            self.assertEqual(queued['status'], 'queued')
            network.assert_not_called()
        with self.assertRaises(PermissionError):
            self.browser('claim', token='wrong')
        task = self.browser('claim')['task']
        self.assertEqual(task['id'], queued['id'])
        self.assertIsNone(self.browser('claim')['task'])
        self.browser('ack', {'id': task['id'], 'status': 'sent_to_dot'})
        self.assertIsNone(self.browser('claim')['task'])
        self.browser('ack', {'id': task['id'], 'status': 'delivery_unknown'})
        self.assertEqual(routing.read_json(self.tasks / (task['id'] + '.json'))['status'], 'sent_to_dot')
        public = routing.status(self.config, self.tasks)
        self.assertNotIn(self.token, json.dumps(public))
        self.assertEqual(public['dot'], 'browser_online')

    def test_browser_old_queue_expires_without_delivery(self):
        self.browser_setup()
        with patch.object(routing.time, 'time', return_value=100):
            task = self.delegate()
        self.assertIsNone(self.browser('claim')['task'])
        self.assertEqual(routing.read_json(self.tasks / (task['id'] + '.json'))['status'], 'expired')

    def test_browser_pending_only_checks_queue_without_claiming(self):
        self.browser_setup()
        self.assertFalse(self.browser('pending')['pending'])
        task = self.delegate()
        self.assertTrue(self.browser('pending')['pending'])
        saved = routing.read_json(self.tasks / (task['id'] + '.json'))
        self.assertEqual(saved['status'], 'queued')
        self.assertNotIn('prompt', self.browser('pending'))
        self.assertEqual(self.browser('claim')['task']['id'], task['id'])

    def test_browser_pending_expires_old_requests(self):
        self.browser_setup()
        with patch.object(routing.time, 'time', return_value=100):
            task = self.delegate()
        self.assertFalse(self.browser('pending')['pending'])
        self.assertEqual(routing.read_json(self.tasks / (task['id'] + '.json'))['status'], 'expired')

    def test_browser_stale_claim_is_not_retried(self):
        self.browser_setup()
        task = self.delegate()
        self.browser('claim')
        path = self.tasks / (task['id'] + '.json')
        saved = routing.read_json(path)
        saved['claimed_at'] = 0
        routing.write_json(path, saved)
        self.assertIsNone(self.browser('claim')['task'])
        self.assertEqual(routing.read_json(path)['status'], 'delivery_unknown')

    def test_browser_ack_rejects_path_traversal_and_fake_completion(self):
        self.browser_setup()
        with self.assertRaises(ValueError):
            self.browser('ack', {'id': '../config', 'status': 'sent_to_dot'})
        task = self.delegate()
        self.browser('claim')
        with self.assertRaises(ValueError):
            self.browser('ack', {'id': task['id'], 'status': 'completed'})

    def test_browser_endpoint_authentication(self):
        self.browser_setup()
        with patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)):
            with TestClient(server.app) as client:
                self.assertEqual(client.post('/dot/browser/claim', json={}).status_code, 401)
                result = client.post('/dot/browser/claim', json={}, headers={'Authorization': 'Bearer ' + self.token})
                self.assertEqual(result.status_code, 200)
                self.assertIsNone(result.json()['task'])





    def test_explicit_queue_preserves_original_and_never_calls_native_in_both_formats(self):
        self.browser_setup()
        cfg = {'backend': 'native', 'routing_enabled': True}
        prompt = '请转给 Dot：“不要发送给客户”，先整理草稿。'
        with patch.object(server, '_cfg', cfg), \
                patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)), \
                patch.object(server, 'native_chat_completion') as native:
            client = TestClient(server.app)
            for stream in (False, True):
                result = client.post('/v1/chat/completions', json={
                    'model': 'test', 'stream': stream, 'messages': [{'role': 'user', 'content': prompt}]})
                self.assertEqual(result.status_code, 200)
                self.assertIn('队列', result.text)
            native.assert_not_called()
            client.close()
        tasks = [routing.read_json(p) for p in self.tasks.glob('*.json')]
        self.assertEqual(len(tasks), 2)
        self.assertTrue(all(t['prompt'] == prompt and t['status'] == 'queued' for t in tasks))
        self.assertEqual(routing.status(self.config, self.tasks)['policy'], 'manual_switch')



    def test_unconfigured_relay_never_claims_delivery(self):
        with patch.dict('os.environ', {'DOT_BRIDGE_URL': ''}), patch.object(httpx, 'Client') as network:
            task = self.delegate()
            self.assertEqual(task['status'], 'not_configured')
            self.assertIn('没有发送', task['reply'])
            network.assert_not_called()
            self.assertTrue((self.tasks / (task['id'] + '.json')).exists())

    def relay(self, responder):
        self.config.write_text(json.dumps({'url': 'http://127.0.0.1:9999/relay', 'target': 'my-dot'}), encoding='utf8')
        with patch.dict('os.environ', {'DOT_BRIDGE_URL': '', 'DOT_BRIDGE_TOKEN': 'relay-secret'}), \
                patch.object(httpx, 'Client', side_effect=lambda **kw: CLIENT(transport=httpx.MockTransport(responder), **kw)):
            return self.delegate()

    def test_completed_ack_requires_matching_id_and_result(self):
        def responder(request):
            body = json.loads(request.content)
            self.assertEqual(body['message'], '这是测试任务')
            self.assertNotIn('api_key', body)
            self.assertEqual(request.headers['Idempotency-Key'], body['request_id'])
            return httpx.Response(200, json={'request_id': body['request_id'], 'status': 'completed', 'reply': '测试完成'})
        task = self.relay(responder)
        self.assertEqual(task['status'], 'completed')
        self.assertNotIn('relay-secret', (self.tasks / (task['id'] + '.json')).read_text(encoding='utf8'))

    def test_accepted_is_not_reported_as_completed(self):
        task = self.relay(lambda r: httpx.Response(200, json={'request_id': json.loads(r.content)['request_id'], 'status': 'accepted'}))
        self.assertEqual(task['status'], 'accepted')
        self.assertIn('尚未', task['reply'])

    def test_mismatched_ack_is_unconfirmed(self):
        task = self.relay(lambda r: httpx.Response(200, json={'request_id': 'wrong', 'status': 'completed', 'reply': 'done'}))
        self.assertEqual(task['status'], 'unconfirmed')

    def test_timeout_is_unknown_and_not_retried(self):
        count = []
        def responder(request):
            count.append(True)
            raise httpx.ReadTimeout('test', request=request)
        self.assertEqual(self.relay(responder)['status'], 'delivery_unknown')
        self.assertEqual(len(count), 1)

    def test_bridge_intercepts_dot_before_chat_or_memory(self):
        client = TestClient(server.app)
        cfg = {'backend': 'native', 'routing_enabled': True, 'routing_home': str(self.tasks)}
        with patch.object(server, '_cfg', cfg), patch.object(server, '_store', None), \
                patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)), \
                patch.dict('os.environ', {'DOT_BRIDGE_URL': ''}), patch.object(server, 'native_chat_completion') as model:
            response = client.post('/v1/chat/completions', json={
                'model': 'test', 'messages': [{'role': 'user', 'content': '交给 Dot 创建桌面文件'}]})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['routing']['status'], 'not_configured')
            model.assert_not_called()
            self.assertIsNone(server._store)
        client.close()


if __name__ == '__main__':
    unittest.main()
