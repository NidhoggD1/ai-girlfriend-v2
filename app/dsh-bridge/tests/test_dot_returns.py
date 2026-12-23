import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

APP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(APP / 'dsh-bridge'))
sys.path.insert(0, str(APP))
import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
import routing
import server
import ui.server as ui

ASYNC_CLIENT = httpx.AsyncClient


class DotReturnTests(unittest.TestCase):
    def setUp(self):
        sync = patch.object(server, 'sync_dot_memory', return_value=True)
        notice = patch.object(server, 'delegation_notice', side_effect=lambda task: {'text': task['reply'], 'leadInSource': 'test'})
        sync.start(); notice.start()
        self.addCleanup(sync.stop); self.addCleanup(notice.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.tasks = self.home / 'tasks'
        self.config = self.home / 'dot.json'
        self.token = 'local-test-' + 'a' * 40
        self.config.write_text(json.dumps({'mode': 'browser', 'browser_token': self.token}), encoding='utf8')
        routing.set_mode('force', config_path=self.config, task_dir=self.tasks)
        self.task = routing.delegate('测试任务', '外部任务', config_path=self.config, task_dir=self.tasks)
        self.action('claim')

    def tearDown(self):
        self.tmp.cleanup()

    def action(self, name, data=None):
        return routing.browser_action(name, data or {}, self.token, config_path=self.config, task_dir=self.tasks)

    def result(self, **changes):
        data = {'id': self.task['id'], 'reply_token': self.task['reply_token'], 'status': 'completed',
                'text': '测试任务已完成', 'message_id': 'dot-message-1'}
        data.update(changes)
        return self.action('result', data)

    def test_wrong_task_or_nonce_cannot_enter_feed(self):
        for data in ({'id': '1-abcdef01'}, {'reply_token': 'b' * 32}, {'status': 'notification'}, {'text': ''}):
            with self.assertRaises(ValueError):
                self.result(**data)
        self.assertEqual(routing.reply_events(self.tasks)['events'], [])

    def test_only_known_task_can_be_watched_and_no_prompt_leaks(self):
        watch = self.action('watch')
        self.assertEqual(watch['tasks'][0]['id'], self.task['id'])
        self.assertNotIn('测试任务', json.dumps(watch, ensure_ascii=False))
        self.assertTrue(self.action('pending')['watching'])

    def test_browser_diagnostics_are_versioned_and_contain_no_credentials(self):
        self.action('heartbeat', {'stage': 'ready', '_client_version': '0.3.1', 'token': 'do-not-echo'})
        diagnostics = routing.status(self.config, self.tasks)['diagnostics']
        self.assertEqual(diagnostics['version'], '0.3.1')
        self.assertEqual(diagnostics['pageState'], 'ready')
        self.assertNotIn('do-not-echo', json.dumps(diagnostics))
        self.assertNotIn(self.token, json.dumps(diagnostics))

    def test_completed_result_is_persistent_and_ack_does_not_regress(self):
        result = self.result()
        self.action('ack', {'id': self.task['id'], 'status': 'sent_to_dot'})
        saved = routing.read_json(self.tasks / (self.task['id'] + '.json'))
        self.assertEqual(saved['status'], 'dot_completed')
        feed = routing.reply_events(self.tasks)
        self.assertEqual(feed['events'][0]['id'], result['eventId'])
        public = json.dumps(feed)
        self.assertNotIn(self.task['reply_token'], public)
        self.assertNotIn(self.token, public)
        self.assertNotIn('message_id', public)
        self.assertFalse(self.action('pending')['watching'])

    def test_duplicate_message_and_duplicate_body_are_idempotent(self):
        self.result(status='progress')
        self.assertTrue(self.result(status='progress', message_id='different-id')['duplicate'])
        self.assertTrue(self.result(status='progress', text='edited old message')['duplicate'])
        self.assertEqual(len(routing.reply_events(self.tasks)['events']), 1)

    def test_terminal_result_cannot_be_replaced_by_late_progress(self):
        self.result()
        with self.assertRaises(ValueError):
            self.result(status='progress', text='late', message_id='dot-message-2')

    def test_confirmation_and_progress_are_not_reported_as_completed(self):
        self.result(status='needs_input')
        self.assertEqual(routing.read_json(self.tasks / (self.task['id'] + '.json'))['status'], 'dot_needs_input')
        self.assertTrue(self.action('pending')['watching'])
        self.result(status='progress', text='继续处理中', message_id='dot-message-2')
        self.assertEqual(len(routing.reply_events(self.tasks)['events']), 2)

    def test_event_cursor_and_speech_claim_survive_reloads(self):
        self.result(status='progress')
        first = routing.reply_events(self.tasks)
        done = self.result(text='完成', message_id='dot-message-2')
        newer = routing.reply_events(self.tasks, first['cursor'])
        self.assertEqual([event['id'] for event in newer['events']], [done['eventId']])
        self.assertTrue(routing.reply_event(self.tasks, done['eventId'], claim=True)['claimed'])
        self.assertFalse(routing.reply_event(self.tasks, done['eventId'], claim=True)['claimed'])
        self.assertTrue(routing.reply_event(self.tasks, done['eventId'])['speech_claimed'])

    def test_feed_endpoint_and_unknown_event(self):
        self.result()
        with patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)), TestClient(server.app) as client:
            self.assertEqual(len(client.get('/dot/events').json()['events']), 1)
            self.assertEqual(client.get('/dot/events', params={'after': 'invalid'}).status_code, 400)
            self.assertEqual(client.get('/dot/events/' + 'a' * 32).status_code, 404)

    def test_explicit_followup_queues_new_correlated_task_without_auto_approval(self):
        result = self.result(status='needs_input', text='请你确认后继续')
        with patch.object(server, '_cfg', {'routing_enabled': True}), patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)), TestClient(server.app) as client:
            response = client.post('/dot/events/' + result['eventId'] + '/reply', json={'text': '先解释一下影响，不要执行'})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()['status'], 'queued')
            child = routing.read_json(self.tasks / (response.json()['id'] + '.json'))
            self.assertEqual(child['parentTaskId'], self.task['id'])
            self.assertIn('先解释一下影响，不要执行', child['prompt'])
            self.assertNotEqual(child['reply_token'], self.task['reply_token'])
            self.assertNotIn('reply_token', response.json())
            self.assertEqual(client.post('/dot/events/' + result['eventId'] + '/reply', json={'text': ''}).status_code, 400)

    def test_speech_only_uses_stored_task_result_and_bounds_length(self):
        event = {'status': 'needs_input', 'text': '请确认 https://example.com/secret ' + '测' * 800}
        requests = []
        def upstream(request):
            requests.append(json.loads(request.content))
            return httpx.Response(200, content=b'RIFF-test-audio', headers={'Content-Type': 'audio/wav'})
        with patch.object(ui, 'dot_event_request', new=AsyncMock(return_value=httpx.Response(200, json=event))), \
                patch.object(ui.httpx, 'AsyncClient', side_effect=lambda **kw: ASYNC_CLIENT(transport=httpx.MockTransport(upstream), **kw)):
            response = asyncio.run(ui.dot_event_speech('a' * 32))
        self.assertEqual(response.media_type, 'audio/wav')
        self.assertIn('需要你确认', requests[0]['text'])
        self.assertNotIn('example.com', requests[0]['text'])
        self.assertLess(len(requests[0]['text']), 550)

    def test_speech_unknown_event_never_calls_tts(self):
        with patch.object(ui, 'dot_event_request', new=AsyncMock(side_effect=HTTPException(404, 'not found'))), \
                patch.object(ui.httpx, 'AsyncClient') as network:
            with self.assertRaises(HTTPException):
                asyncio.run(ui.dot_event_speech('a' * 32))
            network.assert_not_called()


if __name__ == '__main__':
    unittest.main()
