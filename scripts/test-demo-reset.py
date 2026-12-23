#!/usr/bin/env python3
"""Reset safety tests. Docker and the advanced host are never contacted."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'pipeline'))
import deployment_capacity as cap
import demo_reset as reset

spec = importlib.util.spec_from_file_location('deploy', ROOT / 'pipeline/deploy-verified-snapshot.py')
deploy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deploy)
GIB = cap.GIB
PG = reset.PG_VOLUME
RECORD = dict(state=reset.STATE_009, target=reset.TARGET, repository='finos/traderX')
CID = 'c'*64
IMAGE = 'sha256:' + 'd'*64
DIGEST = 'ghcr.io/finos/traderx-c2/database@' + IMAGE
MOUNT = dict(Type='volume', Name=PG, Destination='/var/lib/postgresql/data')
DB = dict(Id=CID, Image=IMAGE, Config={'Labels': {reset.LABEL+'project': reset.PROJECT,
          reset.LABEL+'service': 'database', reset.LABEL+'oneoff': 'False'}}, Mounts=[MOUNT])
PLAN = reset.Targets((CID,), ((IMAGE, (DIGEST,), ()),), ((PG, 'now'),), 2*GIB)


class ResetStagingTests(unittest.TestCase):
    def test_private_work_directory_is_on_the_expected_mount(self):
        workflow = (ROOT / '.github/workflows/redeploy-live-demo.yml').read_text()
        start = workflow.index('          remote_base=')
        end = workflow.index("          trap 'ssh", start)
        # Exercise the actual shell path selection and validation without SSH.
        script = 'set -eu\nssh() { echo "${!#}" >&2; echo "$reply"; }\n' + workflow[start:end]
        for reset, base in [('true', '/home/ec2-user'), ('false', '/tmp')]:
            path = base + '/traderx-deploy.AbCd0123'
            for reply in [path, '/other/traderx-deploy.AbCd0123', path + '/..', path + '; echo']:
                result = subprocess.run(['bash', '-c', script], capture_output=True, text=True,
                                        env=dict(FRESH_START=reset, TARGET='test', reply=reply))
                self.assertEqual(result.stderr.strip(), 'mktemp -d ' + base + '/traderx-deploy.XXXXXXXX')
                self.assertEqual(result.returncode == 0, reply == path)


class FreshStart(unittest.TestCase):
    def test_no_implicit_reset_or_override(self):
        reset.validate_request(RECORD, measured=True)
        for record in [dict(RECORD, state=cap.STATE_004), dict(RECORD, target='demo.traderx.finos.org'),
                       dict(RECORD, repository='other/repo'), dict(RECORD, break_glass={'enabled': True})]:
            with self.assertRaises(ValueError):
                reset.validate_request(record, measured=True)
        for params in [dict(measured=False), dict(measured=True, reclaim=True),
                       dict(measured=True, preflight=True), dict(measured=True, project='other')]:
            with self.assertRaises(ValueError):
                reset.validate_request(RECORD, **params)

    def test_reject_foreign_or_incomplete_project_and_mounts(self):
        with patch.object(reset, 'project_inventory') as inventory, patch.object(
                reset, 'volume_identity', return_value=(PG, 'now')), patch.object(reset, 'postgres_bytes'):
            for entries in [[DB, DB], [dict(DB, Config={})], [dict(DB, Mounts=[])],
                            [dict(DB, Mounts=[dict(MOUNT, Name='other')])],
                            [dict(DB, Mounts=[MOUNT, dict(MOUNT, Name='unrelated')])]]:
                inventory.return_value = (entries, [])
                with self.assertRaises(ValueError):
                    reset.targets(['database'])
            inventory.return_value = ([DB], [])
            with self.assertRaises(ValueError):
                reset.targets(['database', 'prometheus'])
            self.assertEqual(reset.targets(['database']).volumes, PLAN.volumes)

    def test_volume_must_be_local_and_owned(self):
        v = dict(Name=PG, Driver='local', Mountpoint='/var/lib/docker/volumes/' + PG + '/_data',
                 Labels={reset.LABEL+'project': reset.PROJECT}, CreatedAt='now')
        with patch.object(reset, 'output') as output:
            for bad in [dict(v, Labels={}), dict(v, Options={'type':'bind'}), dict(v, Driver='remote')]:
                output.return_value = json.dumps([bad])
                with self.assertRaises(ValueError):
                    reset.volume_identity(PG)
            identity = '8:111:-\n8:112:2026-01-01 23:04:05.000000000 +0000'
            output.side_effect = [json.dumps([v]), identity, json.dumps([dict(v, CreatedAt='later')]),
                                  identity, json.dumps([v]), identity.replace('112', '113')]
            initial = reset.volume_identity(PG)
            self.assertEqual(initial, reset.volume_identity(PG))
            self.assertNotEqual(initial, reset.volume_identity(PG))

    def test_detached_recovery_only_for_reviewed_database_and_snapshot(self):
        sha = 'a' * 40
        volume = (PG, 'identity')
        token = reset.fingerprint((reset.TARGET, sha, volume, 42))
        with patch.object(reset, 'project_inventory', return_value=([], [])) as inventory, patch.object(
                reset, 'output', return_value=PG + '\nunrelated') as output, patch.object(
                reset, 'volume_identity', return_value=volume) as identity, patch.object(
                reset, 'postgres_bytes', return_value=42) as size:
            plan = reset.targets(['database'], snapshot=sha, preview=True)
            self.assertEqual(plan, reset.Targets((), (), (volume,), 0))
            self.assertEqual(plan, reset.targets(['database'], snapshot=sha, resume=token))
            for other_sha, supplied in [(sha, None), ('b' * 40, token), (sha, 'f' * 64)]:
                with self.assertRaises(ValueError):
                    reset.targets(['database'], snapshot=other_sha, resume=supplied)
            size.return_value = 43
            with self.assertRaises(ValueError):
                reset.purge(plan, ['database'], Mock(), snapshot=sha, resume=token)
            size.return_value = 42
            identity.return_value = (PG, 'different')
            with self.assertRaises(ValueError):
                reset.purge(plan, ['database'], Mock(), snapshot=sha, resume=token)
            identity.return_value = volume
            inventory.return_value = ([DB], [])
            with self.assertRaises(ValueError):
                reset.targets(['database'], snapshot=sha, resume=token)
            inventory.return_value = ([], [])
            output.return_value = 'unrelated'
            with self.assertRaises(ValueError):
                reset.targets(['database'], snapshot=sha, resume=token)
            self.assertFalse(any('rm' in c.args for c in output.call_args_list))
            output.reset_mock()
            output.side_effect = [PG + '\nunrelated', '', 'unrelated']
            reset.purge(plan, ['database'], Mock(), snapshot=sha, resume=token)
            self.assertEqual([c.args for c in output.call_args_list if 'rm' in c.args],
                             [('docker', 'volume', 'rm', PG)])

    def test_empty_retry_never_adopts_detached_database(self):
        with patch.object(reset, 'project_inventory', return_value=([], [])), patch.object(reset, 'output') as output:
            output.return_value = PG
            with self.assertRaises(ValueError):
                reset.targets(['database'])
            output.return_value = 'unrelated'
            self.assertFalse(reset.targets(['database']).containers)

    def test_purge_uses_captured_ids_and_rechecks_before_database_removal(self):
        steps = []
        def command(*args):
            steps.append(args)
            if 'inspect' in args:
                return json.dumps([dict(Id=IMAGE, RepoDigests=[DIGEST])])
            return ''
        with patch.object(reset, 'targets', return_value=PLAN) as inventory, patch.object(
                reset, 'output', side_effect=command), patch.object(reset, 'volume_identity', return_value=(PG, 'now')):
            reset.purge(PLAN, ['database'], lambda: steps.append('check'))
            self.assertEqual(steps, [('docker','stop','--time','30',CID), ('docker','container','rm',CID),
                             ('docker','image','inspect',IMAGE), ('docker','image','rm','--no-prune',IMAGE),
                             'check', ('docker','volume','rm',PG), ('docker','volume','ls','-q')])
            steps.clear()
            with self.assertRaises(ValueError):
                reset.purge(PLAN, ['database'], Mock(side_effect=ValueError('actual space insufficient')))
            self.assertNotIn(('docker','volume','rm',PG), steps)
            steps.clear()
            inventory.return_value = None
            with self.assertRaises(ValueError):
                reset.purge(PLAN, ['database'], Mock())
            self.assertEqual(steps, [])

    def test_no_downtime_before_scanner_freshness_check(self):
        with tempfile.TemporaryDirectory() as d, patch.object(deploy, 'refresh_scanner_databases',
                side_effect=ValueError('stale')), patch.object(deploy, 'scan_infrastructure') as scan:
            before = Mock()
            with self.assertRaisesRegex(ValueError, 'stale'):
                deploy.review_runtime_scans({}, RECORD, {}, {}, None, Path(d)/'reports', before_pull=before)
            before.assert_not_called()
            scan.assert_not_called()

    def test_cold_install_requires_reserve_and_seed_space_even_if_cached(self):
        with tempfile.TemporaryDirectory() as d, patch.object(cap, 'check_remaining') as guard, patch.object(
                cap.os, 'statvfs') as fs, patch.object(cap, 'output', return_value='overlay2'), patch.object(
                cap, 'docker_mount', return_value=d), patch.object(cap, 'cache_location'), patch.object(
                cap, 'postgres_bytes') as backup:
            args = dict(RECORD, snapshot='sha', runtime_images={'compose/db': {'image':'db'}})
            layer = dict(packed=1, expanded=2*GIB, files=1, diff_id=IMAGE)
            images = {'db':[layer], 'scanner':[dict(layer,diff_id='sha256:'+'a'*64)]}
            params = (args, dict(snapshot='sha', images=images), 'scanner', Path(d), Path(d)/'reports')
            fs.return_value = Mock(f_frsize=4096, f_bavail=7*GIB//4096, f_files=0)
            with self.assertRaisesRegex(ValueError, 'insufficient projected'):
                cap.check(*params, reset=PLAN)
            guard.assert_not_called()
            fs.return_value.f_bavail = 8*GIB//4096
            *_, margin, backup_bytes = cap.check(*params, reset=PLAN)
            self.assertEqual(margin, cap.MARGIN + reset.SEED_BYTES)
            self.assertEqual(backup_bytes, 0)
            self.assertEqual(list(guard.call_args.args[0]), ['scanner'])
            backup.assert_not_called()


if __name__ == '__main__':
    unittest.main()
