"""Release checkpoints must reject stale sources, altered artifacts and partial evidence."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location('linux_release', SCRIPTS / 'linux_release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

PINS = {name: {'version': 'fixture', 'sha256': 'a' * 64} for name in ('bun', 'rustc', 'cargo')}
IMAGE = 'fixture:1@sha256:' + 'b' * 64


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='nubols-release-test-')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.repositories = self.root / 'repositories'
        self.repositories.mkdir()
        self.manifest_path = self.root / 'release.json'
        self.candidate = self.root / 'candidate'
        self.tools = patch.object(release, 'tool_pins', return_value=PINS)
        self.tools.start()
        self.addCleanup(self.tools.stop)
        for name in release.REPOSITORIES.values():
            p = self.repositories / name
            p.mkdir()
            self.command(p, 'init', '--quiet')
            self.command(p, 'config', 'user.name', 'Release fixture')
            self.command(p, 'config', 'user.email', 'fixture@example.invalid')
            (p / '.gitignore').write_text('__pycache__/\n')
        self.write('agent', 'VERSION', '0.1.1\n')
        self.write('agent', 'tests/compatibility/matrix.json', json.dumps({
            'build_target': 'fixture', 'targets': {'fixture': {'image': IMAGE}}}))
        self.write('frontend', 'package.json', '{"version":"0.1.265"}')
        self.write('desktop', 'src-tauri/tauri.conf.json', '{"version":"0.1.0"}')
        self.write('desktop', 'tests/compatibility/build.py', 'BASE = ' + repr(IMAGE) + '\n')
        self.write('desktop', 'tests/compatibility/agent-source.Dockerfile', 'ARG BASE=' + IMAGE + '\n')
        self.write('desktop', 'release/linux-packaging-tools.json', '{}')
        self.write('desktop', 'release/security-tools.json', '{}')
        archive = b'fixture-ui-archive'
        self.write('desktop', 'vendor/nebula-runtime-ui-0.1.265.tgz', archive)
        self.write('desktop', 'release/runtime.json', json.dumps({
            'uiVersion': '0.1.265', 'uiSha256': release.sha_bytes(archive)}))
        for script in ('linux_release.py', 'release_tools.py'):
            self.write('desktop', 'scripts/' + script, (SCRIPTS / script).read_bytes())
        for name in release.REPOSITORIES.values():
            p = self.repositories / name
            self.command(p, 'add', '.')
            self.command(p, 'commit', '--quiet', '-m', 'Synthetic release inputs')
        self.manifest = release.initialize(self.repositories, self.manifest_path)

    def command(self, repository, *args):
        return subprocess.check_output(['git', '-C', str(repository), *args],
                                       stderr=subprocess.PIPE, text=True).strip()

    def write(self, key, name, content):
        p = self.repositories / release.REPOSITORIES[key] / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode() if isinstance(content, str) else content)
        return p

    def prepare(self):
        return release.prepare(self.manifest_path, self.repositories, self.candidate)

    def test_preparation_uses_commits_and_leaves_ongoing_work_untouched(self):
        changed = self.write('agent', 'VERSION', 'developer-work-in-progress\n')
        self.prepare()
        self.assertEqual(changed.read_text(), 'developer-work-in-progress\n')
        self.assertEqual((self.candidate / 'sources/nubols-agent/VERSION').read_text(), '0.1.1\n')
        state = release.read(self.candidate / 'state.json')
        self.assertEqual(release.candidate_report(self.candidate, state)['status'], 'incomplete')

    def test_moving_refs_and_unpinned_images_are_rejected(self):
        self.manifest['sources']['agent']['revision'] = 'main'
        with self.assertRaisesRegex(ValueError, 'full Git'):
            release.validate_manifest(self.manifest)
        self.manifest['sources']['agent']['revision'] = 'a' * 40
        self.manifest['images']['agent'] = 'ubuntu:latest'
        with self.assertRaisesRegex(ValueError, 'digest-pinned'):
            release.validate_manifest(self.manifest)

    def test_manifest_and_candidate_are_not_overwritten(self):
        with self.assertRaises(FileExistsError):
            release.initialize(self.repositories, self.manifest_path)
        self.prepare()
        with self.assertRaises(FileExistsError):
            self.prepare()

    def ci_environment(self, store=None):
        return {'RELEASE_MANIFEST': json.dumps(self.manifest),
                'RELEASE_STORE': str(store or self.root / 'persistent-ci'),
                'GITHUB_WORKSPACE': str(self.root / 'ci-workspace'),
                'RUNNER_TEMP': str(self.root / 'ci-temporary'),
                'GITHUB_OUTPUT': str(self.root / 'ci-outputs')}

    def test_ci_manifest_survives_runner_cleanup_and_retries(self):
        environment = self.ci_environment()
        first = release.ci_inputs(environment)
        second = release.ci_inputs(environment)
        self.assertEqual(first, second)
        stored = Path(first['manifest'])
        self.assertEqual(release.read(stored), self.manifest)
        self.assertNotIn(Path(environment['RUNNER_TEMP']), stored.parents)
        self.assertNotIn(Path(environment['GITHUB_WORKSPACE']), stored.parents)
        self.assertEqual(first['agent'], self.manifest['sources']['agent']['revision'])

    def test_ci_store_cannot_be_temporary_or_publicly_readable(self):
        for path in (self.root / 'ci-workspace/releases', self.root / 'ci-temporary/releases'):
            with self.assertRaisesRegex(ValueError, 'survive'):
                release.ci_inputs(self.ci_environment(path))
        public = self.root / 'public-ci'
        public.mkdir(mode=0o755)
        with self.assertRaisesRegex(ValueError, '0700'):
            release.ci_inputs(self.ci_environment(public))

    def test_ci_does_not_overwrite_tampered_stored_manifest(self):
        environment = self.ci_environment()
        outputs = release.ci_inputs(environment)
        path = Path(outputs['manifest'])
        path.write_text('{"changed":true}')
        with self.assertRaisesRegex(ValueError, 'Stored manifest has changed'):
            release.ci_inputs(environment)
        self.assertEqual(path.read_text(), '{"changed":true}')

    def test_prepare_refuses_outputs_inside_a_source_checkout(self):
        with self.assertRaisesRegex(ValueError, 'outside'):
            release.prepare(self.manifest_path, self.repositories,
                            self.repositories / 'nubols-agent/candidate')
        self.assertFalse((self.repositories / 'nubols-agent/candidate').exists())

    def test_declared_image_cannot_silently_differ_from_actual_builder(self):
        self.manifest['images']['agent'] = 'other:1@sha256:' + 'c' * 64
        release.save(self.manifest_path, self.manifest)
        with self.assertRaisesRegex(ValueError, 'Agent build image'):
            self.prepare()

    def test_manifest_and_checkout_changes_block_resume(self):
        self.prepare()
        state = release.read(self.candidate / 'state.json')
        p = self.candidate / 'sources/nubols-agent/VERSION'
        p.write_text('changed\n')
        with self.assertRaisesRegex(ValueError, 'checkout changed'):
            release.check_inputs(self.candidate, state)
        self.command(p.parent, 'restore', 'VERSION')
        m = release.read(self.candidate / 'manifest.json')
        m['versions']['agent'] = '9.9.9'
        release.save(self.candidate / 'manifest.json', m)
        with self.assertRaisesRegex(ValueError, 'manifest changed'):
            release.check_inputs(self.candidate, state)

    def test_candidate_lock_prevents_two_writers(self):
        self.prepare()
        with release.candidate_lock(self.candidate):
            with self.assertRaisesRegex(RuntimeError, 'Another command'):
                with release.candidate_lock(self.candidate):
                    self.fail('A concurrent writer acquired the lock')

    def test_changed_toolchain_blocks_resume(self):
        self.prepare()
        altered = {**PINS, 'bun': {'version': 'other', 'sha256': 'c' * 64}}
        with patch.object(release, 'tool_pins', return_value=altered):
            with self.assertRaisesRegex(ValueError, 'toolchain bytes'):
                release.check_inputs(self.candidate, release.read(self.candidate / 'state.json'))

    def test_incomplete_desktop_harness_fails_before_expensive_builds(self):
        self.prepare()
        with patch.object(release, 'execute_stage') as execute:
            with self.assertRaisesRegex(RuntimeError, 'real desktop VM harness'):
                release.run_stages(self.candidate, 'desktop-qualify')
            execute.assert_not_called()

    def test_ui_archive_cannot_escape_the_vendor_directory(self):
        self.manifest['ui']['archive'] = '../../outside'
        with self.assertRaisesRegex(ValueError, 'vendor file'):
            release.validate_manifest(self.manifest)

    def test_failed_stage_retries_without_rebuilding_completed_stage(self):
        self.prepare()
        calls = []
        fail = [True]
        def execute(candidate, stage, manifest, state, work):
            calls.append(stage)
            (work / 'output').write_text('first bytes')
            if stage == 'agent-build' and fail[0]:
                raise RuntimeError('Synthetic build failure')
            return {'fixture': True}, [work / 'output']
        with patch.object(release, 'execute_stage', side_effect=execute):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic'):
                release.run_stages(self.candidate, 'agent-build')
            failed = release.read(self.candidate / 'state.json')
            self.assertEqual(failed['stages']['source']['status'], 'passed')
            self.assertEqual(failed['stages']['agent-build']['status'], 'failed')
            fail[0] = False
            release.run_stages(self.candidate, 'agent-build')
        self.assertEqual(calls, ['source', 'agent-build', 'agent-build'])
        self.assertTrue((self.candidate / 'work/agent-build/attempt-000/output').exists())
        self.assertTrue((self.candidate / 'work/agent-build/attempt-001/output').exists())

    def test_modified_evidence_or_executable_mode_blocks_resume(self):
        self.prepare()
        def execute(candidate, stage, manifest, state, work):
            p = work / 'artifact'
            p.write_bytes(b'qualified bytes')
            p.chmod(0o755)
            return {}, [p]
        with patch.object(release, 'execute_stage', side_effect=execute):
            release.run_stages(self.candidate, 'source')
        p = self.candidate / 'work/source/attempt-000/artifact'
        p.chmod(0o644)
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            release.run_stages(self.candidate, 'source')
        p.chmod(0o755)
        p.write_bytes(b'altered bytes')
        with self.assertRaisesRegex(ValueError, 'evidence changed'):
            release.run_stages(self.candidate, 'source')

    def test_passed_statuses_without_qualification_proof_are_not_qualified(self):
        self.prepare()
        state = release.read(self.candidate / 'state.json')
        state['stages'] = {name: {'status': 'passed', 'data': {},
                                  'output_roots': [], 'outputs': {}} for name in release.STAGES}
        with self.assertRaises((KeyError, ValueError, FileNotFoundError)):
            release.candidate_report(self.candidate, state)


if __name__ == '__main__':
    unittest.main()
