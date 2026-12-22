"""Read-only Linux host measurements. This file can also be streamed over SSH."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

STATE_009 = '009-order-management-matcher'
PROJECT = 'traderx-' + STATE_009
# Compose resolves the GHCR bundle's volume name before the project override.
PG_VOLUME = PROJECT + '-ghcr_postgres_state_009_data'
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


def available_memory():
    return int(next(line.split()[1] for line in Path('/proc/meminfo').read_text().splitlines()
                    if line.startswith('MemAvailable:'))) * 1024


def postgres_bytes():
    """Size only the advanced demo's existing local PostgreSQL volume."""
    ids = output('docker', 'ps', '-aq', '--filter', 'label=com.docker.compose.project=' + PROJECT,
                 '--filter', 'label=com.docker.compose.service=database')
    if ids:
        if not re.fullmatch(r'[0-9a-f]{12,64}', ids):
            raise ValueError('ambiguous project database')
        mounts = json.loads(output('docker', 'inspect', '--format', '{{json .Mounts}}', ids))
        data = [m for m in mounts if m['Destination'] == '/var/lib/postgresql/data']
        if len(data) != 1 or data[0]['Type'] != 'volume' or data[0]['Name'] != PG_VOLUME:
            raise ValueError('unexpected database volume')
    volume, = json.loads(output('docker', 'volume', 'inspect', PG_VOLUME))
    if volume['Name'] != PG_VOLUME or volume['Driver'] != 'local' or volume.get('Options'):
        raise ValueError('expected the local demo volume')
    mount = volume['Mountpoint']
    if output('sudo', '-n', 'cat', mount + '/PG_VERSION') != '16':
        raise ValueError('expected PostgreSQL 16')
    size = int(output('sudo', '-n', 'du', '-sb', mount).split()[0])
    if size <= 0:
        raise ValueError('invalid database size')
    return size


def docker_mount():
    root = output('docker', 'info', '--format', '{{.DockerRootDir}}')
    # DockerRootDir can be inaccessible to ec2-user. statvfs on its mount
    # point gives the same filesystem counters without traversing private data.
    mount = output('findmnt', '-n', '-o', 'TARGET', '-T', root)
    if not mount or not os.path.isabs(mount):
        raise ValueError('cannot determine Docker filesystem')
    return mount


def fingerprint(parts):
    return hashlib.sha256(json.dumps(parts, separators=(',', ':')).encode()).hexdigest()


def inventory():
    # Use fingerprints for offline matching. Never upload Docker inspect output,
    # database files, host paths or repository names in this artifact.
    chains, resident = cached_inventory()
    if len(chains) + len(resident) > 4096:
        raise ValueError('demo cache inventory too large')
    fs = os.statvfs(docker_mount())
    shm = os.statvfs(SHM)
    return dict(driver=output('docker', 'info', '--format', '{{.Driver}}'),
                block_size=max(4096, fs.f_frsize), free=fs.f_bavail * fs.f_frsize,
                inodes=fs.f_files, free_inodes=fs.f_favail,
                tmpfs=output('findmnt', '-n', '-o', 'FSTYPE', '-T', str(SHM)) == 'tmpfs',
                shm_free=shm.f_bavail * shm.f_frsize, available_memory=available_memory(),
                postgres_bytes=postgres_bytes(), chains=sorted(map(fingerprint, chains)),
                images=sorted(fingerprint(item) for item in resident.items()))


if __name__ == '__main__':
    print(json.dumps(inventory()))
