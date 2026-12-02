"""Exercise certificate rejection paths without substituting simulated VM evidence."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from linux_release import DESKTOP_CHECKS

spec = importlib.util.spec_from_file_location('desktop_vm', ROOT / 'tests/compatibility/desktop_vm.py')
vm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(vm)


class DesktopCertificateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='nubols-desktop-certificate-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.candidate = self.root / 'build'
        self.agent = self.root / 'agent'
        self.output = self.root / 'evidence'
        artifact = self.candidate / 'artifact'
        artifact.mkdir(parents=True)
        self.package = artifact / 'fixture.deb'
        self.package.write_bytes(b'synthetic package, never a real qualification')
        self.files = {'fixture.deb': vm.checksum(self.package)}
        self.manifest = {'dirty': False, 'files': self.files, 'desktop_revision': 'a' * 40,
                         'ui': {'sha256': 'b' * 64}, 'upgrade_fixture': {'kind': 'bootstrap-predecessor'}}
        self.write_manifest()
        matrix = self.agent / 'tests/compatibility/matrix.json'
        matrix.parent.mkdir(parents=True)
        matrix.write_text(json.dumps({'vms': {'ubuntu-22.04': {'sha256': 'c' * 64},
                                              'ubuntu-24.04': {'sha256': 'd' * 64}}}))

    def write_manifest(self):
        (self.candidate / 'manifest.json').write_text(json.dumps(self.manifest))

    def result(self, candidate, source, image_spec, target, session, *_args, **_kwargs):
        return {'status': 'desktop-probe-only', 'checks': sorted(DESKTOP_CHECKS),
                'desktop_files': self.files, 'target': target, 'session': session,
                'image_sha256': image_spec['sha256'], 'kernel': 'synthetic-unit-test',
                'packages': [{'variant': variant, 'checks': sorted(vm.APPLICATION_CHECKS | {marker})}
                             for variant, marker in vm.FORMAT_CHECKS.items()]}

    def run_driver(self, callback=None):
        argv = ['desktop_vm.py', '--candidate', str(self.candidate), '--agent-source', str(self.agent),
                '--output', str(self.output), '--image', 'synthetic-unit-fixture']
        with patch.object(sys, 'argv', argv), patch.object(vm, 'probe', side_effect=callback or self.result) as probe, \
             contextlib.redirect_stdout(io.StringIO()):
            vm.main()
        return probe

    def test_missing_predecessor_fails_before_vm_boot(self):
        del self.manifest['upgrade_fixture']
        self.write_manifest()
        calls = []
        def boot(*args, **kwargs):
            calls.append(args)
            return self.result(*args, **kwargs)
        with self.assertRaisesRegex(ValueError, 'compiled predecessor'):
            self.run_driver(boot)
        self.assertEqual(calls, [])
        self.assertFalse((self.output / 'qualification.json').exists())

    def test_failed_cell_never_emits_a_certificate(self):
        def failing(*args, **kwargs):
            if args[3] == 'ubuntu-24.04':
                raise RuntimeError('synthetic VM failure')
            return self.result(*args, **kwargs)
        with self.assertRaisesRegex(RuntimeError, 'synthetic VM failure'):
            self.run_driver(failing)
        self.assertTrue((self.output / 'progress.json').is_file())
        self.assertFalse((self.output / 'qualification.json').exists())

    def test_partial_behavior_does_not_qualify(self):
        def incomplete(*args, **kwargs):
            result = self.result(*args, **kwargs)
            result['checks'].remove('clipboard-image')
            return result
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.run_driver(incomplete)
        self.assertFalse((self.output / 'qualification.json').exists())

    def test_complete_union_cannot_hide_missing_appimage_behavior(self):
        def incomplete(*args, **kwargs):
            result = self.result(*args, **kwargs)
            next(p for p in result['packages'] if p['variant'] == 'appimage')['checks'].remove('clipboard-image')
            return result
        with self.assertRaisesRegex(ValueError, 'incomplete: appimage'):
            self.run_driver(incomplete)
        self.assertFalse((self.output / 'qualification.json').exists())

    def test_missing_or_duplicate_format_cannot_qualify(self):
        complete = self.result(None, None, {'sha256': 'c' * 64}, 'ubuntu-22.04', 'wayland')
        with self.assertRaisesRegex(ValueError, 'incomplete: portable'):
            vm.validate_format_behavior({**complete, 'packages': complete['packages'][:-1]})
        with self.assertRaisesRegex(ValueError, 'incomplete: deb'):
            vm.validate_format_behavior({**complete, 'packages': [*complete['packages'], complete['packages'][0]]})

    def test_different_artifact_evidence_is_rejected(self):
        def wrong(*args, **kwargs):
            return {**self.result(*args, **kwargs), 'desktop_files': {'other.deb': 'e' * 64}}
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            self.run_driver(wrong)

    def test_artifact_mutation_during_matrix_is_rejected(self):
        def tampered(*args, **kwargs):
            self.package.write_bytes(b'tampered during qualification')
            return self.result(*args, **kwargs)
        with self.assertRaisesRegex(ValueError, 'artifact changed'):
            self.run_driver(tampered)
        self.assertFalse((self.output / 'qualification.json').exists())

    def test_certificate_requires_all_four_cells(self):
        probe = self.run_driver()
        self.assertEqual(probe.call_count, 4)
        report = json.loads((self.output / 'qualification.json').read_text())
        self.assertEqual({(r['target'], r['session']) for r in report['results']},
                         {(target, session) for target in ('ubuntu-22.04', 'ubuntu-24.04')
                          for session in ('x11', 'wayland')})
        self.assertEqual(report['desktop_files'], self.files)


if __name__ == '__main__':
    unittest.main()
