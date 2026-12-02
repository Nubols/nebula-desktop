#!/usr/bin/env python3
"""Write latest.json, the Tauri updater feed, for one Desktop release.

`updater_manifest.py build-config [--insecure-transport]` instead prints the
Tauri config for an update-enabled build: updater artifacts on, and the public
key from NUBOLS_UPDATER_PUBKEY (the bundler checks its signatures against it,
and the app enables updates only when it is set). --insecure-transport allows
an HTTP feed, for local tests only.

Each platform contributes its updater bundle and the .sig the bundler wrote
next to it (TAURI_SIGNING_PRIVATE_KEY). Platforms without a bundle are left
out, so their installations keep their version until a release includes them.
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

# Updater target -> file name pattern; {version} is filled in.
BUNDLES = {
    'windows-x86_64': 'Nubols_{version}_x64-setup.exe',
    'linux-x86_64': 'Nubols_{version}_amd64.AppImage',
    'darwin-aarch64': 'Nubols_{version}_aarch64.app.tar.gz',
    'darwin-x86_64': 'Nubols_{version}_x64.app.tar.gz',
}


def manifest(directory, version, base_url, notes='', now=None):
    platforms = {}
    for target, pattern in BUNDLES.items():
        name = pattern.format(version=version)
        bundle, signature = directory / name, directory / (name + '.sig')
        if not bundle.is_file():
            continue
        if not signature.is_file():
            raise SystemExit(f'{name} has no {name}.sig; build with TAURI_SIGNING_PRIVATE_KEY set')
        platforms[target] = {'signature': signature.read_text().strip(),
                             'url': f'{base_url.rstrip("/")}/v{version}/{name}'}
    if not platforms:
        raise SystemExit('No updater bundles found in ' + str(directory))
    stamp = (now or datetime.now(timezone.utc)).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    return {'version': version, 'notes': notes, 'pub_date': stamp, 'platforms': platforms}


def build_config(public_key, insecure=False):
    key = public_key.strip()
    if not key:
        raise SystemExit('Set NUBOLS_UPDATER_PUBKEY to the update public key')
    updater = {'pubkey': key}
    if insecure:
        updater['dangerousInsecureTransportProtocol'] = True
    return {'bundle': {'createUpdaterArtifacts': True}, 'plugins': {'updater': updater}}


def main():
    if sys.argv[1:2] == ['build-config']:
        print(json.dumps(build_config(os.environ.get('NUBOLS_UPDATER_PUBKEY', ''), '--insecure-transport' in sys.argv[2:])))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--version', required=True)
    parser.add_argument('--base-url', default='https://nubols.com/releases/desktop')
    parser.add_argument('--notes', default='')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    data = manifest(args.directory, args.version, args.base_url, args.notes)
    args.output.write_text(json.dumps(data, indent=2) + '\n')
    print('latest.json:', ', '.join(sorted(data['platforms'])))


if __name__ == '__main__':
    main()
