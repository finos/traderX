"""Explicit, destructive reset of the advanced demo. Never used by scheduled deployments."""
import json
import re
from dataclasses import dataclass

from demo_capacity_inventory import (PG_VOLUME, PROJECT, STATE_009, fingerprint, output, postgres_bytes,
                                     project_images, project_inventory, reset_preview)

TARGET = 'demo-advanced.traderx.finos.org'
LABEL = 'com.docker.compose.'
SEED_BYTES = 512 * 1024**2  # New PostgreSQL cluster and initial telemetry writes.


@dataclass(frozen=True)
class Targets:
    containers: tuple
    images: tuple
    volumes: tuple
    exclusive_bytes: int


def validate_request(record, *, measured, preflight=False, reclaim=False, project=PROJECT):
    if (record['state'] != STATE_009 or record['target'] != TARGET or project != PROJECT
            or record.get('repository') != 'finos/traderX' or not measured or preflight or reclaim
            or record.get('break_glass', {}).get('enabled')):
        raise ValueError('fresh start requires a verified, measured 009 deployment without overrides')


def volume_identity(name):
    volume, = json.loads(output('docker', 'volume', 'inspect', name))
    labels = volume.get('Labels') or {}
    owner = labels.get(LABEL + 'project')
    if (volume['Name'] != name or volume['Driver'] != 'local' or volume.get('Options')
            or volume['Mountpoint'] != '/var/lib/docker/volumes/' + name + '/_data'
            or ((name == PG_VOLUME or owner) and owner not in {PROJECT, PROJECT + '-ghcr'})):
        raise ValueError('unexpected volume ownership or storage')
    # Docker's local driver may report a mutable directory timestamp as
    # CreatedAt. Compare both directory objects, including birth times where
    # available, without depending on writes made by a clean shutdown.
    mount = volume['Mountpoint']
    identity = output('sudo', '-n', 'stat', '-c', '%d:%i:%w', '--', mount.rsplit('/', 1)[0], mount).splitlines()
    if len(identity) != 2 or not all(re.fullmatch(r'[0-9]+:[1-9][0-9]*:.+', line) for line in identity):
        raise ValueError('missing volume directory identity')
    return name, fingerprint((identity, sorted(labels.items())))


def targets(services, *, snapshot=None, resume=None, preview=False):
    containers, images = project_inventory()
    if not containers:
        if PG_VOLUME not in output('docker', 'volume', 'ls', '-q').split():
            if resume:
                raise ValueError('detached database no longer present')
            return Targets((), (), (), 0)
        if not (preview or resume) or not snapshot or 'database' not in services:
            raise ValueError('detached database requires operator review')
        volume = volume_identity(PG_VOLUME)
        size = postgres_bytes()  # Verify the exact local PostgreSQL 16 data mount.
        token = fingerprint((TARGET, snapshot, volume, size))
        if preview:
            print(f'[recovery] detached 009 PostgreSQL 16 bytes={size} resume_database={token}', flush=True)
        elif resume != token:
            raise ValueError('detached database differs from reviewed preview')
        return Targets((), (), (volume,), 0)
    if resume:
        raise ValueError('detached recovery requires an empty container inventory')
    ids, mounts = {}, {}
    for c in containers:
        labels = c['Config'].get('Labels') or {}
        service = labels.get(LABEL + 'service')
        if (labels.get(LABEL + 'project') != PROJECT or service not in services or service in ids
                or str(labels.get(LABEL + 'oneoff')).lower() != 'false'
                or not re.fullmatch('[0-9a-f]{64}', c['Id'])):
            raise ValueError('fresh start requires a dedicated host with exactly the expected project')
        ids[service] = c['Id']
        for m in c['Mounts']:
            if m['Type'] == 'bind':
                continue  # Host files, including provisioning and seed SQL, are never removed.
            name = m.get('Name', '')
            pg = service == 'database' and m['Destination'] == '/var/lib/postgresql/data' and name == PG_VOLUME
            metrics = (service == 'prometheus' and m['Destination'] == '/prometheus'
                       and re.fullmatch('[0-9a-f]{64}', name))
            if m['Type'] != 'volume' or not (pg or metrics) or service in mounts:
                raise ValueError('unexpected volume on demo host')
            mounts[service] = volume_identity(name)
    if set(ids) != set(services) or 'database' not in mounts:
        raise ValueError('incomplete demo project or missing database')
    postgres_bytes()  # Verify the live PostgreSQL 16 mount independently.
    eligible = project_images(containers, images)
    inventory = reset_preview(containers, images)
    refs = tuple(sorted((i['Id'], tuple(sorted(i.get('RepoDigests') or [])),
                         tuple(sorted(i.get('RepoTags') or []))) for i in images if i['Id'] in eligible))
    return Targets(tuple(sorted(ids.values())), refs,
                   tuple(sorted(mounts.values())), inventory['exclusive_bytes'])


def purge(plan, services, check_actual_space, *, snapshot=None, resume=None):
    """Run under the deployment lock. No prune, force, bind deletion or volume wildcard."""
    if targets(services, snapshot=snapshot, resume=resume) != plan:
        raise ValueError('demo inventory changed since fresh-start preview')
    if plan.containers:
        output('docker', 'stop', '--time', '30', *plan.containers)
        output('docker', 'container', 'rm', *plan.containers)
    # Use immutable IDs. Multiple digest references can prevent Docker removing
    # an image by ID. Only untag exact digest references belonging to that ID.
    for image, refs, tags in plan.images:
        item, = json.loads(output('docker', 'image', 'inspect', image))
        if (item['Id'] != image or tuple(sorted(item.get('RepoDigests') or [])) != refs
                or tuple(sorted(item.get('RepoTags') or [])) != tags):
            raise ValueError('image references changed during fresh start')
        if len(refs) > 1 and not tags:
            for ref in refs:
                output('docker', 'image', 'rm', '--no-prune', ref)
        else:
            output('docker', 'image', 'rm', '--no-prune', image)
    check_actual_space()
    for name, identity in plan.volumes:
        if volume_identity(name) != (name, identity):
            raise ValueError('volume identity changed during fresh start')
        output('docker', 'volume', 'rm', name)
    if PG_VOLUME in output('docker', 'volume', 'ls', '-q').split():
        raise ValueError('fresh start requires an empty database volume')
    print('[ok] fresh start cleared the 009 demo. No database backup was taken.')
