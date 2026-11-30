#!/usr/bin/env python3
"""Prepare a distinctly versioned Desktop predecessor inside the build SDK only."""
import argparse
import json
from pathlib import Path
import re

VERSION = '0.0.0-fixture'


def prepare(root):
    root = Path(root)
    config_path = root / 'src-tauri/tauri.conf.json'
    config = json.loads(config_path.read_text())
    original = config['version']
    if original == VERSION:
        raise ValueError('Fixture source has already been prepared')
    cargo = root / 'src-tauri/Cargo.toml'
    contents = cargo.read_text()
    pattern = r'(?ms)(^\[package\]\n.*?^version\s*=\s*)"' + re.escape(original) + r'"'
    updated, count = re.subn(pattern, lambda match: match[1] + '"' + VERSION + '"', contents, count=1)
    if count != 1:
        raise ValueError('Cargo package version does not match Desktop config')
    lock = root / 'src-tauri/Cargo.lock'
    lock_pattern = r'(?m)(^name = "nebula-desktop"\nversion = )"' + re.escape(original) + r'"'
    updated_lock, count = re.subn(lock_pattern, lambda match: match[1] + '"' + VERSION + '"', lock.read_text())
    if count != 1:
        raise ValueError('Cargo lockfile does not contain the expected root version')
    # Validate all inputs before writing. Dependencies/Agent/UI remain untouched.
    config['version'] = VERSION
    config_path.write_text(json.dumps(config, indent=2) + '\n')
    cargo.write_text(updated)
    lock.write_text(updated_lock)
    return {'kind': 'bootstrap-predecessor', 'source_version': original, 'version': VERSION,
            'scope': 'installer transitions and current-format data retention; not historical schema migration'}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(prepare(args.root)))
