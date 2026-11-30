"""Candidate packaging must never silently substitute for qualification."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

compat = Path(__file__).parent / 'compatibility'
sys.path.insert(0, str(compat))
spec = importlib.util.spec_from_file_location('desktop_candidate_build', compat / 'build.py')
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)

class AgentEvidenceTest(unittest.TestCase):
    def test_evidence_kind_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'evidence.json'
            for status, qualified in [('candidate-not-published', False), ('qualified-not-published', True)]:
                path.write_text(json.dumps({'status': status}))
                self.assertEqual(build.read_agent_evidence(path, qualified)['status'], status)
                with self.assertRaises(ValueError):
                    build.read_agent_evidence(path, not qualified)
            path.write_text(json.dumps({'status': 'passed'}))
            for qualified in (False, True):
                with self.assertRaises(ValueError):
                    build.read_agent_evidence(path, qualified)

if __name__ == '__main__':
    unittest.main()
