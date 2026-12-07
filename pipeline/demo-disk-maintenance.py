#!/usr/bin/env python3
"""Bounded host storage diagnostics; never export raw configuration or logs."""
import argparse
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


def main():
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--mode', choices=['diagnose'], default='diagnose')
    p.parse_args()
    print(json.dumps(diagnose(), indent=2))


if __name__ == '__main__':
    main()
