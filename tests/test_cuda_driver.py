"""Parse NVIDIA's driver capability banners without probing a real GPU."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'skills' / 'personal-handwriting' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import bootstrap


class DriverBannerTests(unittest.TestCase):
    def detect(self, raw):
        executable = str(SCRIPTS / 'bin' / 'nvidia-smi')
        with patch.object(bootstrap.shutil, 'which', return_value=executable), \
                patch.object(bootstrap.subprocess, 'check_output', return_value=raw):
            return bootstrap.driver()

    def test_umd_version_reported_by_recent_windows_drivers(self):
        banner = b'| NVIDIA-SMI 610.47   Driver Version: 610.47  CUDA UMD Version: 13.3  |'
        self.assertEqual(self.detect(banner), (13, 3))

    def test_legacy_version_and_invalid_banners(self):
        self.assertEqual(self.detect(b'| CUDA Version:  12.8 |'), (12, 8))
        for raw in (b'CUDA UMD Version: N/A', b'Driver Version: 610.47', b'CUDA Version: unknown'):
            with self.subTest(raw=raw):
                self.assertIsNone(self.detect(raw))

    def test_auto_and_explicit_cuda_select_the_supported_wheels(self):
        with patch.object(sys, 'platform', 'win32'):
            capability = self.detect(b'CUDA UMD Version: 13.3')
            self.assertEqual(bootstrap.backend('auto', capability), 'cu130')
            self.assertEqual(bootstrap.backend('cuda', capability), 'cu130')
            self.assertEqual(bootstrap.backend('cpu', capability), 'cpu')

    def test_cuda_environment_preflight_uses_gpu_not_cpu(self):
        with patch.object(sys, 'platform', 'win32'), \
                patch.object(bootstrap.shutil, 'which', return_value=str(SCRIPTS / 'nvidia-smi')), \
                patch.object(bootstrap.subprocess, 'check_output', return_value=b'CUDA UMD Version: 13.3'), \
                patch.object(bootstrap, 'ready', side_effect=[False, True]) as probe, \
                patch.object(bootstrap.venv, 'EnvBuilder') as builder, \
                patch.object(bootstrap, 'install') as install, \
                patch.object(Path, 'home', return_value=SCRIPTS), \
                patch.object(Path, 'mkdir'), patch.object(Path, 'exists', return_value=True):
            target = bootstrap.environment(True, 'auto')
            self.assertIn('cu130', str(target))
            self.assertTrue(probe.call_args.args[-1])
            builder.assert_not_called()
            install.assert_not_called()


if __name__ == '__main__':
    unittest.main()
