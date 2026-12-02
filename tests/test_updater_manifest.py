import importlib.util
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('updater_manifest', Path(__file__).resolve().parents[1] / 'scripts/updater_manifest.py')
updater_manifest = importlib.util.module_from_spec(spec)
spec.loader.exec_module(updater_manifest)


class UpdaterManifestTest(unittest.TestCase):
    def test_lists_signed_bundles_with_stable_urls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'Nubols_0.2.0_x64-setup.exe').write_bytes(b'exe')
            (root / 'Nubols_0.2.0_x64-setup.exe.sig').write_text('c2lnbmF0dXJl\n')
            (root / 'Nubols_0.2.0_amd64.AppImage').write_bytes(b'appimage')
            (root / 'Nubols_0.2.0_amd64.AppImage.sig').write_text('YXBwaW1hZ2U=')
            data = updater_manifest.manifest(root, '0.2.0', 'https://nubols.com/releases/desktop/', 'Notes',
                                             datetime(2026, 11, 27, 12, 0, 0, 5, tzinfo=timezone.utc))
        self.assertEqual(data['version'], '0.2.0')
        self.assertEqual(data['pub_date'], '2026-11-27T12:00:00Z')
        self.assertEqual(sorted(data['platforms']), ['linux-x86_64', 'windows-x86_64'])
        self.assertEqual(data['platforms']['windows-x86_64'], {
            'signature': 'c2lnbmF0dXJl',
            'url': 'https://nubols.com/releases/desktop/v0.2.0/Nubols_0.2.0_x64-setup.exe'})

    def test_refuses_an_unsigned_bundle(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'Nubols_0.2.0_amd64.AppImage').write_bytes(b'appimage')
            with self.assertRaises(SystemExit):
                updater_manifest.manifest(root, '0.2.0', 'https://nubols.com/releases/desktop')
            (root / 'Nubols_0.2.0_amd64.AppImage').unlink()
            with self.assertRaises(SystemExit):
                updater_manifest.manifest(root, '0.2.0', 'https://nubols.com/releases/desktop')

    def test_build_config_carries_the_key(self):
        config = updater_manifest.build_config(' dW50cnVzdGVk \n')
        self.assertEqual(config, {'bundle': {'createUpdaterArtifacts': True}, 'plugins': {'updater': {'pubkey': 'dW50cnVzdGVk'}}})
        self.assertTrue(updater_manifest.build_config('a', insecure=True)['plugins']['updater']['dangerousInsecureTransportProtocol'])
        with self.assertRaises(SystemExit):
            updater_manifest.build_config('')


if __name__ == '__main__':
    unittest.main()
