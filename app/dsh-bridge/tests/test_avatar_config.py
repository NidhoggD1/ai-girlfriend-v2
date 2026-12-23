import configparser
from pathlib import Path
import sys
import tempfile
import json
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from avatar_config import loopback_overlay, deployment_settings

SOURCE='''[http_server]
server_ip=0.0.0.0
server_port=1234
[temp]
temp_dir=/code/data/temp
[result]
result_dir=/code/data/result
[log]
log_dir=/code/data/log
[digital]
batch_size=2
chaofen=1
[register]
enable=0
'''


class AvatarOverlayTests(unittest.TestCase):
    def test_avatar_deployment_is_opt_in_and_strict(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            self.assertFalse(deployment_settings(root)['enabled'])
            path=root/'app/config/avatar.local.json';path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'enabled':True,'engine':'official-wsl-rtx50'}))
            self.assertTrue(deployment_settings(root)['enabled'])
            for value in [{'enabled':'false','engine':'official-wsl-rtx50'},
                          {'enabled':True,'engine':'unknown'},
                          {'enabled':True,'engine':'official-wsl-rtx50','port':1234},[]]:
                path.write_text(json.dumps(value))
                with self.assertRaises(ValueError):deployment_settings(root)

    def test_loopback_small_batch_and_only_project_data_paths(self):
        original=SOURCE
        text=loopback_overlay(original);cfg=configparser.ConfigParser();cfg.read_string(text)
        self.assertEqual(cfg['http_server']['server_ip'],'127.0.0.1')
        self.assertEqual(cfg['http_server']['server_port'],'8383')
        self.assertEqual(cfg['digital']['batch_size'],'1')
        self.assertEqual(cfg['digital']['chaofen'],'1')
        self.assertEqual(cfg['register']['enable'],'0')
        self.assertEqual(original,SOURCE)

    def test_unexpected_paths_are_not_silently_mounted(self):
        for value in ['/etc','/code/data/../../other','/code/data2/temp']:
            with self.assertRaises(ValueError):loopback_overlay(SOURCE.replace('/code/data/temp',value))

    def test_unknown_vendor_layout_is_not_treated_as_compatible(self):
        with self.assertRaises(ValueError):loopback_overlay('[server]\nip=0.0.0.0')


if __name__=='__main__':unittest.main()
