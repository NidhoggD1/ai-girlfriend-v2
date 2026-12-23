import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock,patch,AsyncMock

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from avatar_runtime import AvatarRuntime,BACKENDS
from fastapi.testclient import TestClient
from ui import server as ui


class AvatarRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory();self.root=Path(self.folder.name)
        self.runtime=AvatarRuntime(self.root)
        self.options=[dict(x,available=x['id'] in ('none','official-wsl-rtx50')) for x in BACKENDS]
    def tearDown(self):self.folder.cleanup()

    def test_experimental_rejected_before_stopping_current_owner(self):
        owner=Mock();self.runtime.owner=owner
        with self.assertRaises(ValueError):self.runtime.select('livetalking-musetalk15')
        owner.stop.assert_not_called()
        self.assertFalse((self.root/'app/config/avatar.local.json').exists())

    def test_disable_uses_retained_owner_only_and_ack_failure_is_not_success(self):
        owner=Mock();self.runtime.owner=owner;self.runtime.selected='official-wsl-rtx50';self.runtime.state='ready'
        owner.stop.side_effect=RuntimeError('no ack')
        with self.assertRaises(RuntimeError):self.runtime.select('none')
        self.assertIs(self.runtime.owner,owner);self.assertEqual(self.runtime.state,'error')
        owner.stop.side_effect=None
        self.runtime.select('none')
        self.assertIsNone(self.runtime.owner)
        self.assertFalse(json.loads((self.root/'app/config/avatar.local.json').read_text())['enabled'])

    def test_shutdown_preserves_configured_backend(self):
        self.runtime._save('official-wsl-rtx50');before=(self.root/'app/config/avatar.local.json').read_bytes()
        self.runtime.close()
        self.assertEqual((self.root/'app/config/avatar.local.json').read_bytes(),before)
        with self.assertRaises(RuntimeError):self.runtime.select('none')

    def test_failed_start_retained_owner_can_still_be_disabled(self):
        self.runtime.owner=Mock();self.runtime.state='error';self.runtime.selected='none'
        owner=self.runtime.owner
        self.runtime.select('none')
        owner.stop.assert_called_once();self.assertIsNone(self.runtime.owner)

    def test_demo_selection_is_an_explicit_separate_action(self):
        source=self.root/'input/technical-fixture/portrait.mp4';source.parent.mkdir(parents=True);source.write_bytes(b'fixture')
        state=self.root/'state.json';state.write_text('{"avatar":"original.mp4"}')
        with patch.object(ui,'INPUT_ROOT',self.root/'input'),patch.object(ui,'STATE_FILE',state), \
             patch.object(ui,'avatar_payload',return_value={'url':'/media/avatar/video'}):
            client=TestClient(ui.app)
            self.assertEqual(client.post('/api/avatar-demo',headers={'origin':'https://evil.invalid'}).status_code,403)
            self.assertEqual(json.loads(state.read_text())['avatar'],'original.mp4')
            r=client.post('/api/avatar-demo');self.assertEqual(r.status_code,200)
            self.assertTrue(r.json()['selectionChanged'])
            self.assertEqual(json.loads(state.read_text(encoding='utf-8'))['avatar'],'avatar-project-demo.mp4')

    def test_enable_only_commits_after_task_api_ready(self):
        owner=Mock();owner.process.poll.return_value=None
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock()
        response.read.return_value=b'{"code":10004}'
        with patch.object(self.runtime,'options',return_value=self.options), \
             patch('avatar_runtime.start_owned_duix',return_value=owner), \
             patch('avatar_runtime.urllib.request.build_opener') as opener:
            opener.return_value.open.return_value=response
            self.runtime.select('official-wsl-rtx50')
        self.assertTrue(self.runtime.is_ready())
        self.assertTrue(json.loads((self.root/'app/config/avatar.local.json').read_text())['enabled'])
        self.runtime.close()

    def test_ui_selection_and_activation_validation(self):
        client=TestClient(ui.app)
        runtime=Mock();runtime.select.return_value={'selected':'none','state':'off'}
        with patch.object(ui,'avatar_runtime',runtime),patch.object(ui,'AVATAR_MANAGED',True), \
             patch.object(ui,'STATE_FILE',self.root/'state.json'):
            self.assertEqual(client.put('/api/avatar-backend',json={'backend':'none'},headers={'origin':'http://evil.invalid'}).status_code,403)
            self.assertEqual(client.put('/api/avatar-backend',json={'backend':123}).status_code,422)
            self.assertEqual(client.put('/api/avatar-backend',json={'backend':'none'}).status_code,200)
            runtime.is_ready.return_value=False
            self.assertEqual(client.put('/api/lipsync-enabled',json={'enabled':True}).status_code,409)
            runtime.is_ready.return_value=True
            with patch.object(ui,'current_avatar',return_value=None):
                self.assertEqual(client.put('/api/lipsync-enabled',json={'enabled':True}).status_code,409)
            with patch.object(ui,'current_avatar',return_value=self.root/'fixture.mp4'):
                self.assertEqual(client.put('/api/lipsync-enabled',json={'enabled':True}).status_code,200)

    def test_render_failure_returns_same_turn_audio_and_cancellation_does_not(self):
        async def check():
            events=[]
            async def notify(e):events.append(e)
            async def fail(path,text,notify,**kwargs):await notify({'type':'lipsync.error','message':'fixture'})
            path=self.root/('reply-'+'a'*32+'.wav')
            with patch.object(ui,'render_selected_lipsync',side_effect=fail):
                await ui.render_reply_segment(path,'fixture',notify,response_id='response-fixture')
            self.assertEqual(events[0]['response_id'],'response-fixture')
            self.assertEqual(events[0]['audioFallbackUrl'],'/media/audio/'+path.name)
            events.clear()
            with patch.object(ui,'render_selected_lipsync',side_effect=asyncio.CancelledError):
                with self.assertRaises(asyncio.CancelledError):await ui.render_reply_segment(path,'fixture',notify)
            self.assertEqual(events,[])
        asyncio.run(check())


if __name__=='__main__':unittest.main()
