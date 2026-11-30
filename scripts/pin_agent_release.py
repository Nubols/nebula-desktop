#!/usr/bin/env python3
"""Pin Desktop to a published Agent release.

Downloads the release's checksums and Linux archive (from release hosting or a
local release directory), verifies them, and records the Agent version,
revision and binary checksum in release/runtime.json. Windows and Linux bundle
exactly that binary; the release workflow checks it again before building.

  pin_agent_release.py 0.2.0
  pin_agent_release.py 0.2.0 --source /path/to/release   # <source>/v0.2.0/...
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PIN = ROOT / 'release/runtime.json'
ARCHIVE = 'nebula-linux-x86_64.tar.gz'


def fetch(source, path):
    if source.startswith('https://'):
        with urllib.request.urlopen(source.rstrip('/') + '/' + path, timeout=120) as response:
            return response.read()
    return (Path(source) / path).read_bytes()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('version')
    parser.add_argument('--source', default='https://nubols.com/releases/agent')
    args = parser.parse_args()
    release = f'v{args.version}'
    sums = fetch(args.source, f'{release}/SHA256SUMS').decode()
    expected = [line.split()[0] for line in sums.splitlines() if line.endswith('  ' + ARCHIVE)]
    if len(expected) != 1:
        raise SystemExit(f'{release} has no single {ARCHIVE} checksum')
    archive = fetch(args.source, f'{release}/{ARCHIVE}')
    if hashlib.sha256(archive).hexdigest() != expected[0]:
        raise SystemExit('Archive checksum mismatch')
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        binary = tar.extractfile('nebula').read()
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'nebula'
        path.write_bytes(binary)
        path.chmod(0o755)
        reported = json.loads(subprocess.check_output([str(path), '--version']))
    if reported['version'] != args.version or reported['build']['dirty']:
        raise SystemExit(f'Archive reports {reported["version"]} (dirty={reported["build"]["dirty"]}), not a clean {args.version}')
    pin = json.loads(PIN.read_text())
    pin.pop('runtimeRelease', None)
    pin.update({'agentVersion': args.version, 'agentRevision': reported['build']['revision'],
                'runtimeApiVersion': reported['api_version'], 'runtimeSha256': hashlib.sha256(binary).hexdigest()})
    PIN.write_text(json.dumps(pin, indent=2) + '\n')
    print(f'Pinned Agent {args.version} ({reported["build"]["revision"][:12]})')


if __name__ == '__main__':
    main()
