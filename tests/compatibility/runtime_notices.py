"""Preserve qualified Agent notices without trusting archive extraction paths."""
import hashlib
from pathlib import Path, PurePosixPath
import tarfile


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def extract_notices(archive, expected_sha, destination):
    if sha(archive) != expected_sha:
        raise ValueError('Agent archive checksum differs from qualification')
    selected = {}
    with tarfile.open(archive, 'r:gz') as source:
        for member in source:
            path = PurePosixPath(member.name)
            if path.is_absolute() or '..' in path.parts:
                raise ValueError('Unsafe Agent archive path')
            name = str(path)
            if name not in ('LICENSE', 'THIRD_PARTY_NOTICES.md') and not name.startswith('licenses/'):
                continue
            if member.isdir():
                continue
            if not member.isfile() or name in selected or not 0 < member.size <= 2 * 1024 * 1024:
                raise ValueError('Unsafe or duplicate Agent notice')
            if len(selected) >= 128 or sum(map(len, selected.values())) + member.size > 16 * 1024 * 1024:
                raise ValueError('Agent notices exceed size limit')
            selected[name] = source.extractfile(member).read()
    if not {'LICENSE', 'THIRD_PARTY_NOTICES.md'} <= selected.keys() or not any(n.startswith('licenses/') for n in selected):
        raise ValueError('Agent archive is missing required notices')
    if sum(map(len, selected.values())) > 16 * 1024 * 1024:
        raise ValueError('Agent notices exceed size limit')
    for name, data in selected.items():
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(0o644)
    return {name: hashlib.sha256(data).hexdigest() for name, data in sorted(selected.items())}


def verify_notices(directory, expected):
    actual = {str(p.relative_to(directory)): sha(p) for p in directory.rglob('*') if p.is_file()}
    if actual != expected:
        raise ValueError('Bundled Agent notices are missing or changed')
