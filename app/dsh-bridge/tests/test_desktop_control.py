import importlib.util
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT)); sys.path.insert(0,str(ROOT/'app'))
import desktop


class DesktopResourceStatusTests(unittest.TestCase):
    def test_tts_allocator_is_separate_from_model_or_whole_card_usage(self):
        def health(port,path):
            if port==8791:return {'ok':True,'gpu_allocator':{'allocated_mib':123,'reserved_mib':456},
                                  'voice_prompt_cache_entries':1,'idle_cache_trim_seconds':60,'idle_cache_trim_count':2}
            return {'ok':True}
        manager=desktop.Manager()
        manager.children=[object()]  # status-only fixture; no process operations
        with patch.object(desktop,'request',side_effect=health): result=manager.status()
        self.assertEqual(result['ttsResources']['gpuAllocator']['allocated_mib'],123)
        self.assertEqual(result['ttsResources']['idleTrimCount'],2)
        self.assertEqual(result['models'],[])
        self.assertTrue(result['owned'])

    def test_external_tts_metrics_are_not_claimed_as_project_owned(self):
        manager=desktop.Manager()
        with patch.object(desktop,'request',return_value={'gpu_allocator':{'allocated_mib':999}}):
            result=manager.status()
        self.assertFalse(result['owned'])
        self.assertIsNone(result['ttsResources']['gpuAllocator'])

    def test_missing_tts_metrics_are_not_reported_as_zero_usage(self):
        manager=desktop.Manager()
        with patch.object(desktop,'request',return_value=None): result=manager.status()
        self.assertIsNone(result['ttsResources']['gpuAllocator'])
from owned_process import OwnedProcess


class DesktopTests(unittest.TestCase):
    def test_conflicting_avatar_is_never_adopted(self):
        m=desktop.Manager()
        with patch.object(desktop,'occupied',return_value=True):
            with self.assertRaises(ValueError):m.spawn_avatar()
        self.assertIsNone(m.avatar);self.assertEqual(m.children,[])

    def test_missing_linux_stop_ack_keeps_owner_for_retry(self):
        m=desktop.Manager();avatar=Mock();avatar.process.poll.return_value=0
        avatar.state.return_value={'state':'running'}
        avatar.stop.side_effect=RuntimeError('missing stop ack')
        m.avatar=avatar;m.children=[avatar]
        m.stop()
        self.assertEqual(m.state,'error');self.assertEqual(m.children,[avatar])
        self.assertIs(m.avatar,avatar)
        avatar.stop.side_effect=None;avatar.state.return_value={'state':'stopped'}
        m.stop();self.assertEqual(m.state,'stopped');self.assertIsNone(m.avatar)

    def test_conflicting_service_never_adopted_or_stopped(self):
        m=desktop.Manager()
        with patch.object(desktop,'occupied',return_value=True), patch.object(m,'spawn') as spawn:
            with self.assertRaises(ValueError): m.start()
            m.stop(); spawn.assert_not_called()
        self.assertEqual(m.children,[])

    def test_repeated_start_is_noop(self):
        m=desktop.Manager(); m.state='running'
        with patch.object(desktop.threading,'Thread') as thread:
            m.start(); thread.assert_not_called()

    def test_stale_worker_cannot_start_after_stop(self):
        m=desktop.Manager(); m.state='starting'; m.generation=2
        with patch.object(m,'spawn') as spawn:
            m.worker(1); spawn.assert_not_called()

    def test_external_model_is_never_spawned_or_unloaded(self):
        m=desktop.Manager(); m.state='starting'
        with patch.object(desktop,'occupied',return_value=True), patch.object(m,'spawn') as spawn, \
                patch.object(desktop,'request',return_value={}), patch.object(desktop.time,'sleep',side_effect=RuntimeError('test exit')):
            m.worker(0)
        self.assertEqual(spawn.call_count,1)
        self.assertIn('run.py',spawn.call_args.args[1])
        self.assertFalse(m.own_model)

    def test_stop_only_uses_owned_live_objects(self):
        m=desktop.Manager(); a=Mock();a.process.poll.return_value=0;m.children=[a]
        with patch.object(desktop,'request') as network, patch.object(desktop.os,'kill') as kill:
            m.stop(); a.stop.assert_called_once(); network.assert_not_called();kill.assert_not_called()
        self.assertEqual(m.state,'stopped')

    def test_status_never_queries_external_models(self):
        m=desktop.Manager()
        with patch.object(desktop,'request',return_value=None) as req:
            state=m.status()
        self.assertFalse(any(c.args[1]=='/api/ps' for c in req.call_args_list))
        self.assertEqual(state['models'],[])

    def test_real_owned_tree_stop_preserves_unrelated_listener(self):
        def port():
            with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]
        a,b=port(),port()
        server="import socket,time;s=socket.socket();s.bind(('127.0.0.1',%d));s.listen();time.sleep(60)"
        unrelated=subprocess.Popen([sys.executable,'-c',server%b])
        child_code=server%a
        parent_code='import subprocess,sys,time;subprocess.Popen([sys.executable,"-c",'+repr(child_code)+']);time.sleep(60)'
        owned=OwnedProcess([sys.executable,'-c',parent_code])
        try:
            for _ in range(100):
                if desktop.occupied(a) and desktop.occupied(b):break
                time.sleep(.05)
            self.assertTrue(desktop.occupied(a));self.assertTrue(desktop.occupied(b))
            owned.stop()
            for _ in range(50):
                if not desktop.occupied(a):break
                time.sleep(.05)
            self.assertFalse(desktop.occupied(a));self.assertTrue(desktop.occupied(b));self.assertIsNone(unrelated.poll())
        finally:
            owned.stop();unrelated.terminate();unrelated.wait(timeout=10)
