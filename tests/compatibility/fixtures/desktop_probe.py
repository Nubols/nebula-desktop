#!/usr/bin/env python3
"""Run inside a disposable VM's real X11 session, never against a user home."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import threading
import time
import urllib.error
import urllib.request


def wait(predicate, label, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            value = predicate()
            if value:
                return value
        except (OSError, urllib.error.URLError):
            pass
        time.sleep(.2)
    raise AssertionError('Timed out: ' + label)


def children(pid):
    processes = {}
    for path in Path('/proc').glob('[0-9]*/status'):
        try:
            info = dict(line.split(':', 1) for line in path.read_text().splitlines() if ':' in line)
            processes[int(path.parent.name)] = (int(info['PPid']), info['Name'].strip(), path.parent)
        except (OSError, ValueError, KeyError):
            pass
    descendants = {pid}
    for _ in range(12):
        additional = {child for child, (parent, _name, _path) in processes.items() if parent in descendants}
        if additional <= descendants:
            break
        descendants |= additional
    runtimes = []
    for child, (_parent, name, path) in processes.items():
        if child not in descendants or name != 'nubols':
            continue
        try:
            # Startup also invokes a short-lived nubols --version probe.
            # Only the owned HTTP service has the runtime token and port.
            if b'--serve' in (path / 'cmdline').read_bytes().split(b'\0'):
                runtimes.append(path)
        except OSError:
            pass
    return runtimes


def nodes(root=None):
    import pyatspi
    found = []
    def visit(node, depth=0):
        if depth > 24 or len(found) > 1500:
            return
        try:
            found.append(node)
            for index in range(node.childCount):
                visit(node.getChildAtIndex(index), depth + 1)
        except Exception:
            pass
    visit(root if root is not None else pyatspi.Registry.getDesktop(0))
    return found


def find(name):
    for node in nodes():
        try:
            if node.name == name:
                return node
        except Exception:
            pass
    return None


def activate(node):
    action = node.queryAction()
    assert action.nActions and action.doAction(0), 'Accessible control did not activate'


def text_visible(value):
    for node in nodes():
        try:
            if value in node.name:
                return True
            text = node.queryText()
            if value in text.getText(0, text.characterCount):
                return True
        except Exception:
            pass
    return False


def key(*codes):
    assert args.input_url and args.input_token, 'Virtual keyboard fixture is required'
    request = urllib.request.Request(args.input_url, data=json.dumps(codes).encode(),
                                     headers={'Authorization': 'Bearer ' + args.input_token})
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 204
    time.sleep(.065)


def type_text(value):
    punctuation = {' ': ('spc',), '\n': ('ret',), '-': ('minus',), '_': ('shift', 'minus'),
                   '/': ('slash',), '.': ('dot',), '>': ('shift', 'dot'),
                   ':': ('shift', 'semicolon'), '=': ('equal',)}
    for character in value:
        if character in punctuation:
            key(*punctuation[character])
        elif character.isascii() and character.isalnum():
            key(*(('shift', character.lower()) if character.isupper() else (character,)))
        else:
            raise ValueError('Unsupported fixture keyboard character: ' + repr(character))


class ModelFixture(BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *_args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps({'object': 'list', 'data': [
            {'id': 'fixture-only', 'object': 'model', 'owned_by': 'fixture'}]}).encode())

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        self.requests.append(data)
        self.send_response(200)
        streaming = data.get('stream', False)
        self.send_header('Content-Type', 'text/event-stream' if streaming else 'application/json')
        self.end_headers()
        if streaming:
            for delta, finish in (({'role': 'assistant', 'content': 'Nubols release fixture reply. [Open release fixture](https://nubols-release.invalid/fixture)'}, None), ({}, 'stop')):
                value = {'id': 'fixture-turn', 'object': 'chat.completion.chunk',
                         'choices': [{'index': 0, 'delta': delta, 'finish_reason': finish}]}
                self.wfile.write(('data: ' + json.dumps(value) + '\n\n').encode())
                self.wfile.flush()
            self.wfile.write(b'data: [DONE]\n\n')
        else:
            self.wfile.write(json.dumps({'id': 'fixture-turn', 'object': 'chat.completion',
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': 'Nubols release fixture reply'},
                             'finish_reason': 'stop'}]}).encode())


parser = argparse.ArgumentParser()
parser.add_argument('--extended', action='store_true')
parser.add_argument('--native', action='store_true')
parser.add_argument('--resume', action='store_true', help='Verify existing state after a package transition')
parser.add_argument('--application', default='/usr/bin/nebula-desktop')
parser.add_argument('--variant', default='deb')
parser.add_argument('--runtime-sha256')
parser.add_argument('--input-url')
parser.add_argument('--input-token')
args = parser.parse_args()
home = Path('/home/tester')
if Path.home() != home or os.getuid() == 0:
    raise RuntimeError('This fixture must run as the disposable tester user')
environment = {**os.environ, **json.loads((home / 'gui-env.json').read_text()),
               'NO_AT_BRIDGE': '0'}
environment.setdefault('GDK_BACKEND', 'x11')
os.environ.update(environment)
if not args.variant.replace('-', '').isalnum():
    raise ValueError('Invalid fixture variant')
environment['XDG_CONFIG_HOME'] = str(home / ('config-' + args.variant))
environment['XDG_DATA_HOME'] = str(home / ('data-' + args.variant))
os.environ.update(environment)
workspace = home / ('ReleaseWorkspace-' + args.variant)
state = workspace / '.nubols'
state.mkdir(parents=True, exist_ok=args.resume)
model = ThreadingHTTPServer(('127.0.0.1', 0), ModelFixture)
threading.Thread(target=model.serve_forever, daemon=True).start()
if not args.resume:
    (state / 'config.json').write_text(json.dumps({
        'provider': 'openai', 'protocol': 'chat_completions', 'model': 'fixture-only', 'api_key': 'fixture-only',
        'url': 'http://127.0.0.1:' + str(model.server_port) + '/v1/chat/completions', 'auto_summarize': False}))
else:
    assert (state / 'config.json').is_file(), 'Transition lost runtime configuration'
environment['NUBOLS_DESKTOP_WORKSPACE'] = str(workspace)
with (home / 'desktop.log').open('w') as log:
    application = subprocess.Popen([args.application], env=environment, stdout=log, stderr=log)
    try:
        def owned_runtime():
            runtime = next(iter(children(application.pid)), None)
            if runtime is not None:
                return runtime
            status = application.poll()
            if status is not None:
                log.flush()
                diagnostic = (home / 'desktop.log').read_text(errors='replace')[-4096:]
                raise RuntimeError(f'Desktop exited before starting its Agent (status {status}):\n{diagnostic}')
            return None
        runtime = wait(owned_runtime, 'owned Agent process')
        runtime_path = (runtime / 'exe').resolve()
        if args.variant.startswith('portable'):
            assert runtime_path == Path(args.application).resolve().parent / 'runtime/nubols', 'Portable Desktop used another installation runtime'
        if args.runtime_sha256:
            import hashlib
            assert hashlib.sha256((runtime / 'exe').read_bytes()).hexdigest() == args.runtime_sha256
        values = dict(part.split(b'=', 1) for part in (runtime / 'environ').read_bytes().split(b'\0') if b'=' in part)
        token = values[b'NUBOLS_HTTP_TOKEN'].decode()
        port = values[b'NUBOLS_HTTP_PORT'].decode()
        def request(bearer, path='/chats'):
            req = urllib.request.Request('http://127.0.0.1:' + port + path,
                                         headers={'Authorization': 'Bearer ' + bearer})
            with urllib.request.urlopen(req, timeout=2) as response:
                return json.load(response)
        wait(lambda: request(token), 'authenticated runtime readiness')
        try:
            request('wrong-fixture-token')
            raise AssertionError('Runtime accepted a wrong token')
        except urllib.error.HTTPError as error:
            assert error.code in (401, 403)
        checks = ['desktop-window', 'onboarding', 'runtime-authentication']
        if args.resume:
            wait(lambda: find('New Session'), 'rendered workspace with retained profile')
            assert find('Skip setup') is None, 'Transition lost onboarding preferences'
            chats = request(token)['chats']
            assert chats, 'Package transition lost saved conversations'
            from urllib.parse import quote
            assert any('Nubols release fixture reply' in json.dumps(
                request(token, '/chat/' + quote(chat['name'], safe=''))) for chat in chats)
            assert (workspace / 'terminal-probe.txt').read_text() == 'nubols-terminal'
            checks.append('reopen-preserves-state')
        else:
            skip = wait(lambda: find('Skip setup'), 'rendered WebKit onboarding')
            activate(skip)
            wait(lambda: find('Skip setup') is None, 'onboarding completion')
        if args.extended:
            def editor():
                # WebKitGTK versions expose HTML textareas with different
                # AT-SPI roles (entry vs embedded). Their placeholder is stable.
                named = find('Start a new session...') or find('Send a message…')
                if named is not None:
                    return named
                for node in nodes():
                    try:
                        import pyatspi
                        if node.getRoleName() in ('text', 'entry') and node.getState().contains(pyatspi.STATE_EDITABLE):
                            return node
                    except Exception:
                        pass
                return None
            entry = wait(editor, 'chat text entry')
            entry.queryComponent().grabFocus()
            type_text('Nubols release fixture prompt')
            def composed_prompt():
                try:
                    text = entry.queryText()
                    return text.getText(0, text.characterCount) == 'Nubols release fixture prompt'
                except Exception:
                    return False
            wait(composed_prompt, 'all virtual keyboard events reflected in the chat input')
            send = wait(lambda: find('Send message'), 'chat send control')
            activate(send)
            wait(lambda: text_visible('Nubols release fixture reply'), 'streamed chat reply')
            prompts = [message for item in ModelFixture.requests for message in item.get('messages', [])
                       if message.get('role') == 'user']
            (home / 'model-prompts.json').write_text(json.dumps(prompts, indent=2))
            assert any('Nubols release fixture prompt' in json.dumps(item) for item in prompts), prompts
            checks.append('ui-chat')
            if args.native:
                picked = home / 'release-file.txt'
                picked.write_text('Native picker fixture\n')
                activate(wait(lambda: find('Attach a file'), 'native attachment control'))
                chooser = wait(lambda: find('Select files for Nubols'), 'native file chooser')
                import pyatspi
                wait(lambda: chooser.getState().contains(pyatspi.STATE_ACTIVE), 'focused native file chooser')
                key('ctrl', 'l')
                def location_entry():
                    for node in nodes(chooser):
                        try:
                            state = node.getState()
                            if state.contains(pyatspi.STATE_EDITABLE) and state.contains(pyatspi.STATE_FOCUSED):
                                return node
                        except Exception:
                            pass
                    return None
                location = wait(location_entry, 'native chooser location field')
                type_text(str(picked))
                wait(lambda: location.queryText().getText(0, -1) == str(picked), 'complete native file path')
                key('tab')
                def open_control():
                    for button in nodes(chooser):
                        state = button.getState()
                        if (button.name == 'Open' and state.contains(pyatspi.STATE_SENSITIVE)
                                and state.contains(pyatspi.STATE_SHOWING)):
                            return button
                    return None
                button = wait(open_control, 'native chooser ready to open the selected path')
                # Wayland does not guarantee keyboard focus after AT-SPI grabFocus.
                # Invoke this chooser's Open action and verify the returned file.
                activate(button)
                wait(lambda: find('Select files for Nubols') is None, 'native chooser confirmed selection')
                wait(lambda: find('Remove release-file.txt'), 'selected native attachment')
                checks.append('native-file-picker')
                activate(find('Remove release-file.txt'))

                # A real GTK owner acquires the Wayland clipboard from a real
                # virtual keyboard event. It remains alive while Desktop reads it.
                owner_script = home / 'clipboard-owner.py'
                owner_script.write_text("""import gi, pathlib
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk, GdkPixbuf
window = Gtk.Window(title='Release clipboard fixture')
button = Gtk.Button(label='Copy release fixture image')
def copy(_button):
    image = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 8, 8)
    image.fill(0x6688aaff)
    Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_image(image)
    pathlib.Path('/home/tester/clipboard-ready').write_text('ready')
    window.hide()
button.connect('clicked', copy)
window.add(button)
window.show_all()
button.grab_focus()
Gtk.main()
""")
                clipboard_owner = subprocess.Popen(['python3', str(owner_script)], env=environment,
                                                   stdout=log, stderr=log)
                try:
                    wait(lambda: find('Copy release fixture image'), 'GTK clipboard owner')
                    key('ret')
                    wait(lambda: (home / 'clipboard-ready').exists(), 'native image clipboard ownership')
                    # GTK's source window is a separate application. Hiding it
                    # does not grant the destination Wayland keyboard focus.
                    key('alt', 'tab')
                    def desktop_active():
                        return any(node.name == 'Nubols' and node.getRoleName() == 'frame' and
                                   node.getState().contains(pyatspi.STATE_ACTIVE) for node in nodes())
                    wait(desktop_active, 'Desktop keyboard focus after copying from another application')
                    entry = wait(editor, 'chat input for image paste')
                    entry.queryComponent().grabFocus()
                    type_text('pastefocus')
                    wait(lambda: entry.queryText().getText(0, -1) == 'pastefocus', 'keyboard typing reaches the paste destination')
                    key('ctrl', 'a')
                    key('backspace')
                    wait(lambda: entry.queryText().getText(0, -1) == '', 'paste destination cleared')
                    key('ctrl', 'v')
                    wait(lambda: text_visible('[Image 1]'), 'clipboard image pasted into chat')
                    def image_uploaded():
                        folder = workspace / 'attachments'
                        if not folder.is_dir():
                            return False
                        for path in folder.iterdir():
                            if path.is_file():
                                with path.open('rb') as image:
                                    if image.read(8) == b'\x89PNG\r\n\x1a\n':
                                        return True
                        return False
                    wait(image_uploaded, 'pasted image persisted through the authenticated Runtime API')
                    checks.append('clipboard-image')
                finally:
                    clipboard_owner.terminate()
                    clipboard_owner.wait(timeout=5)

                applications = Path(environment['XDG_DATA_HOME']) / 'applications'
                applications.mkdir(parents=True, exist_ok=True)
                capture = home / 'capture-link.py'
                capture.write_text("import pathlib,sys; pathlib.Path('/home/tester/opened-url').write_text(sys.argv[1])\n")
                (applications / 'nubols-release-fixture.desktop').write_text(
                    '[Desktop Entry]\nType=Application\nName=Release link handler\n'
                    'Exec=python3 /home/tester/capture-link.py %u\n'
                    'MimeType=x-scheme-handler/https;\nNoDisplay=true\n')
                subprocess.run(['xdg-mime', 'default', 'nubols-release-fixture.desktop',
                                'x-scheme-handler/https'], env=environment, check=True)
                activate(wait(lambda: find('Open release fixture'), 'external Markdown link'))
                wait(lambda: (home / 'opened-url').is_file(), 'native external link handler')
                assert (home / 'opened-url').read_text() == 'https://nubols-release.invalid/fixture'
                checks.append('external-link')
            opener = find('Open workspace tools')
            if opener is not None:
                activate(opener)
            activate(wait(lambda: find('Terminal'), 'workspace terminal tab'))
            terminal = wait(lambda: find('Terminal input'), 'native PTY text input')
            terminal.queryComponent().grabFocus()
            marker = workspace / 'terminal-probe.txt'
            command = 'printf nubols-terminal > ' + str(marker) + '\n'
            type_text(command)
            wait(lambda: marker.is_file() and marker.read_text() == 'nubols-terminal', 'command through native PTY')
            checks.append('terminal-pty')
            retained = request(token)['chats']
            assert retained, 'Completed UI conversation was not saved'
            retained_name = retained[0]['name']
        accessible = []
        for node in nodes():
            try:
                if node.name:
                    accessible.append({'name': node.name, 'role': node.getRoleName()})
            except Exception:
                pass
        (home / 'accessible.json').write_text(json.dumps(accessible, indent=2))
        close = find('Close window')
        if close is not None:
            action = close.queryAction()
            assert action.nActions and action.doAction(0), 'Native close button did not activate'
        else:
            assert environment['GDK_BACKEND'] == 'x11', 'Wayland requires the native close control'
            windows = subprocess.check_output(['wmctrl', '-l'], env=environment, text=True)
            window = next(line.split()[0] for line in windows.splitlines() if 'Nubols' in line)
            subprocess.run(['wmctrl', '-ic', window], env=environment, check=True)
        application.wait(timeout=15)
        wait(lambda: not runtime.exists(), 'owned runtime cleanup', seconds=15)
        assert (state / 'config.json').exists()
        checks.extend(['close-stops-owned-runtime', 'files-preserved'])
        if args.extended:
            application = subprocess.Popen([args.application], env=environment, stdout=log, stderr=log)
            reopened = wait(lambda: next(iter(children(application.pid)), None), 'reopened owned runtime')
            assert reopened != runtime, 'Reopen reused a terminated runtime process'
            values = dict(part.split(b'=', 1) for part in (reopened / 'environ').read_bytes().split(b'\0') if b'=' in part)
            token, port = values[b'NUBOLS_HTTP_TOKEN'].decode(), values[b'NUBOLS_HTTP_PORT'].decode()
            wait(lambda: request(token), 'reopened authenticated runtime readiness')
            from urllib.parse import quote
            retained_history = request(token, '/chat/' + quote(retained_name, safe=''))
            assert 'Nubols release fixture reply' in json.dumps(retained_history)
            wait(lambda: find('New Session'), 'reopened rendered workspace')
            assert marker.read_text() == 'nubols-terminal'
            activate(wait(lambda: find('Close window'), 'reopened window close control'))
            application.wait(timeout=15)
            wait(lambda: not reopened.exists(), 'reopened owned runtime cleanup', seconds=15)
            checks.append('reopen-preserves-state')
        print(json.dumps({'status': 'probe-only', 'kernel': os.uname().release,
                          'runtime_path': str(runtime_path), 'checks': checks}))
    finally:
        if args.input_url:
            try:
                request = urllib.request.Request(args.input_url + '/screenshot', data=b'{}',
                    headers={'Authorization': 'Bearer ' + args.input_token})
                urllib.request.urlopen(request, timeout=5).close()
            except Exception:
                pass
        try:
            if application.poll() is not None:
                raise RuntimeError('Window already closed; keep its pre-close accessibility snapshot')
            accessible = []
            for node in nodes():
                try:
                    value = {'name': node.name, 'role': node.getRoleName()}
                    try:
                        text = node.queryText()
                        value['text'] = text.getText(0, min(text.characterCount, 1024))
                    except Exception:
                        pass
                    accessible.append(value)
                except Exception:
                    pass
            (home / 'accessible.json').write_text(json.dumps(accessible, indent=2))
        except Exception:
            pass
        if application.poll() is None:
            application.terminate()
            try:
                application.wait(timeout=5)
            except subprocess.TimeoutExpired:
                application.kill()
                application.wait()
        model.shutdown()
