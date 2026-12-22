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


def cached_inventory():
    ids = sorted(set(output('docker', 'image', 'ls', '-aq', '--no-trunc').split()))
    chains, resident = set(), {}
    for i in range(0, len(ids), 100):
        lines = output('docker', 'image', 'inspect', '--format', '[{{json .RootFS.Layers}},{{json .RepoDigests}}]', *ids[i:i+100])
        for line in lines.splitlines():
            diff_ids, digests = json.loads(line)
            layers = tuple(diff_ids or [])
            for ref in digests or []:
                resident[ref] = layers
            chains.update(layers[:n] for n in range(1, len(layers) + 1))
    return chains, resident


def pull_order(images, scanner):
    # Trivy starts first to refresh both databases. Pull the largest downloads
    # early, while the unexpanded images still leave room for temporary files.
    services = sorted(set(images) - {scanner},
                      key=lambda ref: (-sum(l['packed'] for l in images[ref]), ref))
    return [scanner, *services]


def estimate(images, cached, block_size, resident=None):
    # overlay2 shares an unpacked layer only when its entire parent chain matches.
    # Classic overlay2 drops compressed blobs when each pull finishes. Cover the
    # entire download for the active pull even when layers are already cached.
    # Never apply this accounting to the containerd image store.
    seen = set(cached)
    expanded = files = peak = reused = 0
    for ref, layers in images.items():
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
            packed += layer['packed']
            if chain in seen:
                reused += int(chain in cached)
                continue
            seen.add(chain)
            expanded += layer['expanded']
            files += layer['files']
        # An exact local digest with the same ordered layers needs no pull.
        # Shared layers alone do not prove the manifest is present.
        if resident and resident.get(ref) == chain:
            packed = 0
        peak = max(peak, expanded + files * block_size + packed)
    # Include a full block per entry to cover small files, directories and rounding.
    return dict(expanded=expanded, entries=files, cached_entries=reused,
                peak=peak, block_size=block_size, margin=MARGIN, incoming=peak + MARGIN)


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
    images = measurements['images']
    ordered = {ref: images[ref] for ref in pull_order(images, scanner)}
    incoming, _ = check_remaining(ordered, paths)
    cache_root = cache_location(paths, reports, incoming)
    return paths, cache_root, ordered


def check_remaining(images, paths, cache_root=None):
    fs = os.statvfs(paths[1])
    cached, resident = cached_inventory()
    budget = estimate(images, cached, max(4096, fs.f_frsize), resident)
    free = min(s.f_bavail * s.f_frsize for s in map(os.statvfs, paths))
    print('[capacity] ' + json.dumps(dict(budget, free=free, reserve=5*GIB)), flush=True)
    check_space(paths, incoming_bytes=budget['incoming'])
    if fs.f_files and fs.f_favail - budget['entries'] < .05 * fs.f_files:
        raise ValueError('insufficient free Docker inodes after image expansion')
    if cache_root == SHM:
        check_space([SHM], reserve_bytes=GIB)
        if available_memory() < MEMORY_FLOOR:
            raise ValueError('insufficient available memory for scanning')
    ref = next(iter(images))
    local = resident.get(ref) == tuple(l['diff_id'] for l in images[ref])
    return budget['incoming'], local


def available_memory():
    return int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
                    if line.startswith('MemAvailable:'))) * 1024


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
    available = available_memory()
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
