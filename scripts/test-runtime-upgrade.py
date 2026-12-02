#!/usr/bin/env python3
"""Exercise retained data through old -> new -> old runtimes in an isolated home."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

previous, current = map(lambda path: str(Path(path).resolve()), sys.argv[1:3])
with tempfile.TemporaryDirectory(prefix='nubols-desktop-upgrade-') as directory:
    root = Path(directory)
    state = root / '.nubols'
    (state / 'chats').mkdir(parents=True)
    transcript = [{'role': 'user', 'content': 'Existing upgrade fixture'}]
    (state / 'chats/upgrade.json').write_text(json.dumps(transcript))
    now = int(time.time())
    (state / 'chats/upgrade.session').write_text(json.dumps({
        'display_name': 'Existing chat', 'llm_request_log': [{
            'event_id': 'upgrade-fixture', 'created_at': now, 'started_at': now,
            'status': 'success', 'purpose': 'hook', 'provider': 'codex', 'model': 'fixture',
            'billing_kind': 'subscription',
            'tokens': {'input': 12, 'output': 3, 'total': 15, 'cached': 0, 'measured': True},
            'price_estimate': {'status': 'subscription', 'amount': None},
        }],
    }))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0)); port = sock.getsockname()[1]
    configuration = {'port': port, 'http_token': 'isolated-upgrade-token', 'provider': 'openai', 'model': 'fixture', 'api_key': 'fixture-only'}
    (state / 'config.json').write_text(json.dumps(configuration))
    env = {key: value for key, value in os.environ.items() if not key.startswith('NUBOLS_')}
    env['HOME'] = directory
    base = f'http://127.0.0.1:{port}'
    def request(path):
        with urllib.request.urlopen(urllib.request.Request(base + path, headers={'Authorization': 'Bearer isolated-upgrade-token'}), timeout=3) as response:
            return json.load(response)
    for stage, binary in [('previous', previous), ('upgrade', current), ('rollback', previous)]:
        with (root / (stage + '.log')).open('w') as log:
            process = subprocess.Popen([binary, '--serve', '--workspace', directory, '--nubols-dir', str(state)], env=env, stdout=log, stderr=log)
            try:
                for attempt in range(100):
                    try: request('/health/ready'); break
                    except OSError: time.sleep(.05)
                else: raise AssertionError(f'{stage} runtime did not become ready')
                assert any(chat['name'] == 'upgrade' for chat in request('/chats')['chats'])
                if stage == 'upgrade':
                    usage = request('/usage?days=7')
                    assert usage['totals']['totalTokens'] == 15
                    assert usage['totals']['estimatedCostMicrousd'] == 0
                    assert usage['completeness']['subscriptionRequests'] == 1
                assert json.loads((state / 'chats/upgrade.json').read_text()) == transcript
                assert json.loads((state / 'config.json').read_text())['api_key'] == 'fixture-only'
            finally:
                process.terminate()
                process.wait(timeout=5)
    assert (state / 'usage').is_dir(), 'retained statistics must survive rollback'
print('PASS: old -> new -> old runtime preserves chats, settings and local statistics')
