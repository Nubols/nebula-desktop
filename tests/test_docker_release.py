"""A cancelled release command must not leave its own container running."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('release_container_runner',
    Path(__file__).parents[1] / 'scripts/linux_release.py')
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class ContainerOwnershipTest(unittest.TestCase):
    def test_only_direct_docker_run_receives_an_ownership_file(self):
        with tempfile.TemporaryDirectory() as directory:
            cid = Path(directory) / 'command.cid'
            command = ['docker', 'run', '--rm', 'fixture', 'sleep', '30']
            wrapped, owns = release.docker_container_command(command, cid)
            self.assertTrue(owns)
            self.assertEqual(wrapped, ['docker', 'run', '--cidfile', str(cid), *command[2:]])
            for command in (['docker', 'build', '.'], ['python3', 'vm.py'], ['bun', 'test']):
                self.assertEqual(release.docker_container_command(command, cid), (command, False))
            cid.write_text('existing')
            with self.assertRaises(ValueError):
                release.docker_container_command(['docker', 'run', 'fixture'], cid)

    def test_removes_only_the_complete_recorded_container_id(self):
        with tempfile.TemporaryDirectory() as directory:
            cid = Path(directory) / 'command.cid'
            identifier = 'a' * 64
            cid.write_text(identifier + '\n')
            with patch.object(release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, identifier, '')) as run:
                release.remove_owned_container(cid, '/usr/bin/docker')
            self.assertEqual(run.call_args.args[0], ['/usr/bin/docker', 'rm', '--force', identifier])
            self.assertFalse(cid.exists())

    def test_auto_removed_container_is_success_but_daemon_failures_are_not(self):
        with tempfile.TemporaryDirectory() as directory:
            cid = Path(directory) / 'command.cid'
            for message, missing in [('Error: No such container: fixture', True),
                                     ('error: no such container: fixture', True),
                                     ('error: no such object: fixture', True),
                                     ('Cannot connect to Docker daemon', False)]:
                cid.write_text('b' * 64)
                with patch.object(release.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', message)):
                    if missing:
                        release.remove_owned_container(cid, 'docker')
                        self.assertFalse(cid.exists())
                    else:
                        with self.assertRaises(RuntimeError):
                            release.remove_owned_container(cid, 'docker')
                        self.assertTrue(cid.exists())

    def test_invalid_ids_cannot_remove_any_container(self):
        with tempfile.TemporaryDirectory() as directory:
            cid = Path(directory) / 'command.cid'
            for identifier in ('', 'short-id', '-f', 'a' * 64 + '\n' + 'b' * 64):
                cid.write_text(identifier)
                with patch.object(release.subprocess, 'run') as run:
                    with self.assertRaises(ValueError):
                        release.remove_owned_container(cid, 'docker')
                    run.assert_not_called()
