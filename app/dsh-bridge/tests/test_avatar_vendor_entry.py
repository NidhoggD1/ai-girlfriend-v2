from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
import avatar_vendor_entry


class VendorEntryTests(unittest.TestCase):
    def run_fixture(self,bad_path=False):
        service=ModuleType('service');config=ModuleType('service.config');flask=ModuleType('flask')
        for name in ('temp_dir','result_dir','json_dir','log_path'):
            setattr(config,name,'/code/data/'+name)
        if bad_path:config.temp_dir='/elsewhere'
        service.config=config
        class Flask:
            def run(self,host=None,port=None,*args,**kwargs):return host,port
        flask.Flask=Flask
        def vendor_main(path,run_name):
            self.assertEqual((path,run_name),('/code/app_local.py','__main__'))
            self.assertEqual(config.server_ip,'127.0.0.1')
            self.assertEqual(config.batch_size,1);self.assertEqual(config.register_enable,0)
            self.assertEqual(Flask().run(host=config.server_ip,port=config.server_port),('127.0.0.1',8383))
            with self.assertRaises(RuntimeError):Flask().run(host='0.0.0.0',port=8383)
        with patch.dict(sys.modules,{'service':service,'service.config':config,'flask':flask}), \
             patch.object(avatar_vendor_entry.os,'chdir'),patch.object(sys,'path',list(sys.path)), \
             patch.object(avatar_vendor_entry.runpy,'run_path',side_effect=vendor_main):
            avatar_vendor_entry.main()

    def test_config_precedes_vendor_import_and_loopback_is_enforced(self):self.run_fixture()
    def test_unknown_vendor_data_paths_fail_closed(self):
        with self.assertRaises(RuntimeError):self.run_fixture(bad_path=True)


if __name__=='__main__':unittest.main()
