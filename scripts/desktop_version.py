#!/usr/bin/env python3
"""The Desktop version lives in tauri.conf.json, Cargo.toml and package.json.

  desktop_version.py            print it
  desktop_version.py check      fail unless all three agree
  desktop_version.py set 0.3.0  change all three (and Cargo.lock)

The in-app updater offers a release only when its version is higher, so every
Desktop release needs a new version.
"""
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
CONF, CARGO, LOCK, PACKAGE = (ROOT / 'src-tauri/tauri.conf.json', ROOT / 'src-tauri/Cargo.toml',
                              ROOT / 'src-tauri/Cargo.lock', ROOT / 'package.json')
SEMVER = re.compile(r'^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?$')
CARGO_VERSION = re.compile(r'(\[package\]\nname = "nubols-desktop"\nversion = ")([^"]+)(")')
LOCK_VERSION = re.compile(r'(name = "nubols-desktop"\nversion = ")([^"]+)(")')


def versions():
    return {'tauri.conf.json': json.loads(CONF.read_text())['version'],
            'Cargo.toml': CARGO_VERSION.search(CARGO.read_text()).group(2),
            'package.json': json.loads(PACKAGE.read_text())['version']}


def set_version(version):
    if not SEMVER.match(version):
        raise SystemExit('Not a semantic version: ' + version)
    for path in (CONF, PACKAGE):
        text = path.read_text()
        path.write_text(re.sub(r'("version": ")[^"]+(")', lambda m: m.group(1) + version + m.group(2), text, count=1))
    CARGO.write_text(CARGO_VERSION.sub(lambda m: m.group(1) + version + m.group(3), CARGO.read_text(), count=1))
    LOCK.write_text(LOCK_VERSION.sub(lambda m: m.group(1) + version + m.group(3), LOCK.read_text(), count=1))


def main(arguments):
    if arguments[:1] == ['set'] and len(arguments) == 2:
        set_version(arguments[1])
    found = versions()
    if len(set(found.values())) != 1:
        raise SystemExit('Desktop versions disagree: ' + ', '.join(f'{k} {v}' for k, v in found.items()))
    if not arguments:
        print(found['tauri.conf.json'])
    elif arguments not in (['check'],) and arguments[:1] != ['set']:
        raise SystemExit(__doc__)


if __name__ == '__main__':
    main(sys.argv[1:])
