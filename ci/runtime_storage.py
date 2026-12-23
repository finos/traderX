#!/usr/bin/env python3
"""Canonical Compose storage bounds, shared by generation and deployment."""
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from html.parser import HTMLParser
import urllib.request
import urllib.parse

GIB = 1024 ** 3
LOGGING = {'driver': 'json-file', 'options': {'max-size': '10m', 'max-file': '3'}}
PROMETHEUS_FLAGS = ['--storage.tsdb.retention.time=3d', '--storage.tsdb.retention.size=1GB']


def bound_config(config):
    config = copy.deepcopy(config)
    for name, service in config['services'].items():
        service['logging'] = copy.deepcopy(LOGGING)
        if name == 'prometheus':
            command = service.get('command') or []
            if not isinstance(command, list):
                raise ValueError('Prometheus command must be an argument list')
            service['command'] = [s for s in command if not s.startswith('--storage.tsdb.retention.')] + PROMETHEUS_FLAGS
    return config


def bound_loki(text):
    # State templates use top-level limits_config and filesystem storage with 24h TSDB indexes.
    if not re.search(r'^limits_config:\s*$', text, re.M):
        raise ValueError('Loki limits_config missing')
    if not re.search(r'^\s+period: 24h\s*$', text, re.M):
        raise ValueError('Loki retention requires 24h indexes')
    text = re.sub(r'^  retention_period:.*\n', '', text, flags=re.M)
    text = text.replace('limits_config:\n', 'limits_config:\n  retention_period: 24h\n')
    text = re.sub(r'^compactor:\n(?:[ \t].*\n|\n)*', '', text, flags=re.M)
    return text.rstrip() + '\n\ncompactor:\n  working_directory: /tmp/loki/compactor\n  retention_enabled: true\n  delete_request_store: filesystem\n  retention_delete_delay: 2h\n'


def bound_collector(text):
    # Keep OTLP and Prometheus export; do not duplicate every payload into Docker logs.
    text = re.sub(r'^  (debug|logging):\n(?:    .*\n)*', '', text, flags=re.M)
    return re.sub(r',\s*(debug|logging)(?=\])', '', text)


def bound_runtime_configs(config, audit):
    """Use content-addressed retention configs, leaving verified snapshot files intact."""
    config = copy.deepcopy(config)
    for name, transform in [('loki', bound_loki), ('otel-collector', bound_collector)]:
        service = config['services'].get(name)
        if service is None:
            continue
        mounts = [v for v in service.get('volumes', []) if v.get('type') == 'bind'
                  and v.get('target', '').endswith('/config.yaml')]
        if len(mounts) != 1:
            raise ValueError('Expected one telemetry config mount for ' + name)
        text = transform(Path(mounts[0]['source']).read_text())
        directory = Path(audit) / 'storage-configs'
        directory.mkdir(mode=0o700, exist_ok=True)
        destination = directory / (name + '-' + hashlib.sha256(text.encode()).hexdigest() + '.yaml')
        if not destination.exists():
            destination.write_text(text)
            destination.chmod(0o644)
        elif destination.read_text() != text:
            raise ValueError('Retention configuration content mismatch')
        mounts[0]['source'] = str(destination)
    return config


def bound_compose_text(text):
    section = re.search(r'^services:\n(.*?)(?=^[^ \n#]|\Z)', text, re.M | re.S)
    if not section:
        raise ValueError('Compose services section missing')
    def service(match):
        name, body = match[1], match[2]
        body = re.sub(r'^    logging:\n(?:^      .*\n|^        .*\n)*', '', body, flags=re.M)
        if name == 'prometheus':
            m = re.search(r'^    command: (\[.*\])$', body, re.M)
            if not m:
                raise ValueError('Expected Prometheus command array')
            command = json.loads(m[1])
            command = [v for v in command if not v.startswith('--storage.tsdb.retention.')] + PROMETHEUS_FLAGS
            body = body[:m.start(1)] + json.dumps(command) + body[m.end(1):]
        return f'  {name}:\n    logging:\n      driver: json-file\n      options:\n        max-size: "10m"\n        max-file: "3"\n' + body
    replacement = re.sub(r'^  ([\w-]+):\n(.*?)(?=^  [\w-]+:|\Z)', service, section[1], flags=re.M | re.S)
    return text[:section.start(1)] + replacement + text[section.end(1):]


def install_storage(target):
    for path in Path(target).glob('*/docker-compose.yml'):
        path.write_text(bound_compose_text(path.read_text()))
        obs = path.parent / 'observability'
        loki = obs / 'loki/config.yaml'
        if loki.exists():
            loki.write_text(bound_loki(loki.read_text()))
        collector = obs / 'otel-collector/config.yaml'
        if collector.exists():
            collector.write_text(bound_collector(collector.read_text()))


def deployment_margin(services):
    # The original 004 allowance covers ten sets of 3 x 10 MiB logs plus metadata.
    return (384 + 30 * max(0, services - 10)) * 1024**2


def backup_budget(size):
    # Allow for the uncompressed database, archive overhead and concurrent writes.
    return size + 512 * 1024**2


def check_space(paths, incoming_bytes=0, reserve_bytes=5 * GIB):
    results = []
    for path in paths:
        stat = os.statvfs(path)
        free = stat.f_bavail * stat.f_frsize
        required = reserve_bytes + incoming_bytes
        if free < required or (stat.f_files and stat.f_favail / stat.f_files < .05):
            raise ValueError(f'Insufficient disk/inodes at {path}: {free} bytes free; require {required}. Run scoped maintenance or expand storage; volumes must be preserved.')
        results.append({'path': str(path), 'free': free, 'required': required})
    return results


def deployment_space(config, work):
    def output(*args):
        return subprocess.check_output(args, text=True, stderr=subprocess.DEVNULL, timeout=90)
    docker_root = output('docker', 'info', '--format', '{{.DockerRootDir}}').strip()
    # Before pulling, reserve conservative expansion space per missing image. Unknown image
    # sizes are deliberately over-budgeted; this is a guard, not a filesystem quota.
    missing = 0
    for image in set(s['image'] for s in config['services'].values()):
        try:
            output('docker', 'image', 'inspect', image)
        except subprocess.CalledProcessError:
            missing += 1
    return check_space([work, docker_root], incoming_bytes=missing * 2 * GIB)


def verify_assets(base):
    class Assets(HTMLParser):
        def __init__(self):
            super().__init__()
            self.urls = set()
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == 'script' and attrs.get('src'):
                self.urls.add(attrs['src'])
            if tag == 'link' and 'stylesheet' in attrs.get('rel', '').split() and attrs.get('href'):
                self.urls.add(attrs['href'])
    def fetch(url):
        with urllib.request.urlopen(url, timeout=30) as response:
            data = response.read()
            expected = response.headers.get('Content-Length')
            if response.status != 200 or (expected and len(data) != int(expected)):
                raise ValueError('Incomplete asset response: ' + url)
            return data, response.headers.get('Content-Type', '')
    html, _ = fetch(base)
    parser = Assets()
    parser.feed(html.decode('utf-8'))
    if not parser.urls:
        raise ValueError('No frontend assets found')
    result = []
    for path in sorted(parser.urls):
        url = urllib.parse.urljoin(base, path)
        if urllib.parse.urlsplit(url).netloc != urllib.parse.urlsplit(base).netloc:
            continue
        data, content_type = fetch(url)
        if not data or ('javascript' not in content_type and 'text/css' not in content_type):
            raise ValueError('Unexpected asset response: ' + url)
        result.append({'asset': path, 'bytes': len(data)})
    if not result:
        raise ValueError('No same-origin assets verified')
    return result


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('target', type=Path)
    install_storage(p.parse_args().target)
