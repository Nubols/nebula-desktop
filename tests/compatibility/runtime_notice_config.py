"""Add scoped Agent notices only to the isolated Linux packaging configuration."""
import json
from pathlib import Path

root = Path('src-tauri')
base = json.loads((root / 'tauri.conf.json').read_text())
path = root / 'tauri.linux.conf.json'
config = json.loads(path.read_text())
resources = {**base['bundle']['resources'], **config['bundle'].get('resources', {})}
resources['../../nubols-agent/notices/'] = 'runtime/notices/nubols-agent/'
config['bundle']['resources'] = resources
path.write_text(json.dumps(config, indent=2) + '\n')
