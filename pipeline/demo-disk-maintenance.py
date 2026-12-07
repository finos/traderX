#!/usr/bin/env python3
"""Bounded host storage diagnostics; never export raw configuration or logs."""
import argparse
import fcntl
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess


def run(*args, timeout=120):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout).stdout


def diagnose():
    fs = os.statvfs('/')
    report = {'at': dt.datetime.now(dt.timezone.utc).isoformat(),
              'disk': {'total': fs.f_blocks * fs.f_frsize, 'free': fs.f_bavail * fs.f_frsize,
                       'inodes_free': fs.f_favail}}
    for key, args in {
        'usage': ('sudo', '-n', 'du', '-x', '-B1', '--max-depth=1', '/var/lib/docker', '/var/log', '/home/ec2-user/traderx'),
        'docker_usage': ('docker', 'system', 'df', '--format', '{{json .}}'),
        'nginx_test': ('sudo', '-n', 'nginx', '-t'),
    }.items():
        try:
            report[key] = run(*args)
        except subprocess.CalledProcessError as exc:
            report[key] = {'exit_code': exc.returncode}
    raw = run('sudo', '-n', 'nginx', '-T')
    report['nginx_directives'] = [line.strip() for line in raw.splitlines() if re.match(
        r'^\s*(user|proxy_buffering|proxy_max_temp_file_size|proxy_temp_path|proxy_buffers|proxy_buffer_size)\s', line)]
    raw = run('sudo', '-n', 'tail', '-n', '2000', '/var/log/nginx/error.log')
    report['nginx_errors'] = {name: len(re.findall(pattern, raw, re.I)) for name, pattern in {
        'no_space': 'No space left on device', 'permission_denied': 'Permission denied',
        'upstream_closed': 'upstream prematurely closed', 'temporary_file': 'temporary file'}.items()}
    ids = run('docker', 'ps', '-aq').split()
    containers = json.loads(run('docker', 'inspect', *ids)) if ids else []
    report['containers'] = []
    for c in containers:
        log = c.get('LogPath')
        size = run('sudo', '-n', 'stat', '-c', '%s', log).strip() if log else '0'
        report['containers'].append({'service': (c['Config'].get('Labels') or {}).get('com.docker.compose.service'),
            'image_id': c['Image'], 'log_bytes': int(size), 'logging': c['HostConfig']['LogConfig'],
            'mounts': [{'type': m['Type'], 'destination': m['Destination'], 'name': m.get('Name')} for m in c['Mounts']]})
    return report


def protected_images(containers, audit):
    protected = {c['Image'] for c in containers}
    records = []
    for path in audit.glob('*.json'):
        if not re.fullmatch(r'[0-9a-f]{40}\.json', path.name):
            continue
        record = json.loads(path.read_text())
        if record.get('deployed_at') and record.get('services'):
            records.append(record)
    if not records:
        raise ValueError('No successful deployment records; refusing image cleanup')
    for record in sorted(records, key=lambda r: r['deployed_at'], reverse=True)[:2]:
        for image in record['services'].values():
            protected.add(image)
    return protected


def image_candidates(images, protected, now):
    candidates = []
    for image in images:
        refs = (image.get('RepoTags') or []) + (image.get('RepoDigests') or [])
        # Only delete explicitly identifiable TraderX images; retain untagged and infrastructure images.
        if not refs or any(not r.startswith('ghcr.io/finos/traderx-') for r in refs):
            continue
        if image['Id'] in protected or protected.intersection(refs):
            continue
        created = dt.datetime.fromisoformat(re.sub(r'(\.\d{6})\d+', r'\1', image['Created']).replace('Z', '+00:00'))
        if (now - created).total_seconds() >= 7 * 86400:
            candidates.append(image['Id'])
    return candidates


def recover():
    before_volumes = set(run('docker', 'volume', 'ls', '-q').split())
    ids = run('docker', 'ps', '-aq').split()
    containers = json.loads(run('docker', 'inspect', *ids)) if ids else []
    before_running = set(run('docker', 'ps', '-q', '--no-trunc').split())
    # Rotation/vacuum is journalctl's supported removal path; it never edits Docker log files.
    run('sudo', '-n', 'journalctl', '--rotate')
    run('sudo', '-n', 'journalctl', '--vacuum-size=256M', '--vacuum-time=7d')
    audit = Path.home() / 'traderx/.traderx-deploy'
    protected = protected_images(containers, audit)
    ids = sorted(set(run('docker', 'image', 'ls', '-aq', '--no-trunc').split()))
    images = json.loads(run('docker', 'image', 'inspect', *ids)) if ids else []
    removed, retained = [], []
    for cid in image_candidates(images, protected, dt.datetime.now(dt.timezone.utc)):
        # No force: Docker refuses to delete images referenced by containers or multiple tags.
        try:
            run('docker', 'image', 'rm', cid)
            removed.append(cid)
        except subprocess.CalledProcessError:
            retained.append(cid)
    if before_volumes != set(run('docker', 'volume', 'ls', '-q').split()):
        raise RuntimeError('Volume inventory changed during maintenance')
    if before_running != set(run('docker', 'ps', '-q', '--no-trunc').split()):
        raise RuntimeError('Running container inventory changed during maintenance')
    return {'images_removed': removed, 'images_retained_by_docker': retained,
            'volumes_preserved': len(before_volumes), 'running_containers_preserved': len(before_running)}


def main():
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--mode', choices=['diagnose', 'recover'], default='diagnose')
    args = p.parse_args()
    with open('/tmp/traderx-disk-maintenance.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = recover() if args.mode == 'recover' else {}
        print(json.dumps({'maintenance': result, **diagnose()}, indent=2))


if __name__ == '__main__':
    main()
