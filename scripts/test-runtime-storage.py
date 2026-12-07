#!/usr/bin/env python3
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('storage', Path(__file__).resolve().parents[1] / 'pipeline/runtime_storage.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class StorageTests(unittest.TestCase):
    def test_compose_transform_is_idempotent_and_preserves_volumes(self):
        text = '''name: test
services:
  database:
    image: postgres:17
    volumes:
      - data:/var/lib/postgresql/data
  prometheus:
    image: prom/prometheus:latest
    command: ["--config.file=/etc/prometheus/prometheus.yml"]
volumes:
  data:
'''
        result = m.bound_compose_text(text)
        self.assertEqual(m.bound_compose_text(result), result)
        self.assertIn('      - data:/var/lib/postgresql/data', result)
        self.assertEqual(result.count('max-size: "10m"'), 2)
        self.assertIn('--storage.tsdb.retention.size=1GB', result)
        self.assertTrue(result.endswith('volumes:\n  data:\n'))

    def test_runtime_policy_does_not_change_images_or_mounts(self):
        config = {'services': {'database': {'image': 'immutable', 'volumes': [{'source': 'existing', 'target': '/data'}]}}}
        result = m.bound_config(config)
        self.assertEqual(result['services']['database']['volumes'], config['services']['database']['volumes'])
        self.assertEqual(result['services']['database']['image'], 'immutable')
        self.assertNotIn('logging', config['services']['database'])

    def test_loki_retention_enables_deletion_and_is_idempotent(self):
        text = 'schema_config:\n  configs:\n    - index:\n        period: 24h\nlimits_config:\n  allow_structured_metadata: false\n'
        result = m.bound_loki(text)
        self.assertEqual(m.bound_loki(result), result)
        self.assertIn('retention_enabled: true', result)
        self.assertIn('delete_request_store: filesystem', result)

    def test_collector_preserves_telemetry_exports(self):
        source = (Path(__file__).resolve().parents[1] / 'templates/runtime-observability/collector.yaml').read_text()
        result = m.bound_collector(source)
        self.assertNotIn('debug', result)
        self.assertIn('exporters: [otlp/tempo]', result)
        self.assertIn('exporters: [prometheus]', result)

    def test_space_and_inode_fail_closed(self):
        for free, inodes in [(4,100), (10,1)]:
            fs = SimpleNamespace(f_bavail=free, f_frsize=m.GIB, f_files=100, f_favail=inodes)
            with patch.object(m.os, 'statvfs', return_value=fs):
                with self.assertRaises(ValueError):
                    m.check_space(['/'])
        fs = SimpleNamespace(f_bavail=6, f_frsize=m.GIB, f_files=100, f_favail=100)
        with patch.object(m.os, 'statvfs', return_value=fs):
            self.assertEqual(m.check_space(['/'])[0]['free'], 6*m.GIB)
            with self.assertRaises(ValueError):
                m.check_space(['/'], incoming_bytes=2*m.GIB)

    def test_asset_check_rejects_truncation_and_html_fallback(self):
        class Response:
            status = 200
            def __init__(self, body, mime, length=None):
                self.body = body
                self.headers = {'Content-Type': mime, 'Content-Length': str(length if length is not None else len(body))}
            def read(self): return self.body
            def __enter__(self): return self
            def __exit__(self, *args): pass
        index = Response(b'<script src="main.js"></script><link rel="stylesheet" href="style.css">', 'text/html')
        for asset in [Response(b'partial', 'application/javascript', 100), Response(b'<html>', 'text/html')]:
            with patch.object(m.urllib.request, 'urlopen', side_effect=[index, asset]):
                with self.assertRaises(ValueError):
                    m.verify_assets('https://demo.example/')
        with patch.object(m.urllib.request, 'urlopen', side_effect=[index, Response(b'code', 'application/javascript'), Response(b'css', 'text/css')]):
            self.assertEqual(len(m.verify_assets('https://demo.example/')), 2)

    def test_missing_images_require_extra_capacity_on_docker_and_work_disks(self):
        import subprocess
        config = {'services': {'app': {'image': 'image'}}}
        with patch.object(m.subprocess, 'check_output', side_effect=['/var/lib/docker', subprocess.CalledProcessError(1, [])]), patch.object(m, 'check_space') as check:
            m.deployment_space(config, '/work')
            check.assert_called_once_with(['/work', '/var/lib/docker'], incoming_bytes=2*m.GIB)

    def test_runtime_retention_does_not_modify_verified_sources(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'loki.yaml'
            text = 'schema_config:\n  configs:\n    - index:\n        period: 24h\nlimits_config:\n  allow_structured_metadata: false\n'
            source.write_text(text)
            config = {'services': {'loki': {'volumes': [{'type': 'bind', 'source': str(source), 'target': '/etc/loki/config.yaml'}]}}}
            result = m.bound_runtime_configs(config, tmp)
            generated = Path(result['services']['loki']['volumes'][0]['source'])
            self.assertEqual(source.read_text(), text)
            self.assertIn('retention_period: 24h', generated.read_text())
            self.assertEqual(m.bound_runtime_configs(result, tmp), result)

if __name__ == '__main__':
    unittest.main()
