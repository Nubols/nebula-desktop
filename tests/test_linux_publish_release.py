"""Publishing must preserve qualified bytes and leave live downloads intact on failure."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('linux_publish', SCRIPTS / 'linux_publish.py')
publish = importlib.util.module_from_spec(spec)
spec.loader.exec_module(publish)


class PublicationTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='nubols-publication-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.candidate = self.root / 'candidate'
        self.candidate.mkdir()
        self.artifact = self.candidate / 'qualified.tar.gz'
        self.artifact.write_bytes(b'exact qualified package')
        self.destination = self.root / 'downloads'
        self.plan = {'schema': 1, 'publisher_sha256': publish.release.digest(SCRIPTS / 'linux_publish.py'),
                     'candidate_manifest_sha256': 'a' * 64,
                     'files': {'releases/agent/v1.0.0/nubols.tar.gz': {
                         'source': self.artifact.name, 'sha256': publish.release.digest(self.artifact)}},
                     'generated': {'releases/agent/latest.txt': '1.0.0\n'}}

    def promote(self, plan=None, approval=None):
        plan = plan or self.plan
        with patch.object(publish, 'describe', return_value=plan):
            return publish.promote(self.candidate, approval or publish.plan_digest(plan), self.destination)

    def test_unqualified_candidate_is_rejected_before_copy(self):
        publish.release.save(self.candidate / 'state.json', {'stages': {}})
        with patch.object(publish.release, 'check_inputs', return_value={}), \
             patch.object(publish.release, 'candidate_report', return_value={'status': 'incomplete'}):
            with self.assertRaisesRegex(ValueError, 'fully qualified'):
                publish.describe(self.candidate)
        self.assertFalse(self.destination.exists())

    def test_wrong_approval_never_changes_downloads(self):
        with self.assertRaisesRegex(ValueError, 'Approval'):
            self.promote(approval='b' * 64)
        self.assertFalse(self.destination.exists())

    def test_artifacts_and_metadata_activate_together_without_rebuilding(self):
        result = self.promote()
        live = self.destination / 'current'
        self.assertTrue(live.is_symlink())
        self.assertEqual((live / 'releases/agent/v1.0.0/nubols.tar.gz').read_bytes(), self.artifact.read_bytes())
        self.assertEqual((live / 'releases/agent/latest.txt').read_text(), '1.0.0\n')
        self.assertEqual(result['status'], 'published')
        self.assertEqual(self.promote()['plan_sha256'], result['plan_sha256'])

    def test_corruption_after_approval_leaves_live_snapshot_unchanged(self):
        first = self.promote()
        before = (self.destination / 'current').readlink()
        self.artifact.write_bytes(b'changed bytes')
        with self.assertRaisesRegex(ValueError, 'changed before publication'):
            self.promote()
        self.assertEqual((self.destination / 'current').readlink(), before)
        self.assertEqual((self.destination / 'current/releases/agent/v1.0.0/nubols.tar.gz').read_bytes(), b'exact qualified package')
        self.assertTrue((self.destination / first['snapshot']).is_dir())

    def test_published_version_cannot_be_overwritten(self):
        self.promote()
        before = (self.destination / 'current').readlink()
        self.artifact.write_bytes(b'a different build with the same version')
        self.plan['files']['releases/agent/v1.0.0/nubols.tar.gz']['sha256'] = publish.release.digest(self.artifact)
        with self.assertRaisesRegex(ValueError, 'already exists with different bytes'):
            self.promote()
        self.assertEqual((self.destination / 'current').readlink(), before)

    def test_tampered_old_download_cannot_enter_a_new_snapshot(self):
        self.promote()
        live = self.destination / 'current'
        (live / 'releases/agent/v1.0.0/nubols.tar.gz').write_bytes(b'tampered published file')
        with self.assertRaisesRegex(ValueError, 'snapshot does not match'):
            self.promote()

    def test_failed_copy_does_not_activate_partial_downloads(self):
        self.promote()
        before = (self.destination / 'current').readlink()
        with patch.object(publish, 'materialize', side_effect=OSError('fixture interrupted copy')):
            with self.assertRaisesRegex(OSError, 'interrupted copy'):
                self.promote()
        self.assertEqual((self.destination / 'current').readlink(), before)

    def test_new_release_retains_old_downloads(self):
        self.promote()
        old = self.plan['files'].pop('releases/agent/v1.0.0/nubols.tar.gz')
        self.artifact.write_bytes(b'version two')
        old['sha256'] = publish.release.digest(self.artifact)
        self.plan['files']['releases/agent/v2.0.0/nubols.tar.gz'] = old
        self.plan['generated']['releases/agent/latest.txt'] = '2.0.0\n'
        receipt = self.promote()
        live = self.destination / 'current'
        self.assertEqual((live / 'releases/agent/v1.0.0/nubols.tar.gz').read_bytes(), b'exact qualified package')
        self.assertEqual((live / 'releases/agent/v2.0.0/nubols.tar.gz').read_bytes(), b'version two')
        self.assertIsNotNone(receipt['previous'])

    def test_path_traversal_and_symlinks_are_rejected(self):
        self.plan['generated']['../outside'] = 'bad'
        with self.assertRaisesRegex(ValueError, 'publication path'):
            self.promote()
        self.assertFalse((self.root / 'outside').exists())
        del self.plan['generated']['../outside']
        self.destination.mkdir(exist_ok=True)
        (self.destination / 'current').symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, 'escapes'):
            self.promote()

    def export(self):
        bundle = self.root / 'export'
        with patch.object(publish, 'describe', return_value=self.plan):
            approved = publish.export_bundle(self.candidate, bundle)
        return bundle, approved

    def test_bundle_publishes_without_original_checkout_or_build_tools(self):
        bundle, approved = self.export()
        self.artifact.unlink()
        with patch.object(publish.release, 'check_inputs', side_effect=AssertionError('No source checkout on host')), \
             patch.object(publish.release, 'tool_pins', side_effect=AssertionError('No build tools on host')):
            result = publish.promote_bundle(bundle, approved, self.destination)
        self.assertEqual(result['plan_sha256'], approved)
        self.assertEqual((self.destination / 'current/releases/agent/v1.0.0/nubols.tar.gz').read_bytes(), b'exact qualified package')

    def test_bundle_artifact_corruption_is_rejected(self):
        bundle, approved = self.export()
        (bundle / 'payload/releases/agent/v1.0.0/nubols.tar.gz').write_bytes(b'corrupt upload')
        with self.assertRaisesRegex(ValueError, 'snapshot does not match'):
            publish.promote_bundle(bundle, approved, self.destination)
        self.assertFalse(self.destination.exists())

    def test_changed_bundle_cannot_approve_itself(self):
        bundle, approved = self.export()
        record = publish.release.read(bundle / 'publication.json')
        record['plan']['generated']['releases/agent/latest.txt'] = '9.9.9\n'
        record['plan_sha256'] = publish.plan_digest(record['plan'])
        publish.release.save(bundle / 'publication.json', record)
        (bundle / 'payload/releases/agent/latest.txt').write_text('9.9.9\n')
        with self.assertRaisesRegex(ValueError, 'Approval must match'):
            publish.promote_bundle(bundle, approved, self.destination)
        self.assertFalse(self.destination.exists())

    def test_extra_private_bundle_file_is_rejected(self):
        bundle, approved = self.export()
        (bundle / 'payload/private.txt').write_text('synthetic private fixture')
        with self.assertRaisesRegex(ValueError, 'snapshot does not match'):
            publish.promote_bundle(bundle, approved, self.destination)

    def test_bundle_requires_qualified_publisher_version(self):
        bundle, _approved = self.export()
        record = publish.release.read(bundle / 'publication.json')
        record['plan']['publisher_sha256'] = 'b' * 64
        record['plan_sha256'] = publish.plan_digest(record['plan'])
        publish.release.save(bundle / 'publication.json', record)
        with self.assertRaisesRegex(ValueError, 'publisher from the qualified'):
            publish.promote_bundle(bundle, record['plan_sha256'], self.destination)


if __name__ == '__main__':
    unittest.main()
