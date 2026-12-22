"""State 004 deployment capacity for the verified image set on a Linux Docker host."""
import json
import os
from pathlib import Path
import re
import subprocess

from runtime_storage import GIB, check_space

MIB = GIB // 1024
# Covers Docker metadata, ten new rotating container logs and short-lived writes.
MARGIN = 384 * MIB
# Current vulnerability + Java caches unpack to 3.33 GiB. Allow download,
# extraction and scan scratch, with a further 4 GiB left for the host.
CACHE = 6 * GIB
MEMORY_FLOOR = 4 * GIB
SHM = Path('/dev/shm')


def output(*args):
    return subprocess.check_output(args, text=True, timeout=90).strip()


def cached_chains():
    ids = sorted(set(output('docker', 'image', 'ls', '-aq', '--no-trunc').split()))
    chains = set()
    for i in range(0, len(ids), 100):
        lines = output('docker', 'image', 'inspect', '--format', '{{json .RootFS.Layers}}', *ids[i:i+100])
        for line in lines.splitlines():
            layers = tuple(json.loads(line) or [])
            chains.update(layers[:n] for n in range(1, len(layers) + 1))
    return chains


def estimate(images, cached, block_size):
    # overlay2 shares an unpacked layer only when its entire parent chain matches.
    # The host pulls the scanner, then one service at a time. Budget all compressed
    # bytes for the largest single pull in addition to the final expanded layers.
    seen = set(cached)
    expanded = files = packed_peak = reused = 0
    for layers in images.values():
        if not isinstance(layers, list) or not layers:
            raise ValueError('missing layer measurements')
        chain = ()
        packed = 0
        for layer in layers:
            if (not re.fullmatch(r'sha256:[0-9a-f]{64}', layer['diff_id'])
                    or any(type(layer[k]) is not int or layer[k] < 0 for k in ('packed', 'expanded', 'files'))
                    or not layer['packed'] or not layer['expanded']):
                raise ValueError('invalid layer measurements')
            chain += (layer['diff_id'],)
            if chain in cached:
                reused += 1
                continue
            packed += layer['packed']
            if chain in seen:
                continue
            seen.add(chain)
            expanded += layer['expanded']
            files += layer['files']
        packed_peak = max(packed_peak, packed)
    # Include a full block per entry to cover small files, directories and rounding.
    incoming = expanded + files * block_size + packed_peak + MARGIN
    return dict(expanded=expanded, entries=files, cached_entries=reused,
                peak_download=packed_peak, block_size=block_size, margin=MARGIN, incoming=incoming)


def check(record, measurements, scanner, work, reports):
    if (record['state'] != '004-containerized-compose-runtime' or record['target'] != 'demo.traderx.finos.org'
            or measurements['snapshot'] != record['snapshot']):
        raise ValueError('capacity evidence is for a different snapshot or target')
    refs = {r['image'] for r in record['runtime_images'].values()}
    if not refs or set(measurements['images']) != refs | {scanner}:
        raise ValueError('capacity evidence must cover every pinned image and scanner')
    if output('docker', 'info', '--format', '{{.Driver}}') != 'overlay2':
        raise ValueError('measured capacity requires Docker overlay2')
    root = output('docker', 'info', '--format', '{{.DockerRootDir}}')
    # DockerRootDir can be inaccessible to ec2-user. statvfs on its mount
    # point gives the same filesystem counters without traversing private data.
    mount = output('findmnt', '-n', '-o', 'TARGET', '-T', root)
    if not mount or not os.path.isabs(mount):
        raise ValueError('cannot determine Docker filesystem')
    paths = [work, mount, reports.parent]
    fs = os.statvfs(mount)
    budget = estimate(measurements['images'], cached_chains(), max(4096, fs.f_frsize))
    free = min(os.statvfs(p).f_bavail * os.statvfs(p).f_frsize for p in paths)
    print('[capacity] ' + json.dumps(dict(budget, free=free, reserve=5*GIB)), flush=True)
    cache_root = cache_location(paths, reports, budget['incoming'])
    check_space(paths, incoming_bytes=budget['incoming'])
    if fs.f_files and fs.f_favail - budget['entries'] < .05 * fs.f_files:
        raise ValueError('insufficient free Docker inodes after image expansion')
    return paths, cache_root


def cache_location(paths, reports, incoming):
    # Prefer ordinary disk when possible. Only use an existing tmpfs with
    # sufficient headroom, never create a mount or change memory settings.
    try:
        check_space(paths, incoming_bytes=incoming + CACHE)
        return reports.parent
    except ValueError:
        pass
    if output('findmnt', '-n', '-o', 'FSTYPE', '-T', str(SHM)) != 'tmpfs':
        raise ValueError('no suitable tmpfs for scanner cache')
    fs = os.statvfs(SHM)
    available = int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
                         if line.startswith('MemAvailable:'))) * 1024
    free = fs.f_bavail * fs.f_frsize
    print(f'[capacity] tmpfs free={free} available RAM={available} cache budget={CACHE}', flush=True)
    if free < CACHE or available < CACHE + MEMORY_FLOOR:
        raise ValueError('insufficient space or available memory for temporary scanner cache')
    return SHM


if __name__ == '__main__':
    # Standalone read-only preview. All checks run again under the deployment lock.
    base = Path(__file__).resolve().parent
    record = json.loads((base / 'verified-deployment.json').read_text())
    scanner = json.loads((base / 'dependency-version-targets.json').read_text())['security']['runtimeImageScanner']['image']
    check(record, json.loads((base / 'layers.json').read_text()), scanner, Path.home() / 'traderx', base / 'reports')
    print('[ok] capacity preview passed, no images pulled')
