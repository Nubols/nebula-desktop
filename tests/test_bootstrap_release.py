"""A bootstrap predecessor has different compiled version inputs, pinned dependencies."""
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

path = Path(__file__).parent / 'compatibility/bootstrap_fixture.py'
spec = importlib.util.spec_from_file_location('bootstrap_fixture', path)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class BootstrapTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='nubols-bootstrap-test-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / 'src-tauri'
        self.source.mkdir()
        (self.source / 'tauri.conf.json').write_text('{"version":"0.1.0","identifier":"com.nubols.desktop"}')
        (self.source / 'Cargo.toml').write_text('[package]\nname = "nebula-desktop"\nversion = "0.1.0"\n\n[dependencies]\nfixture-dependency = "1.2.3"\n')
        (self.source / 'Cargo.lock').write_text('version = 3\n[[package]]\nname = "fixture-dependency"\nversion = "1.2.3"\n\n[[package]]\nname = "nebula-desktop"\nversion = "0.1.0"\ndependencies = ["fixture-dependency"]\n')

    def test_distinct_version_preserves_dependencies_and_identity(self):
        result = fixture.prepare(self.root)
        self.assertEqual(result['kind'], 'bootstrap-predecessor')
        config = json.loads((self.source / 'tauri.conf.json').read_text())
        self.assertEqual(config['version'], '0.0.0-fixture')
        self.assertEqual(config['identifier'], 'com.nubols.desktop')
        self.assertIn('fixture-dependency = "1.2.3"', (self.source / 'Cargo.toml').read_text())
        self.assertIn('name = "fixture-dependency"\nversion = "1.2.3"', (self.source / 'Cargo.lock').read_text())
        self.assertIn('name = "nebula-desktop"\nversion = "0.0.0-fixture"', (self.source / 'Cargo.lock').read_text())

    def test_inconsistent_lockfile_fails_without_mutation(self):
        lock = self.source / 'Cargo.lock'
        lock.write_text(lock.read_text().replace('version = "0.1.0"', 'version = "9.9.9"'))
        before = {p.name: p.read_bytes() for p in self.source.iterdir()}
        with self.assertRaisesRegex(ValueError, 'lockfile'):
            fixture.prepare(self.root)
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.source.iterdir()})

    def test_preparation_cannot_be_applied_twice(self):
        fixture.prepare(self.root)
        with self.assertRaisesRegex(ValueError, 'already been prepared'):
            fixture.prepare(self.root)


if __name__ == '__main__':
    unittest.main()
