#!/usr/bin/env python3
"""Bounded host storage diagnostics; never export raw configuration or logs."""
import argparse
import copy
import fcntl
import datetime as dt
import json
import os
from pathlib import Path
import re
import subprocess


def run(*args, timeout=120):
    return subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout).stdout


def diagnose(work=None):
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
    if work is not None:
        report['image_cleanup_preview'] = cleanup_preview(containers, work / '.traderx-deploy')
    report['containers'] = []
    for c in containers:
        log = c.get('LogPath')
        size = run('sudo', '-n', 'stat', '-c', '%s', log).strip() if log else '0'
        report['containers'].append({'service': (c['Config'].get('Labels') or {}).get('com.docker.compose.service'),
            'image_id': c['Image'], 'log_bytes': int(size), 'logging': c['HostConfig']['LogConfig'],
            'mounts': [{'type': m['Type'], 'destination': m['Destination'], 'name': m.get('Name')} for m in c['Mounts']]})
    report['maintenance_timer_enabled'] = run('systemctl', 'is-enabled', 'traderx-disk-maintenance.timer').strip() if Path('/etc/systemd/system/traderx-disk-maintenance.timer').exists() else 'not-installed'
    report['maintenance_timer_active'] = run('systemctl', 'is-active', 'traderx-disk-maintenance.timer').strip() if Path('/etc/systemd/system/traderx-disk-maintenance.timer').exists() else 'not-installed'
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


def cleanup_candidates(containers, audit):
    protected = protected_images(containers, audit)
    ids = sorted(set(run('docker', 'image', 'ls', '-aq', '--no-trunc').split()))
    images = json.loads(run('docker', 'image', 'inspect', *ids)) if ids else []
    eligible = image_candidates(images, protected, dt.datetime.now(dt.timezone.utc))
    return {image['Id']: image['Size'] for image in images if image['Id'] in eligible}


def cleanup_preview(containers, audit):
    # Shared layers and multiple tags can make actual savings smaller or zero.
    # Never use this preview to credit space in the deployment budget.
    try:
        candidates = cleanup_candidates(containers, audit)
    except (ValueError, OSError, subprocess.SubprocessError):
        return {'available': False}
    return {'available': True, 'eligible_images': len(candidates),
            'logical_bytes': sum(candidates.values())}


def recover(work=None):
    before_volumes = set(run('docker', 'volume', 'ls', '-q').split())
    ids = run('docker', 'ps', '-aq').split()
    containers = json.loads(run('docker', 'inspect', *ids)) if ids else []
    before_running = set(run('docker', 'ps', '-q', '--no-trunc').split())
    # Rotation/vacuum is journalctl's supported removal path; it never edits Docker log files.
    run('sudo', '-n', 'journalctl', '--rotate')
    run('sudo', '-n', 'journalctl', '--vacuum-size=256M', '--vacuum-time=7d')
    audit = (work or Path.home() / 'traderx') / '.traderx-deploy'
    candidates = cleanup_candidates(containers, audit)
    removed, retained = [], []
    for cid in candidates:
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


def configure():
    from runtime_storage import bound_config, bound_loki, bound_collector, check_space, verify_assets
    work = Path.home() / 'traderx'
    audit = work / '.traderx-deploy'
    check_space([audit])
    record = json.loads((audit / 'deployed.json').read_text())
    if record.get('state') != '009-order-management-matcher':
        raise ValueError('Live retention migration is restricted to state 009')
    original = audit / (record['snapshot'] + '.compose.json')
    config = json.loads(original.read_text())
    project = 'traderx-009-order-management-matcher'
    ids = run('docker', 'ps', '-q', '--filter', 'label=com.docker.compose.project=' + project).split()
    containers = json.loads(run('docker', 'inspect', *ids))
    current = {c['Config']['Labels']['com.docker.compose.service']: c for c in containers}
    if set(config['services']) != set(current):
        raise ValueError('Current services differ from recorded Compose; refusing migration')
    before_volumes = set(run('docker', 'volume', 'ls', '-q').split())
    config = bound_config(config)
    storage = audit / 'storage-policy'
    storage.mkdir(exist_ok=True)
    os.chmod(storage, 0o700)
    for name, service in config['services'].items():
        c = current[name]
        service['image'] = c['Image']
        service.pop('build', None)
        for mount in c['Mounts']:
            if mount['Type'] == 'volume':
                key = 'preserved_' + name.replace('-', '_') + '_' + str(len(config.get('volumes', {})))
                config.setdefault('volumes', {})[key] = {'external': True, 'name': mount['Name']}
                volumes = service.setdefault('volumes', [])
                volumes[:] = [v for v in volumes if v.get('target') != mount['Destination']]
                volumes.append({'type': 'volume', 'source': key, 'target': mount['Destination'], 'read_only': not mount['RW']})
        if name in ('loki', 'otel-collector'):
            target = '/etc/loki/config.yaml' if name == 'loki' else '/etc/otelcol-contrib/config.yaml'
            mounts = [m for m in c['Mounts'] if m['Destination'] == target and m['Type'] == 'bind']
            if len(mounts) != 1:
                raise ValueError('Expected telemetry configuration bind mount')
            text = Path(mounts[0]['Source']).read_text()
            text = bound_loki(text) if name == 'loki' else bound_collector(text)
            destination = storage / (name + '.yaml')
            destination.write_text(text)
            os.chmod(destination, 0o644)
            for volume in service['volumes']:
                if volume['target'] == target:
                    volume['source'] = str(destination)
    # Validate telemetry configuration with the exact running images before migration.
    run('docker', 'run', '--rm', '--network', 'none', '--log-opt', 'max-size=10m',
        '-v', str(storage / 'loki.yaml') + ':/etc/loki/config.yaml:ro', current['loki']['Image'],
        '-config.file=/etc/loki/config.yaml', '-verify-config=true')
    run('docker', 'run', '--rm', '--network', 'none', '--log-opt', 'max-size=10m',
        '-v', str(storage / 'otel-collector.yaml') + ':/etc/otelcol-contrib/config.yaml:ro',
        current['otel-collector']['Image'], 'validate', '--config=/etc/otelcol-contrib/config.yaml')
    rollback = copy.deepcopy(config)
    original_config = json.loads(original.read_text())
    for name, service in rollback['services'].items():
        service['logging'] = {'driver': current[name]['HostConfig']['LogConfig']['Type'],
                              'options': current[name]['HostConfig']['LogConfig']['Config']}
        if 'command' in original_config['services'][name]:
            service['command'] = original_config['services'][name]['command']
        for volume in service.get('volumes', []):
            if volume.get('type') == 'bind':
                match = next((m for m in current[name]['Mounts'] if m['Destination'] == volume['target']), None)
                if match:
                    volume['source'] = match['Source']
    rollback_file = storage / 'rollback.compose.json'
    rollback_file.write_text(json.dumps(rollback, indent=2))
    os.chmod(rollback_file, 0o600)
    db = current['database']
    db_volumes = [m['Name'] for m in db['Mounts'] if m['Type'] == 'volume']
    username = next((v.split('=', 1)[1] for v in db['Config']['Env'] if v.startswith('POSTGRES_USER=')), 'postgres')
    backup = storage / ('postgres-before-retention-' + dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '.sql')
    with open(backup, 'x') as stream:
        os.chmod(backup, 0o600)
        subprocess.run(['docker', 'exec', db['Id'], 'pg_dumpall', '--username', username, '--no-password'],
                       stdout=stream, stderr=subprocess.PIPE, check=True, timeout=180)
    if backup.stat().st_size == 0:
        raise ValueError('Empty database backup')
    resolved = storage / 'compose.json'
    resolved.write_text(json.dumps(config, indent=2) + '\n')
    os.chmod(resolved, 0o600)
    command = ['docker', 'compose', '-f', str(resolved), '--project-name', project]
    # Validate before touching containers. Existing image IDs prevent pulling any new code.
    run(*command, 'config', '--quiet')
    # Rotate the largest logger first, then database separately so its volume can be verified.
    services = ['otel-collector'] + sorted(set(current) - {'otel-collector', 'database'})
    for name in services + ['database']:
        try:
            run(*command, 'up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '180', name, timeout=240)
        except subprocess.CalledProcessError:
            run('docker', 'compose', '-f', str(rollback_file), '--project-name', project,
                'up', '-d', '--no-deps', '--no-build', '--pull', 'never', '--wait', '--wait-timeout', '180', name, timeout=240)
            raise
    new_ids = run('docker', 'ps', '-q', '--filter', 'label=com.docker.compose.project=' + project).split()
    after = json.loads(run('docker', 'inspect', *new_ids))
    if len(after) != len(current):
        raise ValueError('Service count changed')
    new_db = next(c for c in after if c['Config']['Labels']['com.docker.compose.service'] == 'database')
    if db_volumes != [m['Name'] for m in new_db['Mounts'] if m['Type'] == 'volume']:
        raise ValueError('Database volume identity changed')
    if before_volumes != set(run('docker', 'volume', 'ls', '-q').split()):
        raise ValueError('Volume inventory changed')
    for c in after:
        if c['HostConfig']['LogConfig']['Config'].get('max-size') != '10m':
            raise ValueError('Container log limit was not applied')
    verify_assets('http://127.0.0.1:8080/')
    install_host_policy()
    return {'configured_services': len(after), 'volumes_preserved': len(before_volumes),
            'database_volume_preserved': db_volumes, 'database_backup_bytes': backup.stat().st_size}


def install_host_policy():
    import tempfile
    with tempfile.TemporaryDirectory() as directory:
        def install(text, destination):
            source = Path(directory) / Path(destination).name
            source.write_text(text)
            run('sudo', '-n', 'install', '-D', '-m', '0644', str(source), destination)
        install('[Journal]\nSystemMaxUse=256M\nSystemKeepFree=2G\nMaxRetentionSec=7day\n',
                '/etc/systemd/journald.conf.d/traderx-retention.conf')
        run('sudo', '-n', 'systemctl', 'restart', 'systemd-journald')
        nginx_rotation = Path('/etc/logrotate.d/nginx')
        if not nginx_rotation.exists():
            raise ValueError('Expected packaged NGINX logrotate policy')
        rotation = nginx_rotation.read_text()
        rotation = re.sub(r'^\s*(daily|weekly|monthly)\s*$', '    daily', rotation, flags=re.M)
        rotation = re.sub(r'^\s*rotate \d+\s*$', '    rotate 7', rotation, flags=re.M)
        if 'maxsize ' not in rotation:
            rotation = rotation.replace('{', '{\n    maxsize 20M', 1)
        install(rotation, '/etc/logrotate.d/nginx')
        run('sudo', '-n', 'logrotate', '--debug', '/etc/logrotate.d/nginx')
        run('sudo', '-n', 'install', '-D', '-m', '0755', str(Path(__file__).resolve()), '/opt/traderx/bin/demo-disk-maintenance.py')
        helper = Path(__file__).with_name('runtime_storage.py')
        run('sudo', '-n', 'install', '-m', '0644', str(helper), '/opt/traderx/bin/runtime_storage.py')
        install('[Unit]\nDescription=TraderX protected disk maintenance\nAfter=docker.service\n'
                '[Service]\nType=oneshot\nUser=ec2-user\nEnvironment=HOME=/home/ec2-user\n'
                'ExecStart=/usr/bin/python3 /opt/traderx/bin/demo-disk-maintenance.py --mode recover\nTimeoutStartSec=600\n',
                '/etc/systemd/system/traderx-disk-maintenance.service')
        install('[Unit]\nDescription=Daily TraderX protected disk maintenance\n[Timer]\nOnCalendar=daily\n'
                'RandomizedDelaySec=30m\nPersistent=true\n[Install]\nWantedBy=timers.target\n',
                '/etc/systemd/system/traderx-disk-maintenance.timer')
        run('sudo', '-n', 'systemctl', 'daemon-reload')
        run('sudo', '-n', 'systemctl', 'enable', '--now', 'traderx-disk-maintenance.timer')


def main():
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--mode', choices=['diagnose', 'recover', 'configure'], default='diagnose')
    p.add_argument('--workdir', type=Path, default=Path(os.environ.get('TRADERX_WORKDIR', str(Path.home() / 'traderx'))))
    args = p.parse_args()
    with open('/tmp/traderx-disk-maintenance.lock', 'w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        result = recover(args.workdir) if args.mode == 'recover' else configure() if args.mode == 'configure' else {}
        print(json.dumps({'maintenance': result, **diagnose(args.workdir if args.mode == 'diagnose' else None)}, indent=2))


if __name__ == '__main__':
    main()
