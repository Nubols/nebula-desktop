#!/usr/bin/env python3
"""Check .deb dependency resolution in clean userlands; this is not a GUI test."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

IMAGES = {
    'ubuntu-22.04': 'ubuntu:22.04@sha256:0a9887931b0e38af2e3487ed39e29436b0535c4f3f52e57745baaf79d1898956',
    'ubuntu-24.04': 'ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--candidate', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True, help='New evidence directory outside the repository')
    args = parser.parse_args()
    output = args.output.resolve()
    root = Path(__file__).resolve().parents[2]
    if output == root or root in output.parents:
        parser.error('Evidence must be outside the repository')
    artifact = args.candidate.resolve() / 'artifact'
    manifest = json.loads((args.candidate / 'manifest.json').read_text())
    debs = list(artifact.glob('*.deb'))
    assert len(debs) == 1
    deb = debs[0]
    digest = hashlib.sha256(deb.read_bytes()).hexdigest()
    assert manifest['files'][deb.name] == digest
    output.mkdir(parents=True, exist_ok=False)
    results = []
    with tempfile.TemporaryDirectory(prefix='nubols-desktop-install-') as directory:
        context = Path(directory)
        shutil.copy2(deb, context / 'candidate.deb')
        for name, image in IMAGES.items():
            # No build SDK, Xvfb or extra libraries may mask missing dependencies.
            dockerfile = f'''FROM {image}
COPY candidate.deb /tmp/candidate.deb
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y && \\
    apt-get install -y --no-install-recommends /tmp/candidate.deb && \\
    ldd /usr/bin/nubols-desktop > /tmp/desktop-libraries && \\
    ! grep -q 'not found' /tmp/desktop-libraries
RUN useradd --create-home nubols-test
USER nubols-test
ENV HOME=/home/nubols-test
RUN /usr/lib/Nubols/runtime/nubols --version
FROM scratch AS evidence
COPY --from=0 /tmp/desktop-libraries /desktop-libraries.txt
COPY --from=0 /var/lib/dpkg/status /packages.txt
'''
            (context / 'Dockerfile').write_text(dockerfile)
            target = output / name
            with (output / (name + '.log')).open('w') as log:
                subprocess.run(['docker', 'build', '--progress', 'plain', '--output',
                                'type=local,dest=' + str(target), str(context)],
                               stdout=log, stderr=subprocess.STDOUT, check=True)
            results.append({'target': name, 'image': image, 'package_sha256': digest,
                            'dependency_install': 'pass', 'desktop_libraries': 'resolved',
                            'agent_executes_as_user': True, 'gui': 'not-tested'})
            print(name + ': package dependency checks passed', flush=True)
    (output / 'results.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
