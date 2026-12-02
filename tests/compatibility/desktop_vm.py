#!/usr/bin/env python3
"""Boot isolated desktop guests; a probe is explicitly not release qualification."""
import argparse
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shlex
import secrets
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zlib


APPLICATION_CHECKS = {
    'desktop-window', 'onboarding', 'runtime-authentication', 'ui-chat',
    'native-file-picker', 'clipboard-image', 'external-link', 'terminal-pty',
    'close-stops-owned-runtime', 'files-preserved', 'reopen-preserves-state',
}
FORMAT_CHECKS = {'deb': 'deb-clean-install', 'appimage': 'appimage-launch',
                 'appimage-extracted': 'appimage-extracted-launch', 'portable': 'portable-launch'}


def validate_format_behavior(result):
    """A union of checks must not hide untested behavior in another package."""
    for variant, marker in FORMAT_CHECKS.items():
        packages = [package for package in result.get('packages', [])
                    if package.get('variant') == variant and not package.get('transition')]
        if len(packages) != 1 or not (APPLICATION_CHECKS | {marker}) <= set(packages[0]['checks']):
            raise ValueError('Desktop package behavior is incomplete: ' + variant)


def command(*args, timeout=600):
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError('Command failed: ' + ' '.join(str(a) for a in args[:3]) + '\n' +
                           result.stdout[-3000:] + '\n' + result.stderr[-2000:])
    return result.stdout.strip()


def checksum(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def png_screenshot(source, target):
    """Encode QEMU's RGB PPM without adding an image-tool dependency to runners."""
    with source.open('rb') as image:
        if image.readline().strip() != b'P6':
            raise ValueError('Unexpected QEMU screenshot format')
        width, height = map(int, image.readline().split())
        if image.readline().strip() != b'255' or not 0 < width * height <= 16000000:
            raise ValueError('Unexpected QEMU screenshot dimensions')
        pixels = image.read()
    if len(pixels) != width * height * 3:
        raise ValueError('Incomplete QEMU screenshot')
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    rows = b''.join(b'\0' + pixels[row * width * 3:(row + 1) * width * 3] for row in range(height))
    target.write_bytes(b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 2, 0, 0, 0)) +
                       chunk(b'IDAT', zlib.compress(rows)) + chunk(b'IEND', b''))


def wait(predicate, label, seconds=180):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (RuntimeError, subprocess.TimeoutExpired):
            pass
        time.sleep(1)
    raise RuntimeError('Timed out waiting for ' + label)


class Guest:
    def __init__(self, spec, image, artifact, work, cache):
        self.work, self.container = work, None
        cache.mkdir(parents=True, exist_ok=True)
        disk = cache / (spec['sha256'] + '.img')
        if not disk.exists():
            temporary = disk.with_suffix('.download')
            with urllib.request.urlopen(spec['url'], timeout=60) as source, temporary.open('wb') as target:
                import shutil
                shutil.copyfileobj(source, target)
            if checksum(temporary) != spec['sha256']:
                raise ValueError('Guest image checksum mismatch')
            temporary.rename(disk)
        if checksum(disk) != spec['sha256']:
            raise ValueError('Cached guest image checksum mismatch')
        self.container = command('docker', 'run', '-d', '--rm', '--network', 'host', '--device', '/dev/kvm',
            '--label', 'nubols.release.fixture=desktop', '--user', str(os.getuid()) + ':' + str(os.getgid()),
            '--group-add', str(os.stat('/dev/kvm').st_gid), '-v', str(work) + ':/work',
            '-v', str(cache) + ':/images:ro', '-v', str(artifact) + ':/artifact:ro',
            image, 'sleep', 'infinity')
        try:
            command('docker', 'exec', '--user', '0', self.container, 'useradd', '-M', '-o', '-u',
                    str(os.getuid()), '-g', '0', '-d', '/work', '-s', '/bin/bash', 'release-fixture')
            self.tool('ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', '/work/key')
            public = (work / 'key.pub').read_text().strip()
            (work / 'user-data').write_text('#cloud-config\nusers:\n  - name: tester\n'
                '    groups: [sudo, video, input]\n    sudo: ["ALL=(ALL) NOPASSWD:ALL"]\n'
                '    shell: /bin/bash\n    ssh_authorized_keys:\n      - ' + public +
                '\nssh_pwauth: false\ndisable_root: true\n')
            (work / 'meta-data').write_text('instance-id: nubols-desktop-fixture\nlocal-hostname: nubols-desktop-fixture\n')
            self.tool('genisoimage', '-quiet', '-output', '/work/seed.iso', '-volid', 'cidata',
                      '-joliet', '-rock', '/work/user-data', '/work/meta-data')
            self.tool('qemu-img', 'create', '-f', 'qcow2', '-F', 'qcow2', '-b',
                      '/images/' + disk.name, '/work/disk.qcow2', '24G')
            with socket.socket() as port:
                port.bind(('127.0.0.1', 0))
                self.port = port.getsockname()[1]
            self.ssh_args = ['ssh', '-o', 'StrictHostKeyChecking=no', '-o', 'UserKnownHostsFile=/dev/null',
                '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=3', '-o', 'ServerAliveInterval=5',
                '-o', 'ServerAliveCountMax=2', '-i', '/work/key', '-p', str(self.port), 'tester@127.0.0.1']
            command('docker', 'exec', '-d', self.container, 'qemu-system-x86_64',
                '-enable-kvm', '-cpu', 'qemu64', '-m', '3072', '-smp', '2',
                '-device', 'virtio-vga,xres=1920,yres=1080', '-display', 'vnc=unix:/work/vnc.sock',
                '-qmp', 'unix:/work/qmp.sock,server=on,wait=off', '-serial', 'file:/work/serial.log',
                '-drive', 'file=/work/disk.qcow2,format=qcow2',
                '-drive', 'file=/work/seed.iso,format=raw,media=cdrom',
                '-netdev', 'user,id=net0,hostfwd=tcp:127.0.0.1:' + str(self.port) + '-:22',
                '-device', 'virtio-net-pci,netdev=net0')
            wait(lambda: self.ssh('true') == '', 'guest SSH')
            self.ssh('sudo cloud-init status --wait', timeout=300)
            self.input_token = secrets.token_hex(24)
            guest = self
            class Keyboard(BaseHTTPRequestHandler):
                def log_message(self, *_args):
                    pass

                def do_POST(self):
                    if self.headers.get('Authorization') != 'Bearer ' + guest.input_token:
                        self.send_error(403)
                        return
                    try:
                        if self.path == '/screenshot':
                            guest.qmp({'execute': 'screendump', 'arguments': {'filename': '/work/desktop-before-close.ppm'}})
                            self.send_response(204)
                            self.end_headers()
                            return
                        length = int(self.headers.get('Content-Length', '0'))
                        if not 0 < length <= 4096:
                            raise ValueError('Invalid keyboard input size')
                        keys = json.loads(self.rfile.read(length))
                        if not isinstance(keys, list) or not 1 <= len(keys) <= 8 or any(
                                not isinstance(k, str) or not k.replace('_', '').isalnum() for k in keys):
                            raise ValueError('Invalid virtual keyboard chord')
                        guest.qmp({'execute': 'send-key', 'arguments': {'keys': [
                            {'type': 'qcode', 'data': key} for key in keys], 'hold-time': 40}})
                        self.send_response(204)
                        self.end_headers()
                    except Exception:
                        self.send_error(400, 'Virtual keyboard request failed')
            self.input_server = ThreadingHTTPServer(('127.0.0.1', 0), Keyboard)
            threading.Thread(target=self.input_server.serve_forever, daemon=True).start()
        except BaseException:
            self.close()
            raise

    def tool(self, *args, timeout=600):
        return command('docker', 'exec', self.container, *args, timeout=timeout)

    def ssh(self, script, timeout=600):
        return self.tool(*self.ssh_args, script, timeout=timeout)

    def qmp(self, request):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(5)
            client.connect(str(self.work / 'qmp.sock'))
            channel = client.makefile('rwb')
            json.loads(channel.readline())  # QMP greeting
            for message in ({'execute': 'qmp_capabilities'}, request):
                channel.write(json.dumps(message).encode() + b'\n')
                channel.flush()
                while True:
                    response = json.loads(channel.readline())
                    if 'error' in response:
                        raise RuntimeError('QMP rejected virtual keyboard input')
                    if 'return' in response:
                        break

    def copy(self, source, destination):
        source = Path(source)
        # Only fixture files and candidate packages are copied into the guest.
        import shutil
        staging = self.work / ('copy-' + source.name)
        shutil.copy2(source, staging)
        return self.tool('scp', '-q', '-O', '-o', 'StrictHostKeyChecking=no',
                         '-o', 'UserKnownHostsFile=/dev/null', '-i', '/work/key', '-P', str(self.port),
                         '/work/' + staging.name, 'tester@127.0.0.1:' + destination)

    def close(self):
        if getattr(self, 'input_server', None):
            self.input_server.shutdown()
            self.input_server.server_close()
            self.input_server = None
        if self.container:
            command('docker', 'rm', '-f', self.container, timeout=30)
            self.container = None


def probe(candidate, source, spec, target, session, image, output, cache, extended=False, formats=False, native=False, transitions=False):
    artifact = candidate / 'artifact'
    manifest = json.loads((candidate / 'manifest.json').read_text())
    if manifest['dirty']:
        raise ValueError('Desktop VM testing requires a clean candidate')
    debs = list(artifact.glob('*.deb'))
    if len(debs) != 1 or checksum(debs[0]) != manifest['files'][debs[0].name]:
        raise ValueError('Debian candidate checksum mismatch')
    with tempfile.TemporaryDirectory(prefix='nubols-desktop-vm-') as directory:
        work = Path(directory)
        guest = None
        try:
            print('Booting isolated ' + target + ' desktop guest', flush=True)
            guest = Guest(spec, image, artifact, work, cache)
            print('Guest ready; installing the exact candidate and desktop session', flush=True)
            guest.copy(debs[0], '/home/tester/candidate.deb')
            guest.copy(Path(__file__).with_name('fixtures') / 'desktop_probe.py', '/home/tester/desktop_probe.py')
            packages = guest.ssh('sudo apt-get update && sudo DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && '
                'sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends '
                '/home/tester/candidate.deb xserver-xorg lightdm openbox dbus-x11 '
                'python3-pyatspi at-spi2-core xdotool wmctrl fonts-dejavu-core weston kbd libfuse2 '
                'python3-gi gir1.2-gtk-3.0 xdg-desktop-portal-gtk xdg-utils', timeout=1200)
            (output / (target + '-packages.log')).write_text(packages)
            setup = """set -eu
mkdir -p /home/tester/.local/bin
cat > /home/tester/.local/bin/release-session <<'EOF'
#!/usr/bin/python3
import json, os
keys = ('HOME', 'DISPLAY', 'XAUTHORITY', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')
with open('/home/tester/gui-env.json', 'w') as output:
    json.dump({k:os.environ[k] for k in keys if k in os.environ}, output)
os.execvp('openbox-session', ['openbox-session'])
EOF
chmod +x /home/tester/.local/bin/release-session
printf '%s\n' '[Desktop Entry]' 'Name=Nubols release fixture' 'Type=Application' 'Exec=dbus-run-session -- /home/tester/.local/bin/release-session' | sudo tee /usr/share/xsessions/nubols-release.desktop >/dev/null
sudo mkdir -p /etc/lightdm/lightdm.conf.d
printf '%s\n' '[Seat:*]' 'autologin-user=tester' 'autologin-user-timeout=0' 'user-session=nubols-release' | sudo tee /etc/lightdm/lightdm.conf.d/90-nebula-release.conf >/dev/null
sudo systemctl enable lightdm
sudo systemctl restart lightdm
"""
            if session == 'wayland':
                setup = """set -eu
cat > /home/tester/wayland-session.py <<'EOF'
import json, os, pathlib, subprocess, time
env = dict(os.environ, GDK_BACKEND='wayland', WAYLAND_DISPLAY='nubols-release')
with open('/home/tester/weston-launch.log', 'w') as log:
    child = subprocess.Popen(['weston', '--backend=drm-backend.so', '--use-pixman',
                              '--socket=nubols-release', '--idle-time=0',
                              '--log=/home/tester/weston.log'], env=env, stdout=log, stderr=log)
    for _ in range(300):
        if child.poll() is not None:
            raise SystemExit('Weston exited before readiness')
        if pathlib.Path(env['XDG_RUNTIME_DIR'], 'nubols-release').is_socket():
            subprocess.run(['dbus-update-activation-environment', 'WAYLAND_DISPLAY', 'GDK_BACKEND',
                            'XDG_RUNTIME_DIR'], env=env, check=True)
            keys = ('HOME', 'GDK_BACKEND', 'WAYLAND_DISPLAY', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS')
            with open('/home/tester/gui-env.json', 'w') as output:
                json.dump({k:env[k] for k in keys if k in env}, output)
            break
        time.sleep(.1)
    child.wait()
EOF
cat > /home/tester/.bash_profile <<'EOF'
if [ "$(tty)" = /dev/tty1 ]; then
  exec dbus-run-session -- python3 /home/tester/wayland-session.py
fi
EOF
sudo systemctl disable --now lightdm
sudo mkdir -p /etc/systemd/system/getty@tty1.service.d
printf '%s\n' '[Service]' 'ExecStart=' 'ExecStart=-/sbin/agetty --autologin tester --noclear %I linux' | sudo tee /etc/systemd/system/getty@tty1.service.d/90-nebula-release.conf >/dev/null
sudo systemctl daemon-reload
sudo chvt 1
sudo systemctl restart getty@tty1
"""
            guest.ssh(setup)
            print('Waiting for native ' + session + ' session', flush=True)
            wait(lambda: guest.ssh('test -f /home/tester/gui-env.json && echo ready') == 'ready', 'native ' + session + ' session')
            print('Running real Desktop onboarding/runtime probe', flush=True)
            def exercise(application, variant, more=False, resume=False):
                print('Testing ' + variant + (' application behavior' if more else ' startup/retained state'), flush=True)
                arguments = ['python3', '/home/tester/desktop_probe.py', '--application', application,
                             '--variant', variant, '--runtime-sha256', manifest['agent']['sha256'],
                             '--input-url', 'http://10.0.2.2:' + str(guest.input_server.server_port),
                             '--input-token', guest.input_token]
                if more:
                    arguments.append('--extended')
                    if native:
                        arguments.append('--native')
                if resume:
                    arguments.append('--resume')
                value = json.loads(guest.ssh(shlex.join(arguments), timeout=240).splitlines()[-1])
                value['variant'] = variant
                return value
            tested = [exercise('/usr/bin/nubols-desktop', 'deb', extended)]
            tested[0]['checks'].append('deb-clean-install')
            if transitions:
                predecessor = manifest.get('upgrade_fixture')
                if not predecessor or predecessor['kind'] != 'bootstrap-predecessor':
                    raise ValueError('Build a pinned bootstrap predecessor before transition qualification')
                previous = candidate / predecessor['file']
                if not previous.is_file() or checksum(previous) != predecessor['sha256']:
                    raise ValueError('Predecessor package checksum mismatch')
                guest.copy(previous, '/home/tester/predecessor.deb')
                identity = guest.ssh('dpkg-deb -f /home/tester/candidate.deb Package')
                current_version = guest.ssh('dpkg-deb -f /home/tester/candidate.deb Version')
                before_config = guest.ssh('sha256sum /home/tester/ReleaseWorkspace-deb/.nubols/config.json').split()[0]
                for label, package, version in (
                    ('bootstrap-initialization', 'predecessor.deb', predecessor['version']),
                    ('upgrade', 'candidate.deb', current_version),
                    ('rollback', 'predecessor.deb', predecessor['version']),
                    ('restore-candidate', 'candidate.deb', current_version)):
                    print('Testing package transition: ' + label, flush=True)
                    log = guest.ssh('sudo DEBIAN_FRONTEND=noninteractive apt-get install -y --allow-downgrades /home/tester/' + package)
                    (output / (target + '-' + session + '-' + label + '.log')).write_text(log)
                    installed = guest.ssh('dpkg-query -W ' + shlex.quote(identity)).split()[-1]
                    if installed != version:
                        raise ValueError('Package transition installed an unexpected version')
                    result = exercise('/usr/bin/nubols-desktop', 'deb', resume=True)
                    after_config = guest.ssh('sha256sum /home/tester/ReleaseWorkspace-deb/.nubols/config.json').split()[0]
                    if after_config != before_config:
                        raise ValueError('Package transition changed user configuration')
                    result['transition'] = label
                    result['predecessor'] = predecessor
                    if label in ('upgrade', 'rollback'):
                        result['checks'].append(label)
                    tested.append(result)
            if formats:
                selected = {}
                for variant, pattern in (('appimage', '*.AppImage'), ('portable', '*portable*.tar.gz')):
                    matches = list(artifact.glob(pattern))
                    if len(matches) != 1 or checksum(matches[0]) != manifest['files'][matches[0].name]:
                        raise ValueError('Desktop package checksum mismatch: ' + variant)
                    selected[variant] = matches[0]
                guest.copy(selected['appimage'], '/home/tester/candidate.AppImage')
                guest.copy(selected['portable'], '/home/tester/portable.tar.gz')
                guest.ssh('mkdir /home/tester/portable; tar -xzf /home/tester/portable.tar.gz --no-same-owner -C /home/tester/portable')
                print('Testing portable runtime ownership beside an installed Desktop', flush=True)
                tested.append(exercise('/home/tester/portable/Nubols-portable/Nubols', 'portable-installed'))
                identity = guest.ssh('dpkg-deb -f /home/tester/candidate.deb Package')
                guest.ssh('sudo apt-get remove -y ' + shlex.quote(identity))
                guest.ssh('chmod +x /home/tester/candidate.AppImage; sudo modprobe fuse')
                print('Launching the unchanged AppImage through FUSE', flush=True)
                tested.append(exercise('/home/tester/candidate.AppImage', 'appimage', extended))
                tested[-1]['checks'].append('appimage-launch')
                guest.ssh('mkdir /home/tester/extracted; cd /home/tester/extracted; /home/tester/candidate.AppImage --appimage-extract >/dev/null')
                tested.append(exercise('/home/tester/extracted/squashfs-root/AppRun', 'appimage-extracted', extended))
                tested[-1]['checks'].append('appimage-extracted-launch')
                tested.append(exercise('/home/tester/portable/Nubols-portable/Nubols', 'portable', extended))
                tested[-1]['checks'].append('portable-launch')
            result = {'checks': sorted({name for item in tested for name in item['checks']}),
                      'kernel': tested[0]['kernel'], 'packages': tested}
            result.update(target=target, session=session, image_sha256=spec['sha256'],
                          desktop_files=manifest['files'], status='desktop-probe-only')
            (output / (target + '-probe.json')).write_text(json.dumps(result, indent=2) + '\n')
            return result
        finally:
            exception = sys.exc_info()[0]
            if guest and exception and issubclass(exception, (KeyboardInterrupt, SystemExit)):
                # Cancellation must destroy compute before collecting optional
                # diagnostics; the parent/CI runner has a bounded shutdown grace.
                guest.close()
                guest = None
            if guest:
                try:
                    guest.qmp({'execute': 'screendump', 'arguments': {'filename': '/work/desktop.ppm'}})
                    for name in ('desktop', 'desktop-before-close'):
                        if (work / (name + '.ppm')).exists():
                            png_screenshot(work / (name + '.ppm'), output / (target + '-' + session + '-' + name + '.png'))
                except (OSError, RuntimeError, ValueError):
                    pass
                # Retrieve fixture diagnostics before destroying the guest. Never
                # retain its SSH key, runtime environment or user credentials.
                for name in ('desktop.log', 'accessible.json', 'model-prompts.json', 'weston.log', 'weston-launch.log'):
                    try:
                        data = guest.ssh('cat /home/tester/' + shlex.quote(name), timeout=10)
                        (output / (target + '-' + session + '-' + name)).write_text(data + '\n')
                    except (RuntimeError, subprocess.TimeoutExpired):
                        pass
                guest.close()
            if (work / 'serial.log').exists():
                (output / (target + '-serial.log')).write_bytes((work / 'serial.log').read_bytes())


def main():
    def terminated(_signal, _frame):
        raise KeyboardInterrupt('Desktop VM test terminated')
    signal.signal(signal.SIGTERM, terminated)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--agent-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cache', type=Path, default=Path.home() / '.cache/nubols-release-vm-images')
    parser.add_argument('--image', default='nubols-compat-vm:dev')
    parser.add_argument('--target', default='ubuntu-22.04', choices=('ubuntu-22.04', 'ubuntu-24.04'))
    parser.add_argument('--session', default='x11', choices=('x11', 'wayland'))
    parser.add_argument('--probe', action='store_true')
    parser.add_argument('--extended', action='store_true', help='Also exercise a real UI chat against a local model fixture')
    parser.add_argument('--formats', action='store_true', help='Launch unchanged AppImage, extracted AppImage and portable packages too')
    parser.add_argument('--native', action='store_true', help='Exercise the file picker, image clipboard and external URL handler (requires --extended)')
    parser.add_argument('--transitions', action='store_true', help='Test compiled predecessor upgrade and rollback (requires --extended)')
    args = parser.parse_args()
    if (args.native or args.transitions) and not args.extended:
        parser.error('--native and --transitions require --extended')
    output = args.output.resolve()
    root = Path(__file__).resolve().parents[2]
    for protected in (root, args.agent_source.resolve(), args.candidate.resolve()):
        if output == protected or protected in output.parents:
            parser.error('VM evidence must stay outside source repositories and the package directory')
    output.mkdir(parents=True, mode=0o700, exist_ok=False)
    matrix = json.loads((args.agent_source / 'tests/compatibility/matrix.json').read_text())
    candidate = args.candidate.resolve()
    if args.probe:
        result = probe(candidate, args.agent_source.resolve(), matrix['vms'][args.target],
                       args.target, args.session, args.image, output, args.cache.resolve(),
                       args.extended, args.formats, args.native, args.transitions)
    else:
        sys.path.insert(0, str(root / 'scripts'))
        from linux_release import DESKTOP_CHECKS
        manifest = json.loads((candidate / 'manifest.json').read_text())
        manifest_sha = checksum(candidate / 'manifest.json')
        if manifest['dirty'] or not manifest.get('upgrade_fixture'):
            raise ValueError('Full qualification requires a clean build and compiled predecessor fixture')
        results = []
        for target, spec in matrix['vms'].items():
            for session in ('x11', 'wayland'):
                cell = output / (target + '-' + session)
                cell.mkdir(mode=0o700)
                tested = probe(candidate, args.agent_source.resolve(), spec, target, session,
                               args.image, cell, args.cache.resolve(), extended=True,
                               formats=True, native=True, transitions=True)
                if (not DESKTOP_CHECKS <= set(tested['checks']) or tested['desktop_files'] != manifest['files']
                        or tested['image_sha256'] != spec['sha256']
                        or tested['target'] != target or tested['session'] != session):
                    raise ValueError('Desktop behavior qualification is incomplete')
                validate_format_behavior(tested)
                tested['status'] = 'passed'
                results.append(tested)
                (output / 'progress.json').write_text(json.dumps({'status': 'incomplete', 'results': results}, indent=2) + '\n')
        if checksum(candidate / 'manifest.json') != manifest_sha:
            raise ValueError('Desktop manifest changed during VM qualification')
        for name, expected in manifest['files'].items():
            if checksum(candidate / 'artifact' / name) != expected:
                raise ValueError('Desktop artifact changed during VM qualification')
        result = {'schema': 1, 'status': 'qualified', 'desktop_files': manifest['files'],
                  'desktop_revision': manifest['desktop_revision'], 'ui': manifest['ui'],
                  'upgrade_fixture': manifest['upgrade_fixture'], 'results': results}
        (output / 'qualification.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
