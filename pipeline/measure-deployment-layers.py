#!/usr/bin/env python3
"""Measure the exact state 004 platform layers on the runner, before SSH."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile

PLATFORM = 'linux/amd64'
STATE = '004-containerized-compose-runtime'
DIGEST = re.compile(r'sha256:[0-9a-f]{64}')
SCANNER = 'aquasec/trivy'


def fetch(url, token=None, destination=None):
    # Only anonymous registry tokens. curl drops Authorization on redirects.
    args = ['curl', '--proto', '=https', '--proto-redir', '=https', '--location',
            '--fail', '--silent', '--show-error', '--max-time', '180', '--retry', '2']
    if token:
        if not re.fullmatch(r'[a-zA-Z0-9._~+/=-]+', token):
            raise ValueError('invalid registry token')
        # Read the header from stdin so command failures never log it.
        args += ['-H', '@-', '-H',
                 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.oci.image.index.v1+json, '
                 'application/vnd.docker.distribution.manifest.v2+json, '
                 'application/vnd.docker.distribution.manifest.list.v2+json, application/octet-stream']
    if destination:
        args += ['-o', str(destination)]
    header = ('Authorization: Bearer ' + token + '\n').encode() if token else b''
    return subprocess.check_output([*args, url], input=header, timeout=600)


def manifest(reference, scanner):
    name, digest = reference.split('@')
    if reference == scanner and name.split(':')[0] == SCANNER:
        repo = SCANNER
        base = 'https://registry-1.docker.io/v2/' + repo + '/'
        auth = 'https://auth.docker.io/token?service=registry.docker.io&scope=repository:' + repo + ':pull'
    elif re.fullmatch(r'ghcr.io/finos/traderx-c0/[a-z0-9._-]+', name):
        repo = name.split('/', 1)[1]
        base = 'https://ghcr.io/v2/' + repo + '/'
        auth = 'https://ghcr.io/token?service=ghcr.io&scope=repository:' + repo + ':pull'
    else:
        raise ValueError('unexpected registry or repository')
    token = json.loads(fetch(auth))['token']

    def read_manifest(pin):
        if not DIGEST.fullmatch(pin):
            raise ValueError('expected a digest pin')
        data = fetch(base + 'manifests/' + pin, token)
        if 'sha256:' + hashlib.sha256(data).hexdigest() != pin:
            raise ValueError('registry manifest digest mismatch')
        return json.loads(data)

    data = read_manifest(digest)
    if reference == scanner and 'manifests' in data:
        child, = [i for i in data['manifests'] if i.get('platform', {}).get('os') == 'linux'
                  and i['platform'].get('architecture') == 'amd64']
        data = read_manifest(child['digest'])
    layers = data['layers']
    if not layers or any(not DIGEST.fullmatch(l['digest']) or l['size'] <= 0 or
                         not l['mediaType'].endswith(('+gzip', '.gzip')) for l in layers):
        raise ValueError('missing or unsupported image layers')
    return [(layer, base, token) for layer in layers]


def measure_file(path, descriptor):
    packed = path.stat().st_size
    with path.open('rb') as f:
        if packed != descriptor['size'] or 'sha256:' + hashlib.file_digest(f, 'sha256').hexdigest() != descriptor['digest']:
            raise ValueError('layer size or digest mismatch')
    # Stream the uncompressed tar, including padding, for Docker's exact DiffID.
    digest = hashlib.sha256()
    size = 0
    with gzip.open(path, 'rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            size += len(block)
            digest.update(block)
    with tarfile.open(path, 'r|gz') as archive:
        files = sum(1 for _ in archive)
    return {'diff_id': 'sha256:' + digest.hexdigest(), 'packed': packed, 'expanded': size, 'files': files}


def measure_layer(job):
    descriptor, base, token = job
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'layer.gz'
        fetch(base + 'blobs/' + descriptor['digest'], token, path)
        return measure_file(path, descriptor)


def measure(record, scanner):
    if record['state'] != STATE or record['target'] != 'demo.traderx.finos.org':
        raise ValueError('expected verified state 004 demo')
    records = record['runtime_images'].values()
    if not records or any(r['platform'] != PLATFORM for r in records):
        raise ValueError('expected verified linux/amd64 images')
    refs = sorted({r['image'] for r in records} | {scanner})
    with ThreadPoolExecutor(max_workers=4) as pool:
        images = dict(zip(refs, pool.map(lambda ref: manifest(ref, scanner), refs)))
        jobs = {job[0]['digest']: job for layers in images.values() for job in layers}
        sizes = dict(zip(jobs, pool.map(measure_layer, jobs.values())))
    return {'snapshot': record['snapshot'], 'images': {
        ref: [sizes[layer['digest']] for layer, _, _ in layers] for ref, layers in images.items()}}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    settings = json.loads((Path(__file__).resolve().parents[1] / 'catalog/dependency-version-targets.json').read_text())
    args.output.write_text(json.dumps(measure(json.loads(args.manifest.read_text()),
                                              settings['security']['runtimeImageScanner']['image'])) + '\n')
