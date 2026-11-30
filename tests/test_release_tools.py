import hashlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from release_tools import scanners


class ScannerTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='nebula-scanner-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode='w:gz') as archive:
            member = tarfile.TarInfo('tool')
            member.size = len(b'fixture executable')
            archive.addfile(member, io.BytesIO(b'fixture executable'))
            outside = tarfile.TarInfo('../../escaped')
            outside.size = 7
            archive.addfile(outside, io.BytesIO(b'ignored'))
        self.archive = buffer.getvalue()
        self.sha = hashlib.sha256(self.archive).hexdigest()
        self.manifest = self.root / 'tools.json'
        self.manifest.write_text(json.dumps({'schema': 1, 'platform': 'linux-x86_64', 'tools': {
            'fixture': {'version': '1', 'archive_sha256': self.sha, 'member': 'tool',
                        'url': 'https://example.invalid/fixture.tar.gz'}}}))
        self.cache = self.root / 'cache'
        self.cache.mkdir()
        (self.cache / (self.sha + '.tar.gz')).write_bytes(self.archive)

    def test_only_requested_member_is_written_and_is_executable(self):
        result = scanners(self.manifest, self.cache)
        self.assertEqual(result['fixture'].read_bytes(), b'fixture executable')
        self.assertEqual(result['fixture'].stat().st_mode & 0o777, 0o755)
        self.assertFalse((self.root / 'escaped').exists())

    def test_corrupt_cached_archive_is_not_executed_or_silently_replaced(self):
        (self.cache / (self.sha + '.tar.gz')).write_bytes(b'corrupt')
        with patch('release_tools.urllib.request.urlopen') as network:
            with self.assertRaisesRegex(ValueError, 'Corrupt scanner cache'):
                scanners(self.manifest, self.cache)
            network.assert_not_called()
        self.assertFalse((self.cache / 'fixture-1').exists())

    def test_modified_executable_is_rejected(self):
        scanners(self.manifest, self.cache)
        (self.cache / 'fixture-1').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'binary changed'):
            scanners(self.manifest, self.cache)

    def test_download_must_match_pin_before_it_is_cached(self):
        (self.cache / (self.sha + '.tar.gz')).unlink()
        with patch('release_tools.urllib.request.urlopen', return_value=io.BytesIO(b'wrong download')):
            with self.assertRaisesRegex(ValueError, 'archive checksum mismatch'):
                scanners(self.manifest, self.cache)
        self.assertFalse((self.cache / (self.sha + '.tar.gz')).exists())


if __name__ == '__main__':
    unittest.main()
