#!/usr/bin/env python3
"""Promote qualified bytes into an atomic static download tree; never rebuild."""
import argparse
import contextlib
import fcntl
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import tempfile

import linux_release as release


def relative(name):
    path = PurePosixPath(name)
    if path.is_absolute() or not path.parts or any(p in ('..', '.') for p in path.parts):
        raise ValueError('Invalid publication path')
    return path


def describe(candidate):
    """Derive a reviewable plan only from complete, checksum-verified evidence."""
    candidate = candidate.resolve()
    with release.candidate_lock(candidate):
        state = release.read(candidate / 'state.json')
        manifest = release.check_inputs(candidate, state)
        report = release.candidate_report(candidate, state)
        if report['status'] != 'qualified-not-published':
            raise ValueError('Only a fully qualified candidate can be published')
        publisher = candidate / 'sources/nubols-desktop/scripts/linux_publish.py'
        if not publisher.is_file() or release.digest(publisher) != release.digest(__file__):
            raise ValueError('Run the publisher from the pinned Desktop revision')
        agent = candidate / state['stages']['agent-build']['data']['release']
        desktop = candidate / state['stages']['desktop-build']['data']['build']
        versions = manifest['versions']
        files = {}
        def add(source, target):
            if source.is_symlink() or not source.is_file():
                raise ValueError('Only regular qualified files may be published')
            relative(target)
            files[target] = {'source': str(source.relative_to(candidate)),
                             'sha256': release.digest(source)}
        agent_root = 'releases/agent/v' + versions['agent'] + '/'
        for name in ('nubols-linux-x86_64.tar.gz', 'SHA256SUMS'):
            add(agent / ('v' + versions['agent']) / name, agent_root + name)
        add(candidate / 'sources/nubols-agent/scripts/install.sh', 'install.sh')
        desktop_root = 'releases/desktop/v' + versions['desktop'] + '/'
        for pattern in ('*.deb', '*.AppImage', '*portable*.tar.gz'):
            matches = list((desktop / 'artifact').glob(pattern))
            if len(matches) != 1:
                raise ValueError('Expected exactly one Desktop package: ' + pattern)
            add(matches[0], desktop_root + matches[0].name)
        # Installer/website metadata is activated together with the artifacts.
        generated = {'releases/agent/latest.txt': versions['agent'] + '\n',
                     'releases/desktop/latest.txt': versions['desktop'] + '\n'}
        sums = ''.join(value['sha256'] + '  ' + PurePosixPath(name).name + '\n'
                       for name, value in sorted(files.items()) if name.startswith(desktop_root))
        generated[desktop_root + 'SHA256SUMS'] = sums
        metadata = {'schema': 1, 'manifest_sha256': report['manifest_sha256'],
                    'versions': versions, 'sources': manifest['sources'],
                    'platform': manifest['platform'],
                    'downloads': {name: value['sha256'] for name, value in files.items()}}
        generated['releases/linux.json'] = release.encoded(metadata).decode()
        return {'schema': 1, 'publisher_sha256': release.digest(__file__),
                'candidate_manifest_sha256': report['manifest_sha256'],
                'files': files, 'generated': generated}


def plan_digest(plan):
    return release.sha_bytes(release.encoded(plan))


def verify_tree(tree, expected):
    if tree.is_symlink() or not tree.is_dir():
        raise ValueError('Publication tree must be a regular directory')
    actual = {}
    for path in tree.rglob('*'):
        if path.is_symlink():
            raise ValueError('Publication snapshot contains a symlink')
        if path.is_file():
            actual[path.relative_to(tree).as_posix()] = release.digest(path)
    if actual != expected:
        raise ValueError('Publication snapshot does not match its plan')


def materialize(candidate, plan, tree):
    """Copy unchanged artifacts and generate only the planned download metadata."""
    expected = {}
    for name, item in plan['files'].items():
        target = tree / str(relative(name))
        source = candidate / str(relative(item['source']))
        if source.is_symlink() or release.digest(source) != item['sha256']:
            raise ValueError('Qualified artifact changed before publication')
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        target.chmod(0o644)
        expected[name] = item['sha256']
    for name, value in plan['generated'].items():
        if name in expected:
            raise ValueError('Generated metadata collides with an artifact')
        target = tree / str(relative(name))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(value.encode())
        target.chmod(0o644)
        expected[name] = release.sha_bytes(value.encode())
    verify_tree(tree, expected)
    return expected


@contextlib.contextmanager
def publication_lock(root):
    with (root / '.publish.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def export_bundle(candidate, destination):
    """Seal only distributable bytes/metadata for transfer to a publication host."""
    candidate, destination = candidate.resolve(), destination.absolute()
    for protected in (candidate, release.ROOT):
        if destination.resolve() == protected or protected in destination.resolve().parents:
            raise ValueError('Export must stay outside the candidate and source checkout')
    plan = describe(candidate)
    destination.mkdir(parents=True, mode=0o700, exist_ok=False)
    payload = destination / 'payload'
    payload.mkdir()
    materialize(candidate, plan, payload)
    if plan_digest(describe(candidate)) != plan_digest(plan):
        raise ValueError('Candidate changed during export')
    release.save(destination / 'publication.json', {'plan_sha256': plan_digest(plan), 'plan': plan})
    return plan_digest(plan)


def bundle_plan(bundle):
    """Integrity alone is not approval: publication still requires its approved digest."""
    record = release.read(bundle / 'publication.json')
    plan = record['plan']
    if plan.get('schema') != 1 or plan_digest(plan) != record['plan_sha256']:
        raise ValueError('Exported publication plan changed')
    if plan.get('publisher_sha256') != release.digest(__file__):
        raise ValueError('Use the publisher from the qualified source revision')
    expected = {}
    for name, item in plan['files'].items():
        relative(name)
        expected[name] = item['sha256']
    for name, value in plan['generated'].items():
        relative(name)
        if name in expected:
            raise ValueError('Generated metadata collides with an artifact')
        expected[name] = release.sha_bytes(value.encode())
    verify_tree(bundle / 'payload', expected)
    return plan


def promote(candidate, approved_plan, destination):
    plan = describe(candidate)
    return activate(candidate, plan, approved_plan, destination,
                    lambda fresh: materialize(candidate, plan, fresh), lambda: describe(candidate))


def promote_bundle(bundle, approved_plan, destination):
    bundle = bundle.resolve()
    plan = bundle_plan(bundle)
    def copy(fresh):
        verified = bundle_plan(bundle)
        shutil.copytree(bundle / 'payload', fresh, dirs_exist_ok=True)
        expected = {name: item['sha256'] for name, item in verified['files'].items()}
        expected.update({name: release.sha_bytes(value.encode()) for name, value in verified['generated'].items()})
        verify_tree(fresh, expected)
        return expected
    return activate(bundle, plan, approved_plan, destination, copy, lambda: bundle_plan(bundle))


def activate(source_root, plan, approved_plan, destination, prepare, verify):
    """A static host serves destination/current; activation is one rename."""
    identifier = plan_digest(plan)
    if not re.fullmatch('[0-9a-f]{64}', approved_plan) or approved_plan != identifier:
        raise ValueError('Approval must match the exact reviewed publication plan SHA-256')
    destination = destination.absolute()
    if destination.is_symlink() or destination.resolve() == source_root.resolve() or source_root.resolve() in destination.resolve().parents:
        raise ValueError('Publication store must be separate from the candidate')
    destination.mkdir(parents=True, exist_ok=True)
    with publication_lock(destination):
        snapshots = destination / 'snapshots'
        if snapshots.is_symlink():
            raise ValueError('Snapshot directory must not be a symlink')
        snapshots.mkdir(exist_ok=True)
        snapshot = snapshots / identifier
        current = destination / 'current'
        if os.path.lexists(current) and not current.is_symlink():
            raise ValueError('Refusing to overwrite an unmanaged download directory')
        if current.is_symlink():
            prior = os.readlink(current)
            if not re.fullmatch(r'snapshots/[0-9a-f]{64}', prior):
                raise ValueError('Current download link escapes the managed store')
            prior_receipt = release.read(destination / ('receipt-' + prior.split('/')[-1] + '.json'))
            if prior_receipt.get('snapshot') != prior or prior_receipt.get('status') != 'published':
                raise ValueError('Current publication has no valid receipt')
            verify_tree(destination / prior, prior_receipt['files'])
        else:
            prior = None
        with tempfile.TemporaryDirectory(prefix='.publish-', dir=destination) as temporary:
            staged = Path(temporary) / 'tree'
            staged.mkdir()
            # Keep historical versions downloadable. Refuse to change a version's
            # bytes; changing latest metadata is the only permitted replacement.
            if prior:
                shutil.copytree(destination / prior, staged, dirs_exist_ok=True, symlinks=True)
                if any(p.is_symlink() for p in staged.rglob('*')):
                    raise ValueError('Prior download tree contains symlinks')
            fresh = Path(temporary) / 'fresh'
            fresh.mkdir()
            expected = prepare(fresh)
            for name in expected:
                source, target = fresh / name, staged / name
                if '/v' in name and target.exists() and release.digest(target) != expected[name]:
                    raise ValueError('Published version already exists with different bytes: ' + name)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, target)
                target.chmod(0o644)
            all_files = release.inventory(staged)
            verify_tree(staged, all_files)
            if snapshot.exists():
                verify_tree(snapshot, all_files)
            else:
                staged.rename(snapshot)
            if plan_digest(verify()) != identifier:
                raise ValueError('Candidate changed during publication staging')
            link = Path(temporary) / 'current'
            link.symlink_to('snapshots/' + identifier)
            link.replace(current)
        receipt = {'schema': 1, 'plan_sha256': identifier,
                   'manifest_sha256': plan['candidate_manifest_sha256'],
                   'snapshot': 'snapshots/' + identifier, 'previous': prior,
                   'files': all_files, 'status': 'published'}
        release.save(destination / ('receipt-' + identifier + '.json'), receipt)
        return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('plan', 'export', 'publish'))
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--candidate', type=Path)
    source.add_argument('--bundle', type=Path)
    parser.add_argument('--output', type=Path, help='NEW private export bundle directory')
    parser.add_argument('--destination', type=Path)
    parser.add_argument('--approve-plan', help='SHA-256 of the explicitly approved plan')
    args = parser.parse_args()
    if args.action == 'plan':
        plan = describe(args.candidate) if args.candidate else bundle_plan(args.bundle.resolve())
        print(release.encoded({'plan_sha256': plan_digest(plan), 'plan': plan}).decode(), end='')
    elif args.action == 'export':
        if not args.candidate or not args.output:
            parser.error('Export requires --candidate and --output')
        print(export_bundle(args.candidate, args.output))
    else:
        if not args.destination or not args.approve_plan:
            parser.error('Publication requires --destination and --approve-plan')
        result = (promote(args.candidate, args.approve_plan, args.destination) if args.candidate else
                  promote_bundle(args.bundle, args.approve_plan, args.destination))
        print(release.encoded(result).decode(), end='')


if __name__ == '__main__':
    main()
