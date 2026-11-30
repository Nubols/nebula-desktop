"""Qualified Agent license text must survive every Desktop distribution."""
import hashlib
import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('runtime_notices', Path(__file__).parent / 'compatibility/runtime_notices.py')
notices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notices)


class AgentNoticesTest(unittest.TestCase):
    def archive(self, root, extra=(), omit=None):
        archive = root / 'agent.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for name in ['nebula', 'LICENSE', 'THIRD_PARTY_NOTICES.md', 'licenses/vendor.txt']:
                if name == omit:
                    continue
                data = ('original ' + name).encode()
                member = tarfile.TarInfo(name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
            for member in extra:
                tar.addfile(member, io.BytesIO(b'x' * member.size))
        return archive, hashlib.sha256(archive.read_bytes()).hexdigest()

    def test_preserves_exact_notice_bytes_and_detects_package_omissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, digest = self.archive(root)
            target = root / 'notices'
            inventory = notices.extract_notices(archive, digest, target)
            self.assertEqual(set(inventory), {'LICENSE', 'THIRD_PARTY_NOTICES.md', 'licenses/vendor.txt'})
            self.assertFalse((target / 'nebula').exists())
            notices.verify_notices(target, inventory)
            (target / 'licenses/vendor.txt').unlink()
            with self.assertRaises(ValueError):
                notices.verify_notices(target, inventory)

    def test_rejects_wrong_archive_and_missing_required_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            archive, digest = self.archive(root)
            with self.assertRaises(ValueError):
                notices.extract_notices(archive, '0' * 64, root / 'wrong')
            archive, digest = self.archive(root, omit='LICENSE')
            with self.assertRaises(ValueError):
                notices.extract_notices(archive, digest, root / 'missing')

    def test_rejects_traversal_symlinks_and_duplicates(self):
        for name, kind in [('../LICENSE', tarfile.REGTYPE), ('licenses/link', tarfile.SYMTYPE), ('LICENSE', tarfile.REGTYPE)]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                member = tarfile.TarInfo(name)
                member.type = kind
                member.size = 1 if kind == tarfile.REGTYPE else 0
                member.linkname = '/etc/passwd' if kind == tarfile.SYMTYPE else ''
                archive, digest = self.archive(root, [member])
                with self.assertRaises(ValueError):
                    notices.extract_notices(archive, digest, root / 'unsafe')
