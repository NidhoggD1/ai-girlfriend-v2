import asyncio
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import wave

APP = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(APP / 'dsh-bridge'), str(APP)]
import httpx
from fastapi import HTTPException
from fastapi.testclient import TestClient
import delegation_output as output
import routing
import server
import ui.server as ui
from long_term_memory import MemoryStore

ASYNC_CLIENT = httpx.AsyncClient


class DelegationOutputTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.home = Path(self.tmp.name)
        self.tasks = self.home / 'tasks'; self.config = self.home / 'dot.json'; self.token = 't' * 40
        routing.write_json(self.config, {'mode': 'browser', 'browser_token': self.token})
        routing.set_mode('force', config_path=self.config, task_dir=self.tasks)
        self.store = MemoryStore(self.home / 'memory.db', SimpleNamespace(model_path=self.home / 'missing'))

    def tearDown(self): self.tmp.cleanup()

    def test_local_model_selects_only_truthful_transition(self):
        with patch.object(output, 'generate', return_value='{"choice": 1}') as model:
            text, source = output.local_lead('queued')
            self.assertIn('排好队', text); self.assertEqual(source, 'local-model')
            self.assertEqual(model.call_args.kwargs['base_url'], 'http://127.0.0.1:11434/v1')
        for answer in ['我已经执行成功', '{"choice":true}', '{"choice":99}']:
            with patch.object(output, 'generate', return_value=answer):
                text, source = output.local_lead('queued')
                self.assertIn('还没确认', text); self.assertEqual(source, 'status-template-fallback')

    def test_local_outage_and_remote_presenter_never_block_dot_text(self):
        with patch.object(output, 'generate', side_effect=RuntimeError('offline')):
            self.assertIn('回复是', output.local_lead('completed')[0])
        with patch.dict('os.environ', {'COMPANION_LOCAL_BASE_URL': 'https://example.com/v1'}), \
                patch.object(output, 'generate') as model:
            self.assertEqual(output.local_lead('completed')[1], 'status-template-fallback')
            model.assert_not_called()

    def test_force_ack_memory_receipt_composition_and_restart_recall(self):
        headers = {'Authorization': 'Bearer ' + self.token}
        with patch.object(server, '_cfg', {'backend': 'native', 'routing_enabled': True}), \
                patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)), \
                patch.object(server, 'long_term_store', return_value=self.store), \
                patch.object(output, 'generate', return_value='{"choice":0}') as local:
            client = TestClient(server.app)
            reply = client.post('/v1/chat/completions', json={
                'model': 'ignored-upstream', 'messages': [{'role': 'user', 'content': '帮我做委托测试'}]}).json()
            task_id = reply['routing']['taskId']
            self.assertIn('还没确认送达', reply['choices'][0]['message']['content'])
            self.assertEqual(self.store.delegations()[0]['status'], 'queued')
            claimed = client.post('/dot/browser/claim', headers=headers, json={}).json()['task']
            client.post('/dot/browser/ack', headers=headers, json={'id': task_id, 'status': 'sent_to_dot'}).raise_for_status()
            self.assertEqual(self.store.delegations()[0]['status'], 'sent_to_dot')
            dot_text = '真实结果：测试成功。\n不要改写这段原文。'
            event = client.post('/dot/browser/result', headers=headers, json={
                'id': task_id, 'reply_token': claimed['reply_token'], 'status': 'completed',
                'text': dot_text, 'message_id': 'known-reply'}).json()['eventId']
            before = local.call_count
            composed = client.post('/dot/events/' + event + '/compose').json()
            self.assertEqual(composed['dotText'], dot_text)
            self.assertTrue(composed['text'].endswith(dot_text))
            self.assertIn('转发啦', composed['leadIn'])
            self.assertNotIn(dot_text, json.dumps(local.call_args.kwargs['messages'], ensure_ascii=False))
            self.assertEqual(client.post('/dot/events/' + event + '/compose').json(), composed)
            self.assertEqual(local.call_count, before + 1)
            client.close()
        reopened = MemoryStore(self.home / 'memory.db', SimpleNamespace(model_path=self.home / 'missing'))
        self.assertEqual(len(reopened.delegations()), 1)
        self.assertEqual(reopened.delegations()[0]['status'], 'dot_completed')
        self.assertIn('测试成功', reopened.context('刚刚交给Dot什么'))
        self.assertNotIn(self.token, reopened.context('Dot'))
        self.assertEqual(reopened.facts(), [])

    def test_durable_task_survives_memory_index_failure(self):
        with patch.object(server, '_cfg', {'backend': 'native', 'routing_enabled': True}), \
                patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)), \
                patch.object(server, 'long_term_store', side_effect=OSError('disk unavailable')), \
                patch.object(output, 'generate', return_value='{"choice":0}'):
            client = TestClient(server.app)
            result = client.post('/v1/chat/completions', json={'messages': [{'role': 'user', 'content': 'memory retry'}]}).json()
            self.assertFalse(result['routing']['memorySynced'])
            self.assertTrue((self.tasks / (result['routing']['taskId'] + '.json')).exists())
            client.close()
        with patch.object(server, '_cfg', {'backend': 'native'}), \
                patch.object(server, 'routing_paths', return_value=(self.config, self.tasks)), \
                patch.object(server, 'long_term_store', return_value=self.store):
            self.assertTrue(server.sync_dot_memory()); self.assertTrue(server.sync_dot_memory())
        self.assertEqual(len(self.store.delegations()), 1)

    def test_memory_clear_does_not_reimport_old_task_journals(self):
        task = {'id': '1-aaaaaaaa', 'created': 1, 'status': 'queued', 'prompt': 'old', 'reply': 'pending'}
        self.store.record_delegation(task)
        self.store.clear()
        self.assertFalse(self.store.record_delegation(task))
        self.assertEqual(self.store.delegations(), [])
        self.assertEqual(self.store.stats()['total'], 0)

    def test_unrelated_or_unknown_result_cannot_be_composed(self):
        with patch.object(output, 'generate') as model:
            with self.assertRaises(FileNotFoundError): output.compose_event(self.tasks, 'a' * 32)
            model.assert_not_called()

    def wav(self):
        data = io.BytesIO()
        with wave.open(data, 'wb') as audio:
            audio.setnchannels(1); audio.setsampwidth(2); audio.setframerate(16000); audio.writeframes(b'\0\0' * 1600)
        return data.getvalue()

    def media(self, avatar):
        sent = []
        async def renderer(path, text, notify, **kwargs):
            self.assertTrue(path.is_file())
            await notify({'type': 'lipsync.done', 'url': '/media/result/fake'})
        def upstream(request):
            sent.append(json.loads(request.content)['text'])
            return httpx.Response(200, content=self.wav(), headers={'Content-Type': 'audio/wav'})
        with patch.object(ui, 'OUTPUT_AUDIO_ROOT', self.home / 'audio'), \
                patch.object(ui, 'lipsync_enabled', return_value=avatar), \
                patch.object(ui, 'render_selected_lipsync', side_effect=renderer) as render, \
                patch.object(ui.httpx, 'AsyncClient', side_effect=lambda **kw: ASYNC_CLIENT(
                    transport=httpx.MockTransport(upstream), **kw)):
            result = asyncio.run(ui.prepare_reply_media('我帮你转发啦，回复是：测试成功。'))
            self.assertEqual(render.call_count, 1 if avatar else 0)
        self.assertTrue((self.home / 'audio' / result['audioUrl'].split('/')[-1]).is_file())
        return result, sent

    def test_shared_audio_and_avatar_media_and_voice_only_mode(self):
        for avatar in (False, True):
            media, sent = self.media(avatar)
            self.assertEqual(media['avatarStatus'], 'ready' if avatar else 'off')
            self.assertEqual(media['videoUrl'], '/media/result/fake' if avatar else None)
            self.assertIn('回复是', sent[0])

    def test_avatar_failure_retains_audio(self):
        with patch.object(ui, 'OUTPUT_AUDIO_ROOT', self.home / 'audio'), \
                patch.object(ui, 'lipsync_enabled', return_value=True), \
                patch.object(ui, 'render_selected_lipsync', side_effect=RuntimeError('not installed')), \
                patch.object(ui.httpx, 'AsyncClient', side_effect=lambda **kw: ASYNC_CLIENT(
                    transport=httpx.MockTransport(lambda _: httpx.Response(200, content=self.wav())), **kw)):
            media = asyncio.run(ui.prepare_reply_media('test'))
            self.assertEqual(media['avatarStatus'], 'unavailable'); self.assertIsNone(media['videoUrl'])
            self.assertTrue(media['audioUrl'].startswith('/media/audio/'))

    def test_presentation_is_not_truncated_and_media_uses_stored_segment(self):
        dot = '甲' * 1200 + '最后一句必须保留'
        body = {'id': 'a' * 32, 'taskId': '1-aaaaaaaa', 'dotText': dot, 'text': '我帮你转发啦，回复是：\n' + dot}
        with patch.object(ui, 'dot_event_request', new=AsyncMock(return_value=httpx.Response(200, json=body))), \
                patch.object(ui, 'prepare_reply_media', new=AsyncMock(return_value={'audioUrl': '/media/audio/test.wav'})) as media:
            presentation = asyncio.run(ui.dot_event_presentation('a' * 32))
            self.assertEqual(presentation['dotText'], dot)
            self.assertTrue(presentation['segments'][-1].endswith('最后一句必须保留'))
            self.assertTrue(all(len(s) <= 96 for s in presentation['segments']))
            asyncio.run(ui.dot_event_media('a' * 32, {'segment': 0, 'text': 'untrusted override'}))
            self.assertEqual(media.call_args.args[0], presentation['segments'][0])
            with self.assertRaises(HTTPException): asyncio.run(ui.dot_event_media('a' * 32, {'segment': True}))

    def test_media_audio_path_rejects_traversal(self):
        with self.assertRaises(HTTPException): asyncio.run(ui.reply_audio_media('../secret.wav'))

    def test_ui_startup_health_does_not_depend_on_later_speech_services(self):
        with patch.object(ui, 'service_status', side_effect=AssertionError('Must not probe services')):
            client = TestClient(ui.app)
            self.assertEqual(client.get('/health').json(), {'ok': True})
            client.close()
