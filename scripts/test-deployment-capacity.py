#!/usr/bin/env python3
"""Exercise measured storage and the serial demo deployment path."""
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'pipeline'))
import deployment_capacity as capacity
import demo_capacity_inventory as inventory


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / 'pipeline' / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner = load('measure-deployment-layers')
deploy = load('deploy-verified-snapshot')
GIB = capacity.GIB


def layer(letter, expanded, packed):
    return dict(diff_id='sha256:' + letter * 64, expanded=expanded, packed=packed, files=1)


class MeasuredStorage(unittest.TestCase):
    def test_only_matching_demo_registries_are_allowed(self):
        valid = 'sha256:' + 'a' * 64
        doc = json.dumps({'layers': [dict(size=42, digest=valid, mediaType='test+gzip')]}).encode()
        pin = '@sha256:' + hashlib.sha256(doc).hexdigest()
        for state, (_, namespace) in capacity.DEMOS.items():
            for name in ['nats', 'otel/opentelemetry-collector-contrib', 'timberio/vector',
                         'ghcr.io/finos/traderx-c0/app', 'ghcr.io/finos/traderx-c2/app', 'example.org/app']:
                with self.subTest(state=state, name=name), patch.object(
                        runner, 'fetch', side_effect=[b'{"token":"fixture"}', doc]) as fetch:
                    if name.startswith('ghcr.io/finos/' + namespace + '/') or (
                            state == capacity.STATE_009 and name in runner.HUB_009):
                        layers = runner.manifest(name + pin, 'scanner', state)
                        self.assertEqual(len(layers), 1)
                        if name == 'nats':
                            self.assertIn('/library/nats/', layers[0][1])
                    else:
                        with self.assertRaises(ValueError):
                            runner.manifest(name + pin, 'scanner', state)
                        fetch.assert_not_called()

    def test_advanced_budget_includes_all_logs_and_database_before_scan(self):
        record = dict(state=capacity.STATE_009, target='demo-advanced.traderx.finos.org',
                      snapshot='abc', runtime_images={str(i): {'image': str(i)} for i in range(19)})
        images = {ref: [layer('a', 10, 5)] for ref in [*record['runtime_images'], 'scanner']}
        args = (dict(snapshot='abc', images=images), 'scanner', Path('/work'), Path('/reports'))
        with patch.object(capacity, 'output', return_value='overlay2'), patch.object(
                capacity, 'docker_mount', return_value='/'), patch.object(
                capacity, 'postgres_bytes', return_value=GIB) as db, patch.object(
                capacity, 'check_remaining', return_value=(42, False)) as guard, patch.object(
                capacity, 'cache_location'):
            with self.assertRaises(ValueError):
                capacity.check(dict(record, target='demo.traderx.finos.org'), *args)
            with self.assertRaises(ValueError):
                capacity.check(record, *args, volume='old-volume')
            db.assert_not_called()
            *_, margin, backup = capacity.check(record, *args)
            self.assertEqual(margin, 654 * 1024**2)
            self.assertEqual(backup, GIB + 512 * 1024**2)
            self.assertEqual(guard.call_args.kwargs, dict(margin=margin, backup=backup))
            budget = capacity.estimate(images, set(), 4096, margin=margin, backup=backup)
            self.assertEqual(budget['incoming'], budget['peak'] + margin + backup)

    def test_advanced_database_inventory_is_scoped_and_read_only(self):
        volume = dict(Name=inventory.PG_VOLUME, Driver='local', Mountpoint='/data')
        mount = dict(Name=inventory.PG_VOLUME, Type='volume', Destination='/var/lib/postgresql/data')
        with patch.object(inventory, 'output') as run:
            for mounts in [[], [dict(mount, Name='old-volume')], [mount, mount]]:
                run.side_effect = ['a'*12, json.dumps(mounts)]
                with self.assertRaises(ValueError):
                    inventory.postgres_bytes()
            run.side_effect = ['', json.dumps([volume]), '15']
            with self.assertRaises(ValueError):
                inventory.postgres_bytes()
            run.side_effect = ['a'*12, json.dumps([mount]), json.dumps([volume]), '16', '123 /data']
            self.assertEqual(inventory.postgres_bytes(), 123)
            self.assertTrue(all(call.args[1] in ('ps', 'inspect', 'volume') or
                                call.args[:3] in [('sudo', '-n', 'du'), ('sudo', '-n', 'cat')]
                                for call in run.call_args_list))

    def test_diagnosis_uses_only_fingerprints_for_image_metadata(self):
        chain = ('private-layer',)
        with patch.object(inventory, 'cached_inventory', return_value=({chain}, {'private-image': chain})), patch.object(
                inventory, 'docker_mount', return_value='/'), patch.object(inventory, 'SHM', Path('/')), patch.object(
                inventory, 'output', side_effect=['overlay2', 'tmpfs']), patch.object(
                inventory, 'available_memory', return_value=10*GIB), patch.object(inventory, 'postgres_bytes', return_value=1):
            result = inventory.inventory()
        self.assertNotIn('private', json.dumps(result))
        self.assertEqual(result['images'], [inventory.fingerprint(('private-image', chain))])
        self.assertEqual(result['chains'], [inventory.fingerprint(chain)])

    def test_reset_preview_excludes_nonproject_images_and_shared_layers(self):
        labels = {'com.docker.compose.project': inventory.PROJECT, 'com.docker.compose.service': 'database'}
        container = {'Image': 'db', 'Config': {'Labels': labels}}
        base, upper = ['/var/lib/docker/overlay2/' + k * 64 + '/diff' for k in 'ab']
        db = dict(Id='db', RepoDigests=['ghcr.io/finos/traderx-c2/database@sha256:' + 'c'*64],
                  RootFS={'Layers': ['a', 'b']}, GraphDriver=dict(Name='overlay2',
                  Data=dict(UpperDir=upper, LowerDir=base)))
        other = dict(Id='other', RootFS={'Layers': ['a']},
                     GraphDriver=dict(Name='overlay2', Data=dict(UpperDir=base)))
        with patch.object(inventory, 'output', return_value='1024 directory') as du:
            self.assertEqual(inventory.reset_preview([container], [db, other]),
                             dict(images=1, layers=1, exclusive_bytes=1024))
            du.assert_called_once_with('sudo', '-n', 'du', '-sx', '-B1', '--', upper)
        self.assertEqual(inventory.retained_chains([db, other], {'db'}), {('a',)})
        self.assertFalse(inventory.project_images([container, dict(container, Config={})], [db]))
        self.assertFalse(inventory.project_images([container], [dict(db, RepoTags=['other:latest'])]))
        labels['com.docker.compose.service'] = 'grafana'
        self.assertEqual(inventory.project_images([container], [dict(db, RepoDigests=['grafana/grafana@sha256:abc'])]), {'db'})
        self.assertFalse(inventory.project_images([container], [dict(db, RepoDigests=['grafana/grafana-other@sha256:abc'])]))
        db['GraphDriver']['Data']['UpperDir'] = '/not/a/layer'
        with self.assertRaises(ValueError):
            inventory.exclusive_layers([db], {'db'})

    def test_registry_tokens_stay_out_of_command_errors(self):
        with patch.object(runner.subprocess, 'check_output') as request:
            runner.fetch('https://example.invalid', 'test-token')
            self.assertNotIn('test-token', repr(request.call_args.args))
            self.assertEqual(request.call_args.kwargs['input'], b'Authorization: Bearer test-token\n')
            with self.assertRaises(ValueError):
                runner.fetch('https://example.invalid', 'token\nextra-header')
            request.assert_called_once()

    def test_measure_checks_compressed_digest_and_counts_unpacked_tar_and_files(self):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode='w') as archive:
            archive.addfile(tarfile.TarInfo('empty'))
        raw = stream.getvalue()
        blob = gzip.compress(raw)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'fixture'
            path.write_bytes(blob)
            desc = dict(size=len(blob), digest='sha256:' + hashlib.sha256(blob).hexdigest())
            self.assertEqual(runner.measure_file(path, desc), dict(
                diff_id='sha256:' + hashlib.sha256(raw).hexdigest(), expanded=len(raw), packed=len(blob), files=1))
            for bad in [dict(size=1), dict(digest='sha256:' + 'a'*64)]:
                with self.assertRaises(ValueError):
                    runner.measure_file(path, desc | bad)

    def test_only_complete_matching_layer_chains_reuse_space(self):
        a, b, c = layer('a', 40, 10), layer('b', 20, 5), layer('c', 100, 10)
        images = {'app': [a, b], 'same': [a, b], 'other-parent': [c, b]}
        budget = capacity.estimate(images, {(a['diff_id'],)}, 4096)
        self.assertEqual(budget['expanded'], 140)
        self.assertEqual(budget['entries'], 3)
        self.assertEqual(budget['incoming'], capacity.MARGIN + 140 + 4096*3 + 15)

    def test_scanner_first_then_largest_first_and_budget_each_pull_peak(self):
        images = {'small': [layer('a', 10, 5)], 'large': [layer('b', 500, 300)],
                  'scanner': [layer('c', 40, 10)]}
        order = capacity.pull_order(images, 'scanner')
        self.assertEqual(order, ['scanner', 'large', 'small'])
        self.assertEqual(capacity.estimate({r: images[r] for r in order}, set(), 1)['peak'], 842)
        self.assertEqual(capacity.estimate(images, set(), 1)['peak'], 812)

    def test_warm_cache_requires_the_exact_manifest_and_ordered_chain(self):
        a, b = layer('a', 50, 25), layer('b', 70, 40)
        chain = (a['diff_id'], b['diff_id'])
        with patch.object(inventory, 'output', side_effect=['id', json.dumps([chain, ['image@digest']])]):
            cached, resident = capacity.cached_inventory()
        self.assertEqual(cached, {chain[:1], chain})
        images = {'image@digest': [a, b]}
        self.assertEqual(capacity.estimate(images, cached, 4096, resident)['peak'], 0)
        for stale in [{'image@digest': chain[::-1]}, {'other@digest': chain}, {}]:
            self.assertEqual(capacity.estimate(images, cached, 4096, stale)['peak'], 65)

    def test_cached_digest_still_receives_an_independent_scan(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(deploy, 'run') as commands, \
             patch.object(deploy.subprocess, 'run', return_value=subprocess.CompletedProcess(
                 [], 0, '{"Results": []}', '')) as scanner:
            config = {'services': {'app': {'image': 'img'}}}
            locks = {'compose/app': {'image': 'img', 'index_image': 'index', 'platform': 'linux/amd64'}}
            result = deploy.scan_infrastructure(config, {}, Path(tmp)/'reports', authorized=locks,
                                                scanner_image='scanner', guard=lambda ref: True)
            self.assertEqual(result[0]['status'], 'success')
            self.assertFalse(any('pull' in command.args for command in commands.call_args_list))
            self.assertEqual(scanner.call_args.args[0][-1], 'img')

    def test_missing_unknown_or_negative_measurements_are_rejected(self):
        good = layer('a', 100, 50)
        for layers in [[], [good | {'files': -1}], [good | {'expanded': 0}], [good | {'diff_id': 'wrong'}]]:
            with self.assertRaises(ValueError):
                capacity.estimate({'ref': layers}, set(), 4096)

    def test_wrong_target_or_snapshot_and_incomplete_scanner_inventory_block(self):
        record = dict(target='demo.traderx.finos.org', state=capacity.STATE_004, snapshot='abc',
                      runtime_images={'compose/app': {'image': 'app'}})
        measurements = dict(snapshot='abc', images={'scanner': [], 'app': []})
        with patch.object(capacity, 'output') as command:
            for wrong in [{'state': '009'}, {'target': 'other'}, {'snapshot': 'def'}]:
                with self.assertRaises(ValueError):
                    capacity.check(record | wrong, measurements, 'scanner', Path('/work'), Path('/reports'))
            for images in [{'app': []}, {'scanner': []}, {'extra': [], **measurements['images']}]:
                with self.assertRaises(ValueError):
                    capacity.check(record, measurements | {'images': images}, 'scanner', Path('/work'), Path('/reports'))
            command.assert_not_called()
            command.return_value = 'overlayfs'
            with self.assertRaisesRegex(ValueError, 'overlay2'):
                capacity.check(record, measurements, 'scanner', Path('/work'), Path('/reports'))

    def test_tmpfs_requires_real_memory_space_and_a_separate_ram_floor(self):
        reports = Path('/tmp/reports')
        with patch.object(capacity, 'check_space') as check, patch.object(capacity, 'output') as output, \
             patch.object(capacity.os, 'statvfs') as stat, patch.object(capacity, 'available_memory') as memory:
            self.assertEqual(capacity.cache_location(['/'], reports, GIB), reports.parent)
            output.assert_not_called()
            check.side_effect = ValueError('disk')
            output.return_value = 'xfs'
            with self.assertRaises(ValueError):
                capacity.cache_location(['/'], reports, GIB)
            output.return_value = 'tmpfs'
            for free, ram in [(5, 12), (8, 9), (8, 12)]:
                stat.return_value = SimpleNamespace(f_bavail=free, f_frsize=GIB)
                memory.return_value = ram * GIB
                if free == 8 and ram == 12:
                    self.assertEqual(capacity.cache_location(['/'], reports, GIB), capacity.SHM)
                else:
                    with self.assertRaises(ValueError):
                        capacity.cache_location(['/'], reports, GIB)

    def test_refuses_to_consume_reserve_or_last_five_percent_of_inodes(self):
        images = {'img': [layer('a', GIB, 1)]}
        with patch.object(capacity, 'cached_inventory', return_value=(set(), {})), patch.object(capacity.os, 'statvfs') as stat:
            for free, inodes in [(6, 99), (7, 5), (7, 99)]:
                stat.return_value = SimpleNamespace(f_bavail=free*GIB//4096, f_frsize=4096,
                                                    f_files=100, f_favail=inodes)
                if (free, inodes) == (7, 99):
                    capacity.check_remaining(images, ['/work', '/docker'])
                else:
                    with self.assertRaises(ValueError):
                        capacity.check_remaining(images, ['/work', '/docker'])

    def test_measured_path_uses_private_cache_and_never_repulled_by_compose(self):
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / '.git').mkdir()
            snapshot = '1' * 40
            manifest = work / 'manifest.json'
            record = dict(snapshot=snapshot, state=capacity.STATE_004, target='demo.traderx.finos.org',
                          repository='finos/traderX', images={})
            manifest.write_text(json.dumps(record))
            plan = work / 'layers.json'
            plan.write_text('{}')
            config = {'services': {'a': {'image': 'small'}, 'b': {'image': 'large'}}}
            ordered = {'scanner': [], 'large': [], 'small': []}
            caches = []

            def scan(config, record, auth, settings, policy, reports, cache, guard, before_pull):
                self.assertIsNone(before_pull)
                self.assertEqual(list(config['services']), ['b', 'a'])
                self.assertTrue(cache.is_dir())
                self.assertEqual(cache.stat().st_mode & 0o777, 0o700)
                caches.append(cache)
                guard('large')
                guard('small')
                return {'issues': []}

            def command(*args, **kwargs):
                if 'up' in args:
                    self.assertFalse(caches[0].exists())
                return subprocess.CompletedProcess(args, 0, json.dumps(config))

            with patch.object(sys, 'argv', ['deploy', str(manifest), '--layer-budget', str(plan),
                                            '--workdir', str(work)]), \
                 patch.object(deploy.subprocess, 'check_output', return_value=snapshot), \
                 patch.object(deploy, 'run', side_effect=command) as commands, \
                 patch.object(deploy, 'authorize_runtime', return_value={}), \
                 patch.object(deploy, 'review_runtime_scans', side_effect=scan), \
                 patch.object(capacity, 'check', return_value=([work, work], work, ordered, capacity.MARGIN, 0)), \
                 patch.object(capacity, 'check_remaining', return_value=(1, False)) as recheck, \
                 patch.object(deploy, 'check_space'), patch.object(deploy, 'verify_assets', return_value=[]):
                deploy.main()
            self.assertEqual([list(c.args[0]) for c in recheck.call_args_list], [['large', 'small'], ['small']])
            compose = [c.args for c in commands.call_args_list if c.args[:2] == ('docker', 'compose')]
            self.assertFalse(any('pull' in c for c in compose))
            up, = [c for c in compose if 'up' in c]
            self.assertEqual(up[up.index('--pull') + 1], 'never')
            self.assertIn('--wait', up)

    def test_scanner_mount_keeps_temporary_downloads_in_bounded_cache(self):
        flags = deploy.scanner_mount(Path('/dev/shm/private'))
        self.assertIn('--memory=6g', flags)
        self.assertIn('TMPDIR=/cache', flags)
        self.assertNotIn('--memory=6g', deploy.scanner_mount(Path('/tmp/private')))

    def test_mid_scan_disk_failure_stops_before_pull_even_in_break_glass(self):
        record = dict(images={}, break_glass=dict(enabled=True, actor='operator', reason='emergency example'))
        with tempfile.TemporaryDirectory() as tmp, patch.object(deploy, 'refresh_scanner_databases', return_value={}), \
             patch.object(deploy, 'policy_settings', return_value={'runtimeImageScanner': {'image': 'scanner'}}), \
             patch.object(deploy, 'run') as run:
            def block(image):
                raise ValueError('reserve')
            with self.assertRaisesRegex(ValueError, 'reserve'):
                deploy.review_runtime_scans({'services': {'app': {'image': 'img'}}}, record, {}, {}, None,
                                            Path(tmp)/'reports', guard=block)
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
