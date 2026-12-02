#!/usr/bin/env python3
"""Populate Tauri's packaging cache only with checksum-pinned helper tools."""
import argparse
import hashlib
import json
from pathlib import Path
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, default=Path.home() / '.cache/tauri')
    args = parser.parse_args()
    manifest = Path(__file__).resolve().parents[2] / 'release/linux-packaging-tools.json'
    tools = json.loads(manifest.read_text())['tools']
    args.directory.mkdir(parents=True, exist_ok=True)
    for tool in tools:
        assert Path(tool['name']).name == tool['name']
        path = args.directory / tool['name']
        request = urllib.request.Request(tool['url'], headers={
            'Accept': 'application/octet-stream', 'User-Agent': 'Nubols-packaging'})
        # build.py ships verified copies from the host cache: some upstream URLs
        # (for example a "continuous" release) change after they were pinned.
        local = Path(__file__).resolve().parents[2] / 'release/packaging-cache' / tool['name']
        if path.exists():
            data = path.read_bytes()
        elif local.exists():
            data = local.read_bytes()
        else:
            data = urllib.request.urlopen(request, timeout=60).read()
        if hashlib.sha256(data).hexdigest() != tool['sha256']:
            raise RuntimeError('Packaging helper checksum mismatch: ' + tool['name'])
        if not path.exists():
            path.write_bytes(data)
        path.chmod(0o755)
        print('Verified packaging helper:', tool['name'])


if __name__ == '__main__':
    main()
