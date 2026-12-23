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


# Older demos ran the upstream Grafana image directly.
UPSTREAM = {'grafana': 'grafana/grafana', 'promtail': 'timberio/vector',
            'otel-collector': 'otel/opentelemetry-collector-contrib', 'nats-broker': 'nats'}


def project_images(containers, images):
    """Only current 009 service images with no users outside this Compose project."""
    owners = {}
    for c in containers:
        labels = c['Config'].get('Labels') or {}
        service = labels.get('com.docker.compose.service', '')
        project = labels.get('com.docker.compose.project')
        allowed = project == PROJECT and re.fullmatch(r'[a-z0-9-]+', service)
        owners.setdefault(c['Image'], set()).add(service if allowed else None)
    eligible = set()
    for image in images:
        users = owners.get(image['Id'], set())
        if len(users) != 1 or None in users:
            continue
        service, = users
        repo = 'ghcr.io/finos/traderx-c2/' + service
        refs = (image.get('RepoTags') or []) + (image.get('RepoDigests') or [])
        repos = {repo, UPSTREAM.get(service, repo)}
        if (refs and len(image.get('RepoTags') or []) <= 1
                and all(re.split(r'[:@]', ref, 1)[0] in repos for ref in refs)):
            eligible.add(image['Id'])
    return eligible


def project_inventory():
    ids = output('docker', 'ps', '-aq', '--no-trunc').split()
    containers = json.loads(output('docker', 'inspect', *ids)) if ids else []
    ids = sorted(set(output('docker', 'image', 'ls', '-aq', '--no-trunc').split()))
    images = json.loads(output('docker', 'image', 'inspect', *ids)) if ids else []
    return containers, images


def exclusive_layers(images, eligible):
    """Count physical overlay2 diff directories once and exclude all retained chains."""
    selected, retained = set(), set()
    for image in images:
        driver = image['GraphDriver']
        data = driver.get('Data') or {}
        layers = [data.get('UpperDir', '')]
        if data.get('LowerDir'):
            layers.extend(data['LowerDir'].split(':'))
        if (driver['Name'] != 'overlay2' or len(layers) != len(image['RootFS']['Layers'])
                or not all(re.fullmatch(r'/var/lib/docker/overlay2/[a-f0-9]{64}/diff', p) for p in layers)):
            raise ValueError('cannot measure Docker overlay2 layers')
        (selected if image['Id'] in eligible else retained).update(layers)
    return sorted(selected - retained)


def retained_chains(images, removed):
    retained = set()
    for image in images:
        if image['Id'] not in removed:
            chain = tuple(image['RootFS']['Layers'])
            retained.update(chain[:n] for n in range(1, len(chain) + 1))
    return retained


def reset_preview(containers, images):
    eligible = project_images(containers, images)
    layers = exclusive_layers(images, eligible)
    # du counts allocated blocks. Never modify the Docker storage tree.
    size = 0
    if layers:
        result = output('sudo', '-n', 'du', '-sx', '-B1', '--', *layers)
        size = sum(int(line.split()[0]) for line in result.splitlines())
    return dict(images=len(eligible), layers=len(layers), exclusive_bytes=size)


def preview_details(containers, images):
    preview = reset_preview(containers, images)
    eligible = project_images(containers, images)
    retained = retained_chains(images, eligible)
    preview['retained'] = sorted(map(fingerprint, retained))
    preview['multiple_references'] = sum(len((i.get('RepoDigests') or []) + (i.get('RepoTags') or [])) > 1
                                         for i in images if i['Id'] in eligible)
    project = [c for c in containers if (c['Config'].get('Labels') or {}).get(
        'com.docker.compose.project') == PROJECT]
    preview['containers'] = len(project)
    preview['other_containers'] = len(containers) - len(project)
    preview['volumes'] = sum(m['Type'] == 'volume' for c in project for m in c['Mounts'])
    preview['retained_services'] = sorted(fingerprint((c['Config']['Labels'].get(
        'com.docker.compose.service'),)) for c in project if c['Image'] not in eligible)
    preview['project_labels_match'] = all(
        (c['Config']['Labels'].get('com.docker.compose.oneoff') or '').lower() == 'false' for c in project)
    m = [m for c in project for m in c['Mounts'] if m['Type'] == 'volume']
    if m:
        volumes = json.loads(output('docker', 'volume', 'inspect', *[v['Name'] for v in m]))
        preview['local_volumes'] = sum(v['Driver'] == 'local' and not v.get('Options') and
                                      v['Mountpoint'] == '/var/lib/docker/volumes/' + v['Name'] + '/_data'
                                      for v in volumes)
        preview['postgres_owned'] = any(
            v['Name'] == PG_VOLUME and (v.get('Labels') or {}).get('com.docker.compose.project')
            in {PROJECT, PROJECT + '-ghcr'} for v in volumes)
    return preview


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
    report = inventory()
    try:
        report['reset_preview'] = preview_details(*project_inventory())
    except (ValueError, KeyError, OSError, TypeError, subprocess.SubprocessError) as exc:
        report['reset_preview'] = {'unavailable': type(exc).__name__}
    print(json.dumps(report))
