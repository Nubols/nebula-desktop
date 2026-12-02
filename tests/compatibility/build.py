#!/usr/bin/env python3
"""Build a Desktop candidate without rebuilding or replacing the verified Agent."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

from runtime_notices import extract_notices, verify_notices

ROOT = Path(__file__).resolve().parents[2]
BASE = 'ubuntu:22.04@sha256:0a9887931b0e38af2e3487ed39e29436b0535c4f3f52e57745baaf79d1898956'


def command(*args):
    return subprocess.check_output(args, text=True, cwd=ROOT).strip()


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def portable_archive(artifact, version):
    metadata = artifact / 'runtime-version.json'
    metadata.write_text(json.dumps(version, indent=2) + '\n')
    archive = artifact / 'Nubols-portable-linux-x86_64.tar.gz'
    with tarfile.open(archive, 'w:gz') as tar:
        for name in ('Nubols', 'runtime', 'runtime-version.json'):
            tar.add(artifact / name, arcname='Nubols-portable/' + name)
    assets = sorted([*artifact.glob('*.deb'), *artifact.glob('*.AppImage'), archive])
    (artifact / 'SHA256SUMS').write_text(''.join(sha(path) + '  ' + path.name + '\n' for path in assets))


def read_agent_evidence(path, qualified):
    evidence = json.loads(path.read_text())
    expected = 'qualified-not-published' if qualified else 'candidate-not-published'
    if evidence.get('status') != expected:
        raise ValueError('Agent evidence status does not match the selected build mode')
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--agent-artifact', type=Path, required=True, help='Qualified Agent artifact directory')
    evidence = parser.add_mutually_exclusive_group(required=True)
    evidence.add_argument('--qualification', type=Path, help='Agent qualification certificate')
    evidence.add_argument('--agent-release', type=Path,
                          help='Local candidate release.json; preserves its unqualified status, for manual testing only')
    parser.add_argument('--output', type=Path, required=True, help='New directory outside the checkout')
    parser.add_argument('--allow-dirty', action='store_true', help='Local experiments; output remains dirty and not publishable')
    parser.add_argument('--with-upgrade-fixture', action='store_true', help='Compile a distinct bootstrap predecessor for installer transition tests')
    args = parser.parse_args()
    output, agent = args.output.resolve(), args.agent_artifact.resolve()
    if output == ROOT or ROOT in output.parents: parser.error('Output must be outside the repository')
    dirty = bool(command('git', 'status', '--porcelain', '--untracked-files=normal'))
    if dirty and not args.allow_dirty: parser.error('Commit Desktop source first, or explicitly use --allow-dirty for a local experiment')
    revision = command('git', 'rev-parse', 'HEAD')
    manifest = json.loads((agent / 'manifest.json').read_text())
    evidence_path = args.qualification or args.agent_release
    qualification = read_agent_evidence(evidence_path, qualified=bool(args.qualification))
    assert not manifest['version']['build']['dirty']
    assert sha(agent / 'nubols') == manifest['sha256'] == qualification['artifact_sha256']
    assert manifest['version']['build']['revision'] == qualification['source_revision']
    agent_archive = agent.parent / ('v' + manifest['version']['version']) / 'nubols-linux-x86_64.tar.gz'
    pin = json.loads((ROOT / 'release/runtime.json').read_text())
    package = json.loads((ROOT / 'package.json').read_text())
    archive = 'vendor/nebula-runtime-ui-' + pin['uiVersion'] + '.tgz'
    assert package['dependencies']['@nebula/runtime-ui'] == 'file:' + archive
    assert sha(ROOT / archive) == pin['uiSha256']
    bun = Path(shutil.which('bun') or str(Path.home() / '.bun/bin/bun')).resolve()
    rustc = shutil.which('rustc') or str(Path.home() / '.cargo/bin/rustc')
    sysroot = Path(command(rustc, '--print', 'sysroot'))
    output.mkdir(parents=True, exist_ok=False)
    # Only explicit source inputs enter the Docker context: no homes, secrets,
    # Git history, target/, node_modules/, or unrelated historical UI archives.
    with tempfile.TemporaryDirectory(prefix='nubols-desktop-build-') as directory:
        context = Path(directory) / 'desktop'
        context.mkdir()
        runtime = Path(directory) / 'runtime'
        runtime.mkdir()
        for name in ('nubols', 'manifest.json'):
            shutil.copy2(agent / name, runtime / name)
        notices = extract_notices(agent_archive, qualification['archive_sha256'], runtime / 'notices')
        for name in ('src', 'scripts', 'release'):
            shutil.copytree(ROOT / name, context / name)
        # Pinned packaging helpers already in the host's Tauri cache, checked
        # against release/linux-packaging-tools.json before they are used.
        tools = json.loads((ROOT / 'release/linux-packaging-tools.json').read_text())['tools']
        cache = context / 'release/packaging-cache'
        cache.mkdir(exist_ok=True)
        for tool in tools:
            cached = Path.home() / '.cache/tauri' / tool['name']
            if cached.is_file() and sha(cached) == tool['sha256']:
                shutil.copy2(cached, cache / tool['name'])
        (context / 'vendor').mkdir()
        shutil.copy2(ROOT / archive, context / archive)
        for pattern in ('package.json', 'bun.lock', 'index.html', 'tsconfig*.json', 'vite.config.ts', 'eslint.config.js'):
            for path in ROOT.glob(pattern): shutil.copy2(path, context / path.name)
        shutil.copytree(ROOT / 'src-tauri', context / 'src-tauri',
                        ignore=shutil.ignore_patterns('target', 'gen'))
        shutil.copytree(ROOT / 'tests', context / 'tests', ignore=shutil.ignore_patterns('__pycache__'))
        dockerfile = context / 'tests/compatibility/build.Dockerfile'
        build = ['docker', 'build', '--progress', 'plain', '--build-arg', 'BASE=' + BASE,
                 '--build-context', 'runtime=' + str(runtime), '--build-context', 'bun-tool=' + str(bun.parent),
                 '--build-context', 'rust-tool=' + str(sysroot), '-f', str(dockerfile),
                 '--target', 'artifact', '--output', 'type=local,dest=' + str(output / 'artifact'), str(context)]
        with (output / 'build.log').open('w') as log:
            subprocess.run(build, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
        if args.with_upgrade_fixture:
            fixture = list(build)
            fixture[fixture.index('--target') + 1] = 'fixture-artifact'
            fixture[fixture.index('--output') + 1] = 'type=local,dest=' + str(output / 'upgrade-fixture')
            with (output / 'fixture-build.log').open('w') as log:
                subprocess.run(fixture, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, check=True)
    artifact = output / 'artifact'
    assert sha(artifact / 'runtime/nubols') == manifest['sha256'], 'Bundled Agent bytes changed'
    versions = re.findall(r'\bGLIBC_([0-9.]+)', command('readelf', '--version-info', str(artifact / 'Nubols')))
    highest = max(versions, key=lambda value: tuple(map(int, value.split('.'))))
    assert tuple(map(int, highest.split('.'))) <= (2, 35), 'Desktop raised the baseline'
    # Verify the installed package carries the same Agent, not just the portable copy.
    debs = list(artifact.glob('*.deb'))
    images = list(artifact.glob('*.AppImage'))
    if len(debs) != 1 or len(images) != 1:
        raise ValueError('SDK must produce exactly one main Debian package and AppImage')
    deb = debs[0]
    with tempfile.TemporaryDirectory(prefix='nubols-desktop-deb-') as directory:
        subprocess.run(['dpkg-deb', '-x', str(deb), directory], check=True)
        bundled = list(Path(directory).glob('usr/lib/**/runtime/nubols'))
        assert len(bundled) == 1 and sha(bundled[0]) == manifest['sha256']
        verify_notices(bundled[0].parent / 'notices/nubols-agent', notices)
    image = images[0]
    with tempfile.TemporaryDirectory(prefix='nubols-desktop-appimage-') as directory:
        subprocess.run([str(image), '--appimage-extract'], cwd=directory,
                       stdout=subprocess.DEVNULL, check=True)
        bundled = list(Path(directory).glob('squashfs-root/usr/lib/**/runtime/nubols'))
        assert len(bundled) == 1 and sha(bundled[0]) == manifest['sha256'], 'AppImage changed Agent bytes'
        verify_notices(bundled[0].parent / 'notices/nubols-agent', notices)
    verify_notices(artifact / 'runtime/notices/nubols-agent', notices)
    portable_archive(artifact, manifest['version'])
    with tarfile.open(artifact / 'Nubols-portable-linux-x86_64.tar.gz') as portable:
        for name, digest in notices.items():
            data = portable.extractfile('Nubols-portable/runtime/notices/nubols-agent/' + name).read()
            assert hashlib.sha256(data).hexdigest() == digest
    if not dirty and (command('git', 'rev-parse', 'HEAD') != revision or
                      command('git', 'status', '--porcelain', '--untracked-files=normal')):
        raise ValueError('Desktop checkout changed during packaging; discard this candidate')
    result = {'status': 'built-not-qualified', 'desktop_revision': revision,
              'dirty': dirty, 'agent_evidence': {'kind': 'qualification' if args.qualification else 'local-candidate',
                  'status': qualification['status'], 'sha256': sha(evidence_path)}, 'baseline_image': BASE, 'architecture': 'x86_64',
              'glibc_required': highest, 'agent': manifest,
              'agent_notices': {'archive_sha256': qualification['archive_sha256'], 'files': notices},
              'ui': {'version': pin['uiVersion'], 'sha256': pin['uiSha256']},
              'configured_runtime_pin_matches': pin['agentRevision'] == manifest['version']['build']['revision']
                  and pin['runtimeSha256'] == manifest['sha256'],
              'toolchain': (artifact / 'toolchain.txt').read_text(), 'bun_sha256': sha(bun),
              'rustflags': '-C target-cpu=x86-64',
              'rustc_sha256': sha(sysroot / 'bin/rustc'), 'cargo_sha256': sha(sysroot / 'bin/cargo'),
              'files': {str(p.relative_to(artifact)): sha(p) for p in artifact.rglob('*') if p.is_file()}}
    if args.with_upgrade_fixture:
        predecessor = output / 'upgrade-fixture/predecessor.deb'
        info = json.loads((output / 'upgrade-fixture/fixture.json').read_text())
        with tempfile.TemporaryDirectory(prefix='nubols-desktop-predecessor-') as directory:
            subprocess.run(['dpkg-deb', '-x', str(predecessor), directory], check=True)
            bundled = list(Path(directory).glob('usr/lib/**/runtime/nubols'))
            assert len(bundled) == 1 and sha(bundled[0]) == manifest['sha256']
            verify_notices(bundled[0].parent / 'notices/nubols-agent', notices)
        assert command('dpkg-deb', '-f', str(predecessor), 'Version') == info['version']
        result['upgrade_fixture'] = {**info, 'file': 'upgrade-fixture/predecessor.deb',
                                     'sha256': sha(predecessor)}
    (output / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({k: result[k] for k in ('status', 'desktop_revision', 'dirty', 'glibc_required')}))


if __name__ == '__main__':
    main()
