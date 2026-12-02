#!/usr/bin/env python3
"""Manifest-driven Linux qualification. Local execution never dispatches CI."""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from release_tools import scanners

ROOT = Path(__file__).resolve().parents[1]
REPOSITORIES = {'agent': 'nubols-agent', 'frontend': 'nubols-frontend', 'desktop': 'nubols-desktop'}
STAGES = ('source', 'agent-build', 'agent-qualify', 'desktop-build', 'desktop-qualify')
DESKTOP_CHECKS = {'deb-clean-install', 'appimage-launch', 'appimage-extracted-launch', 'portable-launch',
                  'runtime-authentication', 'ui-chat', 'terminal-pty', 'native-file-picker',
                  'clipboard-image', 'external-link', 'close-stops-owned-runtime',
                  'reopen-preserves-state', 'upgrade', 'rollback', 'files-preserved'}


def digest(path):
    checksum = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2) + '\n').encode()


def save(path, value):
    """Atomic metadata updates; artifacts themselves are never overwritten."""
    path = Path(path)
    temporary = path.with_name(path.name + '.tmp')
    temporary.write_bytes(encoded(value))
    temporary.replace(path)


def read(path):
    return json.loads(Path(path).read_text())


def output(*args, cwd=None):
    return subprocess.check_output([str(a) for a in args], cwd=cwd, text=True).strip()


def git(repository, *args):
    return output('git', '-C', repository, *args)


def committed(repository, revision, path):
    return subprocess.check_output(['git', '-C', str(repository), 'show', revision + ':' + path])


def sha_bytes(data):
    return hashlib.sha256(data).hexdigest()


def tool_path(name):
    fallback = Path.home() / ('.bun/bin/bun' if name == 'bun' else '.cargo/bin/' + name)
    # rustup proxies dispatch by argv[0]; resolving rustc -> rustup changes
    # which command runs. Keep the invocation path, pin actual SDK bytes below.
    path = Path(shutil.which(name) or fallback).absolute()
    if not path.is_file():
        raise FileNotFoundError('Required release tool: ' + name)
    return path


def tool_pins():
    sysroot = Path(output(tool_path('rustc'), '--print', 'sysroot'))
    tools = {'bun': tool_path('bun'), 'rustc': sysroot / 'bin/rustc', 'cargo': sysroot / 'bin/cargo'}
    pins = {name: {'version': output(path, '--version'), 'sha256': digest(path)}
            for name, path in tools.items()}
    pins['rust_libraries'] = {'version': pins['rustc']['version'],
                             'sha256': sha_bytes(encoded(inventory(sysroot / 'lib')))}
    return pins


def validate_manifest(manifest):
    if manifest.get('schema') != 1 or manifest.get('platform') != 'linux-x86_64':
        raise ValueError('Only schema 1 / linux-x86_64 is supported')
    if set(manifest['sources']) != set(REPOSITORIES):
        raise ValueError('Agent, Frontend and Desktop revisions are required')
    for key, source in manifest['sources'].items():
        if not re.fullmatch('[0-9a-f]{40}', source['revision']):
            raise ValueError('Pin full Git commit revisions, not branches or tags')
        if source['repository'] != REPOSITORIES[key]:
            raise ValueError('Unexpected source repository')
    if not re.fullmatch('[0-9a-f]{64}', manifest['ui']['sha256']):
        raise ValueError('Pin the UI archive checksum')
    for name in ('agent', 'desktop', 'agent_checks'):
        if not re.fullmatch(r'[^@\s]+@sha256:[0-9a-f]{64}', manifest['images'][name]):
            raise ValueError('Build images must be digest-pinned')
    for name in ('agent', 'desktop', 'ui'):
        if not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z.-]+)?', manifest['versions'][name]):
            raise ValueError('Invalid release version')
    expected = 'vendor/nebula-runtime-ui-' + manifest['versions']['ui'] + '.tgz'
    if manifest['ui']['archive'] != expected:
        raise ValueError('UI archive must be the versioned repository vendor file')
    return manifest


def validate_sources(manifest, sources):
    agent, desktop = sources / REPOSITORIES['agent'], sources / REPOSITORIES['desktop']
    frontend = sources / REPOSITORIES['frontend']
    matrix = read(agent / 'tests/compatibility/matrix.json')
    files = {'agent_matrix_sha256': agent / 'tests/compatibility/matrix.json',
             'packaging_tools_sha256': desktop / 'release/linux-packaging-tools.json',
             'security_tools_sha256': desktop / 'release/security-tools.json',
             'agent_sdk_sha256': desktop / 'tests/compatibility/agent-source.Dockerfile'}
    for name, path in files.items():
        if digest(path) != manifest['contracts'][name]:
            raise ValueError('Pinned release contract differs: ' + name)
    if matrix['targets'][matrix['build_target']]['image'] != manifest['images']['agent']:
        raise ValueError('Agent build image differs from manifest')
    import ast
    tree = ast.parse((desktop / 'tests/compatibility/build.py').read_text())
    baseline = next(ast.literal_eval(n.value) for n in tree.body
                    if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'BASE' for t in n.targets))
    if baseline != manifest['images']['desktop']:
        raise ValueError('Desktop build image differs from manifest')
    sdk = (desktop / 'tests/compatibility/agent-source.Dockerfile').read_text().splitlines()[0]
    if sdk != 'ARG BASE=' + manifest['images']['agent_checks']:
        raise ValueError('Agent source-check SDK differs from manifest')
    versions = {'agent': (agent / 'VERSION').read_text().strip(),
                'desktop': read(desktop / 'src-tauri/tauri.conf.json')['version'],
                'ui': read(frontend / 'package.json')['version']}
    if versions != manifest['versions']:
        raise ValueError('Source versions differ from manifest')
    pin = read(desktop / 'release/runtime.json')
    if pin['uiVersion'] != versions['ui'] or pin['uiSha256'] != manifest['ui']['sha256']:
        raise ValueError('Desktop UI pin differs from manifest')
    if digest(desktop / manifest['ui']['archive']) != manifest['ui']['sha256']:
        raise ValueError('UI archive checksum differs')
    for script in ('linux_release.py', 'release_tools.py'):
        if digest(desktop / 'scripts' / script) != digest(ROOT / 'scripts' / script):
            raise ValueError('Run the coordinator from the pinned Desktop revision')


def initialize(repositories, destination):
    sources = {}
    for key, name in REPOSITORIES.items():
        path = repositories / name
        sources[key] = {'repository': name, 'revision': git(path, 'rev-parse', 'HEAD')}
    def contents(key, path):
        return committed(repositories / REPOSITORIES[key], sources[key]['revision'], path)
    matrix = json.loads(contents('agent', 'tests/compatibility/matrix.json'))
    runtime = json.loads(contents('desktop', 'release/runtime.json'))
    desktop = json.loads(contents('desktop', 'src-tauri/tauri.conf.json'))
    frontend = json.loads(contents('frontend', 'package.json'))
    if frontend['version'] != runtime['uiVersion']:
        raise ValueError('Commit matching UI archive/version pins in Desktop first')
    archive = 'vendor/nebula-runtime-ui-' + runtime['uiVersion'] + '.tgz'
    if sha_bytes(contents('desktop', archive)) != runtime['uiSha256']:
        raise ValueError('Committed UI archive does not match its pin')
    # The baseline is a literal in the existing candidate builder.
    import ast
    tree = ast.parse(contents('desktop', 'tests/compatibility/build.py'))
    baseline = next(ast.literal_eval(n.value) for n in tree.body
                    if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'BASE' for t in n.targets))
    manifest = {
        'schema': 1, 'platform': 'linux-x86_64', 'sources': sources,
        'versions': {'agent': contents('agent', 'VERSION').decode().strip(),
                     'desktop': desktop['version'], 'ui': frontend['version']},
        'ui': {'archive': archive, 'sha256': runtime['uiSha256']},
        'images': {'agent': matrix['targets'][matrix['build_target']]['image'], 'desktop': baseline,
                   'agent_checks': contents('desktop', 'tests/compatibility/agent-source.Dockerfile').decode().splitlines()[0].removeprefix('ARG BASE=')},
        'contracts': {'agent_matrix_sha256': sha_bytes(contents('agent', 'tests/compatibility/matrix.json')),
                      'packaging_tools_sha256': sha_bytes(contents('desktop', 'release/linux-packaging-tools.json')),
                      'security_tools_sha256': sha_bytes(contents('desktop', 'release/security-tools.json')),
                      'agent_sdk_sha256': sha_bytes(contents('desktop', 'tests/compatibility/agent-source.Dockerfile'))},
        'toolchains': tool_pins(),
    }
    validate_manifest(manifest)
    destination = destination.resolve()
    if destination.exists():
        raise FileExistsError('Refusing to overwrite a release manifest')
    destination.parent.mkdir(parents=True, exist_ok=True)
    save(destination, manifest)
    return manifest


def fingerprint(manifest):
    return sha_bytes(encoded(manifest))


def ci_inputs(environment=None):
    """Keep the manual workflow's immutable storage/pin rules in shared code."""
    environment = os.environ if environment is None else environment
    manifest = validate_manifest(json.loads(environment['RELEASE_MANIFEST']))
    configured = environment.get('RELEASE_STORE', '')
    if not configured or '\n' in configured or '\r' in configured or not Path(configured).is_absolute():
        raise ValueError('Set NUBOLS_RELEASE_STORE to an absolute persistent directory on the self-hosted runner')
    store = Path(configured).resolve()
    workspace = Path(environment['GITHUB_WORKSPACE']).resolve()
    temporary = Path(environment['RUNNER_TEMP']).resolve()
    if any(store == p or p in store.parents for p in (workspace, temporary)):
        raise ValueError('Release store must survive workspace/runner-temp cleanup')
    store.mkdir(parents=True, mode=0o700, exist_ok=True)
    if store.stat().st_uid != os.getuid() or store.stat().st_mode & 0o077:
        raise ValueError('Release store must be owned by the runner user with mode 0700')
    identifier = fingerprint(manifest)
    manifests = store / 'manifests'
    manifests.mkdir(mode=0o700, exist_ok=True)
    path = manifests / (identifier + '.json')
    if path.exists():
        if path.is_symlink() or fingerprint(read(path)) != identifier:
            raise ValueError('Stored manifest has changed')
    else:
        with path.open('xb') as saved:
            saved.write(encoded(manifest))
    outputs = {key: manifest['sources'][key]['revision'] for key in REPOSITORIES}
    outputs.update(manifest=str(path), candidate=str(store / 'candidates' / identifier))
    with Path(environment['GITHUB_OUTPUT']).open('a') as target:
        for key, value in outputs.items():
            target.write(key + '=' + value + '\n')
    return outputs


def inventory(directory):
    directory = Path(directory)
    return {str(p.relative_to(directory)): digest(p) for p in sorted(directory.rglob('*'))
            if p.is_file() and not p.is_symlink()}


def snapshot(candidate, paths):
    result = {}
    for path in paths:
        path = Path(path)
        for file in sorted(path.rglob('*')) if path.is_dir() else [path]:
            if file.is_symlink():
                raise ValueError('Evidence/artifact symlinks are not accepted')
            if file.is_file():
                result[str(file.relative_to(candidate))] = {
                    'sha256': digest(file), 'mode': file.stat().st_mode & 0o777}
    return result


def verify_recorded_outputs(candidate, state):
    for name, record in state['stages'].items():
        if record['status'] != 'passed':
            continue
        paths = [candidate / p for p in record['output_roots']]
        if any(not p.exists() for p in paths) or snapshot(candidate, paths) != record['outputs']:
            raise ValueError('Recorded artifacts or evidence changed: ' + name)


def candidate_report(candidate, state):
    manifest = read(candidate / 'manifest.json')
    verify_recorded_outputs(candidate, state)
    passed = all(state['stages'].get(stage, {}).get('status') == 'passed' for stage in STAGES)
    if passed:
        agent = read(candidate / state['stages']['agent-qualify']['data']['qualification'])
        desktop = read(candidate / state['stages']['desktop-build']['data']['build'] / 'manifest.json')
        guests = read(candidate / state['stages']['desktop-qualify']['data']['qualification'])
        if (agent['status'] != 'qualified-not-published'
                or agent['source_revision'] != manifest['sources']['agent']['revision']
                or agent['artifact_sha256'] != desktop['agent']['sha256']
                or desktop['desktop_revision'] != manifest['sources']['desktop']['revision']
                or desktop['ui']['sha256'] != manifest['ui']['sha256']
                or guests['status'] != 'qualified'
                or guests['desktop_files'] != desktop['files']):
            raise ValueError('Complete qualification certificates do not match the candidate')
        matrix = read(candidate / 'sources/nubols-agent/tests/compatibility/matrix.json')
        expected = {name + ':' + session for name in matrix['vms'] for session in ('x11', 'wayland')}
        results = guests['results']
        if len(results) != len(expected) or {r['target'] + ':' + r['session'] for r in results} != expected:
            raise ValueError('Desktop qualification is missing OS/session combinations')
        for result in results:
            if (result['status'] != 'passed' or not DESKTOP_CHECKS <= set(result['checks'])
                    or result['image_sha256'] != matrix['vms'][result['target']]['sha256']):
                raise ValueError('Incomplete or mismatched desktop behavior checks')
    status = 'qualified-not-published' if passed else 'incomplete'
    artifacts = {}
    agent_build = state['stages'].get('agent-build', {})
    if agent_build.get('status') == 'passed' and agent_build.get('data', {}).get('release'):
        summary = read(candidate / agent_build['data']['release'] / 'release.json')
        artifacts['agent'] = {'nubols': summary['artifact_sha256'],
                              'nubols-linux-x86_64.tar.gz': summary['archive_sha256']}
    desktop_build = state['stages'].get('desktop-build', {})
    if desktop_build.get('status') == 'passed' and desktop_build.get('data', {}).get('build'):
        summary = read(candidate / desktop_build['data']['build'] / 'manifest.json')
        artifacts['desktop'] = {name: checksum for name, checksum in summary['files'].items()
                                if name.endswith(('.deb', '.AppImage', '.tar.gz'))}
    report = {'schema': 1, 'status': status, 'manifest_sha256': fingerprint(manifest),
              'sources': manifest['sources'], 'versions': manifest['versions'],
              'pipeline_sha256': state['pipeline_sha256'], 'stages': state['stages'], 'artifacts': artifacts}
    save(candidate / 'report.json', report)
    lines = ['# Nubols Linux candidate', '', 'Status: ' + status, '',
             '| Stage | Status |', '| --- | --- |']
    lines.extend('| ' + stage + ' | ' + state['stages'].get(stage, {}).get('status', 'not-run') + ' |'
                 for stage in STAGES)
    lines += ['', '| Component | Version | Source revision |', '| --- | --- | --- |']
    lines.extend('| ' + key + ' | ' + manifest['versions']['ui' if key == 'frontend' else key] +
                 ' | ' + source['revision'] + ' |' for key, source in manifest['sources'].items())
    if artifacts:
        lines += ['', '| Artifact | SHA-256 |', '| --- | --- |']
        lines.extend('| ' + component + '/' + name + ' | ' + checksum + ' |'
                     for component, files in artifacts.items() for name, checksum in files.items())
    lines += ['', 'Manifest SHA-256: ' + fingerprint(manifest),
              '', 'Qualification is specific to these source revisions and artifact checksums.',
              'Publication requires a separate explicit operation.']
    (candidate / 'report.md').write_text('\n'.join(lines) + '\n')
    return report


@contextlib.contextmanager
def candidate_lock(candidate):
    with (candidate / '.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError('Another command is operating on this candidate') from error
        yield


def prepare(manifest_path, repositories, candidate):
    manifest = validate_manifest(read(manifest_path))
    candidate = candidate.resolve()
    for name in REPOSITORIES.values():
        source = (repositories / name).resolve()
        if candidate == source or source in candidate.parents:
            raise ValueError('Candidate outputs must be outside every source repository')
    if candidate.exists():
        raise FileExistsError('Use a new candidate directory; existing artifacts are immutable')
    # Verify all source pins exist before creating any candidate state.
    for key, name in REPOSITORIES.items():
        if git(repositories / name, 'rev-parse', manifest['sources'][key]['revision'] + '^{commit}') != manifest['sources'][key]['revision']:
            raise ValueError('Source commit mismatch')
    candidate.mkdir(parents=True, mode=0o700)
    save(candidate / 'manifest.json', manifest)
    try:
        for key, name in REPOSITORIES.items():
            destination = candidate / 'sources' / name
            destination.parent.mkdir(exist_ok=True)
            subprocess.run(['git', 'clone', '--quiet', '--no-hardlinks', '--no-checkout', '--local',
                            str(repositories / name), str(destination)], check=True)
            subprocess.run(['git', '-C', str(destination), 'checkout', '--quiet', '--detach',
                            manifest['sources'][key]['revision']], check=True)
            if git(destination, 'status', '--porcelain'):
                raise ValueError('Prepared checkout is not clean')
        state = {'schema': 1, 'manifest_sha256': fingerprint(manifest),
                 'pipeline_sha256': digest(__file__), 'stages': {}}
        validate_sources(manifest, candidate / 'sources')
        save(candidate / 'state.json', state)
        candidate_report(candidate, state)
    except BaseException as error:
        save(candidate / 'prepare-error.json', {'error': str(error)})
        raise
    return manifest


def check_inputs(candidate, state):
    manifest = validate_manifest(read(candidate / 'manifest.json'))
    if fingerprint(manifest) != state['manifest_sha256']:
        raise ValueError('Candidate manifest changed; create a new candidate')
    if digest(__file__) != state['pipeline_sha256']:
        raise ValueError('Coordinator changed; create a new candidate')
    for key, name in REPOSITORIES.items():
        repository = candidate / 'sources' / name
        if git(repository, 'rev-parse', 'HEAD') != manifest['sources'][key]['revision'] or git(repository, 'status', '--porcelain'):
            raise ValueError('Pinned checkout changed: ' + name)
    if tool_pins() != manifest['toolchains']:
        raise ValueError('Bun/Rust toolchain bytes or versions changed')
    validate_sources(manifest, candidate / 'sources')
    verify_recorded_outputs(candidate, state)
    return manifest


def docker_container_command(command, cid_path):
    """Identify a directly owned container without matching unrelated processes."""
    if len(command) >= 2 and Path(str(command[0])).name == 'docker' and str(command[1]) == 'run':
        if cid_path.exists():
            raise ValueError('Container ownership file already exists')
        return [*command[:2], '--cidfile', str(cid_path), *command[2:]], True
    return command, False


def remove_owned_container(cid_path, docker):
    if not cid_path.exists():
        return
    identifier = cid_path.read_text().strip()
    if not re.fullmatch('[0-9a-f]{64}', identifier):
        raise ValueError('Invalid release container ownership record')
    removed = subprocess.run([str(docker), 'rm', '--force', identifier],
                             capture_output=True, text=True, timeout=30)
    if removed.returncode and not any(message in removed.stderr.casefold()
                                     for message in ('no such container', 'no such object')):
        raise RuntimeError('Could not remove release container: ' + removed.stderr.strip()[:500])
    cid_path.unlink()


def run_command(candidate, stage, command, cwd):
    logs = candidate / 'logs'
    logs.mkdir(exist_ok=True)
    number = len(list(logs.glob(stage + '-*.log')))
    path = logs / (stage + '-' + str(number).zfill(2) + '.log')
    cid_path = path.with_suffix('.cid')
    command, owns_container = docker_container_command(command, cid_path)
    environment = {k: v for k, v in os.environ.items()
                   if not k.startswith('NUBOLS_') and k not in ('OPENAI_API_KEY', 'ANTHROPIC_API_KEY')}
    environment['PATH'] = str(tool_path('bun').parent) + ':' + str(tool_path('cargo').parent) + ':' + environment.get('PATH', '')
    environment['CARGO_BUILD_JOBS'] = '2'
    print(stage + ': ' + ' '.join(str(a) for a in command), flush=True)
    with path.open('w') as log:
        process = subprocess.Popen([str(a) for a in command], cwd=cwd, env=environment,
                                   stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            code = process.wait(timeout=3600)
        except BaseException:
            # Python VM drivers handle SIGINT with finally blocks that tear
            # down their isolated QEMU/container fixtures.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGINT)
            try:
                process.wait(timeout=60)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
            raise
        finally:
            # Killing a Docker client does not necessarily stop its container.
            # Clean up by the CID written by this exact command, even on timeout.
            if owns_container:
                remove_owned_container(cid_path, command[0])
    if code:
        raise RuntimeError('Command failed (' + str(code) + '); inspect ' + str(path))
    return path


def execute_stage(candidate, stage, manifest, state, work):
    sources = candidate / 'sources'
    agent = sources / REPOSITORIES['agent']
    frontend = sources / REPOSITORIES['frontend']
    desktop = sources / REPOSITORIES['desktop']
    run = lambda command, cwd=agent: run_command(candidate, stage, command, cwd)
    python = sys.executable
    if stage == 'source':
        tools = scanners(desktop / 'release/security-tools.json', candidate / 'tool-cache')
        for repository in (agent, frontend, desktop):
            name = repository.name
            run([tools['gitleaks'], 'git', '--redact', '--no-banner', '--report-format', 'json',
                 '--report-path', work / (name + '-history.json'), repository], repository)
            run([tools['trivy'], 'fs', '--scanners', 'vuln,secret', '--severity', 'HIGH,CRITICAL',
                 '--exit-code', '1', '--format', 'json', '--output', work / (name + '-security.json'),
                 '--skip-dirs', '.git', '--skip-dirs', 'node_modules',
                 '--skip-dirs', 'src-tauri/target', repository], repository)
        sdk = 'nubols-agent-source:' + manifest['contracts']['agent_sdk_sha256'][:12]
        run(['docker', 'build', '--build-arg', 'BASE=' + manifest['images']['agent_checks'],
             '-f', desktop / 'tests/compatibility/agent-source.Dockerfile', '-t', sdk, desktop], desktop)
        home = work / 'agent-home'
        home.mkdir()
        def agent_check(command, cwd=agent):
            # Container paths match the candidate's isolated host paths so test
            # fixtures and generated compilation databases stay internally valid.
            run(['docker', 'run', '--rm', '--init', '--user', str(os.getuid()) + ':' + str(os.getgid()),
                 '-e', 'HOME=/release-home', '-v', str(home) + ':/release-home',
                 '-v', str(sources) + ':' + str(sources), '-v', str(work) + ':' + str(work),
                 '-w', cwd, sdk, *command], cwd)
        for command in (['make', 'format-check'], ['make', '-j2', 'test'], ['make', '-j2', 'nubols'],
                        ['make', 'lint'], ['make', 'profile-test'],
                        ['make', 'profile-smoke', 'PROFILE_ARGS=--settle-seconds 0.2']):
            agent_check(command)
        clang = work / 'clang-source'
        subprocess.run(['git', 'clone', '--quiet', '--no-hardlinks', '--local', str(agent), str(clang)], check=True)
        agent_check(['make', '-j2', 'CXX=clang++-18', 'CC=clang-18'], clang)
        agent_check(['make', '-j2', 'test', 'CXX=clang++-18', 'CC=clang-18'], clang)
        for repository in (frontend, desktop):
            for command in (['bun', 'install', '--frozen-lockfile'], ['bun', 'audit', '--audit-level=high'],
                            ['bun', 'test'], ['bun', 'run', 'lint'], ['bun', 'run', 'build']):
                run(command, repository)
        run(['bun', 'scripts/test-consumer.ts'], frontend)
        run([python, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_*release*.py'], desktop)
        run(['cargo', 'test', '--locked', '--manifest-path', 'src-tauri/Cargo.toml'], desktop)
        # Confirm the pinned compiled UI really comes from the declared source.
        import tarfile
        archived = set()
        with tarfile.open(desktop / manifest['ui']['archive']) as archive:
            for member in archive.getmembers():
                if member.name.startswith('package/dist/') and not member.isdir():
                    if not member.isfile() or '..' in Path(member.name).parts or member.name in archived:
                        raise ValueError('UI archive contains an unsafe or repeated compiled entry')
                    archived.add(member.name)
                    compiled = frontend / member.name.removeprefix('package/')
                    if not compiled.is_file() or archive.extractfile(member).read() != compiled.read_bytes():
                        raise ValueError('UI archive differs from pinned Frontend source: ' + member.name)
        expected = {'package/' + str(p.relative_to(frontend)) for p in (frontend / 'dist').rglob('*') if p.is_file()}
        if archived != expected:
            raise ValueError('UI archive and compiled source contain different file sets')
        return {'checks': 'source-tests-builds-lint-security-and-ui-provenance'}, list(work.glob('*.json'))
    if stage == 'agent-build':
        release = work / 'release'
        run([python, 'scripts/release-linux.py', '--with-upgrade-fixture', '--output', release])
        summary = read(release / 'release.json')
        if summary['source_revision'] != manifest['sources']['agent']['revision'] or summary['version'] != manifest['versions']['agent']:
            raise ValueError('Agent candidate version/revision differs from release manifest')
        return {'release': str(release.relative_to(candidate))}, [release]
    release = candidate / state['stages']['agent-build']['data']['release']
    if stage == 'agent-qualify':
        userlands, kernels = work / 'userlands', work / 'kernels'
        run([python, 'tests/compatibility/policy_test.py', release / 'artifact/nubols'])
        run([python, 'tests/compatibility/run.py', '--artifact', release / 'artifact',
             '--release', release, '--output', userlands])
        run([python, 'tests/compatibility/install_test.py', '--release', release,
             '--previous', release / 'upgrade-fixture', '--output', work / 'installer.json'])
        run(['docker', 'build', '-f', 'tests/compatibility/containers/vm.Dockerfile',
             '-t', 'nubols-release-vm:' + fingerprint(manifest)[:12], '.'])
        run([python, 'tests/compatibility/vm.py', '--artifact', release / 'artifact',
             '--image', 'nubols-release-vm:' + fingerprint(manifest)[:12], '--output', kernels])
        certificate = work / 'qualification.json'
        run([python, 'tests/compatibility/certify.py', '--release', release,
             '--userlands', userlands / 'results.json', '--kernels', kernels / 'results.json',
             '--installer', work / 'installer.json', '--output', certificate])
        return {'qualification': str(certificate.relative_to(candidate))}, [userlands, kernels, work / 'installer.json', certificate]
    if stage == 'desktop-build':
        qualification = candidate / state['stages']['agent-qualify']['data']['qualification']
        build = work / 'desktop'
        run([python, 'tests/compatibility/build.py', '--agent-artifact', release / 'artifact',
             '--qualification', qualification, '--with-upgrade-fixture', '--output', build], desktop)
        result = read(build / 'manifest.json')
        if result['dirty'] or result['desktop_revision'] != manifest['sources']['desktop']['revision']:
            raise ValueError('Desktop candidate is not the pinned clean source')
        if result['ui']['sha256'] != manifest['ui']['sha256']:
            raise ValueError('Desktop bundled a different UI archive')
        run(['env', 'NUBOLS_DESKTOP_TEST_RUNTIME=' + str(build / 'artifact/runtime/nubols'),
             'cargo', 'test', '--locked', '--manifest-path', 'src-tauri/Cargo.toml',
             'native_runtime::tests::bundled_runtime_starts_authenticates_and_stops',
             '--', '--ignored'], desktop)
        # The external release manifest is the assembly authority. Keep the
        # legacy repository runtime pin mismatch visible, never silently change it.
        assembly = {'manifest_sha256': fingerprint(manifest), 'agent': result['agent'],
                    'desktop_revision': result['desktop_revision'], 'ui': result['ui']}
        save(build / 'assembly.json', assembly)
        return {'build': str(build.relative_to(candidate))}, [build]
    if stage == 'desktop-qualify':
        build = candidate / state['stages']['desktop-build']['data']['build']
        run([python, 'tests/compatibility/install.py', '--candidate', build, '--output', work / 'userlands'], desktop)
        run([python, 'tests/compatibility/desktop_vm.py', '--candidate', build,
             '--agent-source', agent, '--image', 'nubols-release-vm:' + fingerprint(manifest)[:12],
             '--output', work / 'vms'], desktop)
        certificate = read(work / 'vms/qualification.json')
        if certificate['status'] != 'qualified' or certificate['desktop_files'] != read(build / 'manifest.json')['files']:
            raise ValueError('Desktop VM evidence does not qualify these exact artifacts')
        return {'qualification': str((work / 'vms/qualification.json').relative_to(candidate))}, [work / 'userlands', work / 'vms']
    raise ValueError('Unknown stage')


def run_stages(candidate, until):
    candidate = candidate.resolve()
    with candidate_lock(candidate):
        state = read(candidate / 'state.json')
        manifest = check_inputs(candidate, state)
        if until == 'desktop-qualify' and not (candidate / 'sources/nubols-desktop/tests/compatibility/desktop_vm.py').is_file():
            raise RuntimeError('Pinned Desktop source has no real desktop VM harness; full qualification cannot run')
        for stage in STAGES[:STAGES.index(until) + 1]:
            prior = state['stages'].get(stage)
            if prior and prior['status'] == 'passed':
                continue
            number = len(list((candidate / 'work' / stage).glob('attempt-*'))) if (candidate / 'work' / stage).exists() else 0
            work = candidate / 'work' / stage / ('attempt-' + str(number).zfill(3))
            work.mkdir(parents=True)
            record = {'status': 'running', 'attempt': number, 'started_at': time.time()}
            state['stages'][stage] = record
            save(candidate / 'state.json', state)
            try:
                data, paths = execute_stage(candidate, stage, manifest, state, work)
                paths += sorted((candidate / 'logs').glob(stage + '-*.log'))
                record.update(status='passed', data=data, finished_at=time.time(),
                              output_roots=[str(p.relative_to(candidate)) for p in paths],
                              outputs=snapshot(candidate, paths))
                check_inputs(candidate, state)
            except BaseException as error:
                record.update(status='failed', error=str(error), finished_at=time.time())
                raise
            finally:
                save(candidate / 'state.json', state)
                candidate_report(candidate, state)
        return candidate_report(candidate, state)


def qualify(manifest_path, repositories, candidate, until):
    """One entry point for local execution and the manual workflow wrapper."""
    if not candidate.exists():
        prepare(manifest_path, repositories, candidate)
    elif fingerprint(read(manifest_path)) != fingerprint(read(candidate / 'manifest.json')):
        raise ValueError('Existing candidate belongs to another manifest')
    return run_stages(candidate, until)


def main():
    def terminated(_signal, _frame):
        raise KeyboardInterrupt('Release command terminated')
    signal.signal(signal.SIGTERM, terminated)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    sub.add_parser('ci-input', help='Validate the manual workflow environment and retain its pinned manifest')
    init = sub.add_parser('init', help='Pin committed sources without freezing development')
    init.add_argument('--repositories', type=Path, required=True)
    init.add_argument('--manifest', type=Path, required=True)
    prep = sub.add_parser('prepare', help='Create isolated clean checkouts and candidate metadata')
    prep.add_argument('--repositories', type=Path, required=True)
    prep.add_argument('--manifest', type=Path, required=True)
    prep.add_argument('--candidate', type=Path, required=True)
    run = sub.add_parser('run', help='Run/resume the same local qualification stages')
    run.add_argument('--candidate', type=Path, required=True)
    run.add_argument('--until', choices=STAGES, default=STAGES[-1])
    report = sub.add_parser('report', help='Verify recorded outputs and show current qualification')
    report.add_argument('--candidate', type=Path, required=True)
    full = sub.add_parser('qualify', help='Prepare and run/resume one pinned Linux candidate')
    full.add_argument('--repositories', type=Path, required=True)
    full.add_argument('--manifest', type=Path, required=True)
    full.add_argument('--candidate', type=Path, required=True)
    full.add_argument('--until', choices=STAGES, default=STAGES[-1])
    args = parser.parse_args()
    if args.action == 'ci-input':
        result = ci_inputs()
        print('Persistent candidate: ' + result['candidate'])
    elif args.action == 'init':
        result = initialize(args.repositories.resolve(), args.manifest)
        print('Pinned manifest: ' + fingerprint(result))
    elif args.action == 'prepare':
        prepare(args.manifest, args.repositories.resolve(), args.candidate)
        print('Prepared: ' + str(args.candidate.resolve()))
    elif args.action == 'run':
        result = run_stages(args.candidate, args.until)
        print(result['status'])
    elif args.action == 'qualify':
        result = qualify(args.manifest, args.repositories.resolve(), args.candidate.resolve(), args.until)
        print(result['status'])
    else:
        with candidate_lock(args.candidate):
            state = read(args.candidate / 'state.json')
            check_inputs(args.candidate, state)
            print(candidate_report(args.candidate, state)['status'])


if __name__ == '__main__':
    main()
