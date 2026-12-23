import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import sys
import json
import threading
from unittest.mock import Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import wsl_process

APP=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('wsl_supervisor',APP/'wsl_supervisor.py')
supervisor=importlib.util.module_from_spec(spec);spec.loader.exec_module(supervisor)


class LeaseTests(unittest.TestCase):
    def test_atomic_writer_retries_sharing_denial_without_truncating_lease(self):
        for writer,module in [(wsl_process.write_json,wsl_process),(supervisor.atomic_json,supervisor)]:
            with self.subTest(writer=writer.__name__),tempfile.TemporaryDirectory() as folder:
                path=Path(folder)/'lease.json';path.write_text('{"old":true}')
                original=Path.replace;calls=[]
                def sharing_denial(source,target):
                    calls.append(1)
                    self.assertEqual(path.read_text(),'{"old":true}')
                    if len(calls)<3:raise PermissionError('transient sharing denial')
                    return original(source,target)
                with patch.object(Path,'replace',autospec=True,side_effect=sharing_denial),patch.object(module.time,'sleep'):
                    writer(path,{'new':True})
                self.assertEqual(json.loads(path.read_text()),{'new':True})
                self.assertEqual(len(calls),3)

    def test_heartbeat_survives_transient_io_failure(self):
        process=wsl_process.OwnedWslProcess.__new__(wsl_process.OwnedWslProcess)
        process._lock=threading.Lock();process._active=True;process._end=Mock()
        process._end.wait.side_effect=[False,False,True]
        process.process=Mock();process.process.poll.return_value=None
        process._write_lease=Mock(side_effect=[PermissionError('sharing'),None])
        process._keepalive()
        self.assertEqual(process._write_lease.call_count,2)
        self.assertIsNone(process.lease_error)

    def test_exit_probe_checks_starttime_not_just_pid(self):
        identity={'boot_id':'boot','pid':42,'starttime':'123'}
        state={'namespace_identity':identity}
        with patch.object(supervisor,'process_identity',return_value=identity):
            self.assertFalse(supervisor.namespace_gone(state))
        with patch.object(supervisor,'process_identity',return_value=dict(identity,starttime='456')):
            self.assertTrue(supervisor.namespace_gone(state))
        with patch.object(supervisor,'process_identity',side_effect=FileNotFoundError):
            self.assertTrue(supervisor.namespace_gone(state))
        self.assertFalse(supervisor.namespace_gone({}))

    def test_windows_project_path_mapping_and_distro_ownership(self):
        self.assertEqual(wsl_process.linux_mount_path(r'D:\Code\AI Assistant\app'),'/mnt/d/Code/AI Assistant/app')
        for path in ['relative/path',r'\\server\share\dir',r'D:relative']:
            with self.assertRaises(ValueError):wsl_process.linux_mount_path(path)
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);target=root/'engine/owned'
            path=root/'runtime/avatar-config/distro.json';path.parent.mkdir(parents=True)
            record={'project_root':str(root),'install_root':str(target),'owned_import':True,'distro':'fixture'}
            path.write_text(json.dumps(record))
            with patch.object(wsl_process,'registered_distro_path',return_value=target.resolve()):
                self.assertEqual(wsl_process.verified_distro(root),'fixture')
            with patch.object(wsl_process,'registered_distro_path',return_value=root.parent):
                with self.assertRaises(ValueError):wsl_process.verified_distro(root)

    def test_valid_and_expired(self):
        value={'active':True,'token':'fixture','expires':110}
        self.assertTrue(supervisor.lease_valid(value,'fixture',100))
        for now in (110,111,0):self.assertFalse(supervisor.lease_valid(value,'fixture',now))
        self.assertFalse(supervisor.lease_valid(value,'wrong',100))
        self.assertFalse(supervisor.lease_valid(dict(value,active=False),'fixture',100))
        for value in (None,[],{}, {'active':True,'token':'fixture','expires':'bad'}):
            self.assertFalse(supervisor.lease_valid(value,'fixture',100))

    def test_mount_contract(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);source=root/'data';source.mkdir()
            plan={'project_mount_root':folder,'mounts':[{'source':str(source),'target':'/code/data'}]}
            supervisor.validate_mounts(plan)
            plan['mounts'][0]['target']='/root'
            with self.assertRaises(ValueError):supervisor.validate_mounts(plan)
            plan['mounts'][0]={'source':str(root.parent),'target':'/code/data'}
            with self.assertRaises(ValueError):supervisor.validate_mounts(plan)


if __name__=='__main__':unittest.main()
