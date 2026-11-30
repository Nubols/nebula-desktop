"""Fetch pinned release scanners without installing them into the host system."""
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request


def scanners(manifest_path, cache):
    pins = json.loads(Path(manifest_path).read_text())
    if pins['schema'] != 1 or pins['platform'] != 'linux-x86_64':
        raise ValueError('Unsupported scanner platform')
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    result = {}
    for name, tool in pins['tools'].items():
        archive = cache / (tool['archive_sha256'] + '.tar.gz')
        if not archive.exists():
            with urllib.request.urlopen(tool['url'], timeout=60) as response:
                data = response.read()
            if hashlib.sha256(data).hexdigest() != tool['archive_sha256']:
                raise ValueError('Scanner archive checksum mismatch: ' + name)
            temporary = archive.with_suffix('.tmp')
            temporary.write_bytes(data)
            temporary.replace(archive)
        data = archive.read_bytes()
        if hashlib.sha256(data).hexdigest() != tool['archive_sha256']:
            raise ValueError('Corrupt scanner cache: ' + name)
        # Read only the pinned executable member; never extract arbitrary paths.
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as tar:
            member = tar.getmember(tool['member'])
            if not member.isfile():
                raise ValueError('Scanner executable is not a regular file')
            executable = tar.extractfile(member).read()
        target = cache / (name + '-' + tool['version'])
        if target.exists() and target.read_bytes() != executable:
            raise ValueError('Cached scanner binary changed: ' + name)
        if not target.exists():
            target.write_bytes(executable)
        target.chmod(0o755)
        result[name] = target
    return result
