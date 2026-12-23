import importlib.util
from pathlib import Path
import unittest
import tempfile
import json

ROOT=Path(__file__).resolve().parents[3]
spec=importlib.util.spec_from_file_location('avatar_preflight_probe',ROOT/'tools/avatar-preflight.py')
probe=importlib.util.module_from_spec(spec);spec.loader.exec_module(probe)


class AvatarPreflightTests(unittest.TestCase):
    def test_official_image_source_is_not_a_render_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory);archive=path/'rootfs.tar';archive.write_bytes(b'fixture')
            record={'image':'guiji2025/duix.avatar-5090@sha256:'+'a'*64,
                    'rootfs_sha256':'b'*64,'bytes':archive.stat().st_size,'rootfs_mtime_ns':archive.stat().st_mtime_ns}
            (path/'provenance.json').write_text(json.dumps(record),encoding='utf-8')
            result=probe.official_source_status(path)
            self.assertEqual(result['state'],'acquired_adapter_unverified')
            self.assertFalse(result['actual_render_verified'])
            archive.write_bytes(b'changed fixture')
            self.assertEqual(probe.official_source_status(path)['state'],'integrity_recheck_needed')

    def test_untracked_or_wrong_vendor_archive_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            self.assertEqual(probe.official_source_status(path)['state'],'not_acquired')
            (path/'rootfs.tar').write_bytes(b'fixture')
            (path/'provenance.json').write_text('{"image":"unknown"}',encoding='utf-8')
            self.assertEqual(probe.official_source_status(path)['state'],'invalid_provenance')
    def test_old_restart_marker_is_not_a_new_reboot_request(self):
        self.assertFalse(probe.restart_pending({'restartRequired':True},100,200))
        self.assertTrue(probe.restart_pending({'restartRequired':True},200,100))
        self.assertFalse(probe.restart_pending({'restartRequired':False},200,100))
        self.assertTrue(probe.restart_pending({'restartRequired':True},200,None))
    def test_windows_utf16_and_utf8_output(self):
        text='尚未安装 WSL。'
        self.assertEqual(probe.decode_console(text.encode('utf-16-le')),text)
        self.assertEqual(probe.decode_console(text.encode('utf-8')),text)
        self.assertEqual(probe.decode_console(b''),'')

    def test_pending_restart_and_missing_image_are_separate(self):
        blockers=probe.classify(wsl_ready=False,archive_present=False,distro_present=False,
            ffmpeg_present=True,avatar_present=False,restart_pending=True)
        self.assertIn('restart_then_verify_wsl',blockers)
        self.assertIn('matching_engine_image_missing',blockers)
        self.assertNotIn('ffmpeg_missing',blockers)

    def test_installed_distro_does_not_need_reimport_but_still_requires_material(self):
        self.assertEqual(probe.classify(wsl_ready=True,archive_present=False,distro_present=True,
            ffmpeg_present=True,avatar_present=False,restart_pending=False),['avatar_source_video_missing'])


if __name__=='__main__':unittest.main()
