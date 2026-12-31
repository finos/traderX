#!/usr/bin/env python3
"""Regression tests for reviewed Maven and Grafana artifacts."""
import csv
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'pipeline'))
import runtime_image_security as runtime
import reviewed_java as java

EVIDENCE = ROOT / 'catalog/security/009'
TODAY = dt.date(2026, 12, 23)


class JavaScope(unittest.TestCase):
    def test_additional_scopes_match_all_and_only_reviewed_reports(self):
        extra = EVIDENCE.parent / '486'
        scopes = json.loads((extra / 'reviewed-states.json').read_text())
        self.assertEqual(scopes['expires'], java.PREVIOUS_EXPIRY.isoformat() + 'T00:00:00Z')
        with (extra / 'java-comparison.csv').open() as source:
            reports = {(r['State'], r['Service']) for r in csv.DictReader(source)
                       if r['Matches 009 visible hashes and advisories'] == 'True'}
        self.assertEqual(len(reports), 39)
        self.assertEqual({(state[:3], service) for state, scope in scopes['states'].items()
                          for service in scope['java']}, reports)
        self.assertEqual({state[:3] for state in scopes['states']},
                         {'007', '008', '010', '011', '012', '013', '014', '017'})

    def test_reviewed_pairs(self):
        path = EVIDENCE / 'java-evidence.csv'
        # Pin the reviewed hashes and CVE assignments independently of the generator.
        self.assertEqual(hashlib.sha256(path.read_bytes().replace(b'\r\n', b'\n')).hexdigest(),
                         '5e5cfd8a06ac5fe23645ddefe059452351df06be0809ebbda50c5c3bd15a45bb')
        with path.open() as source:
            rows = {r['JAR']: r for r in csv.DictReader(source)}
        self.assertEqual(len(rows), 16)
        self.assertEqual(sum(len(r['Advisories'].split(',')) for r in rows.values()), 20)
        with (EVIDENCE / 'java-ci.csv').open() as source:
            reports = list(csv.DictReader(source))
        self.assertEqual(len(reports), 20)
        self.assertEqual({r['Module'] for r in reports}, java.SERVICES)
        for report in reports:
            row = rows[report['JAR']]
            self.assertEqual(row['SHA-256'], report['SHA-256'])
            self.assertEqual(set(row['Advisories'].split(',')), set(map(str.strip, report['Reported advisories'].split(','))))
        self.assertEqual(java.EXPIRES, dt.date(2027, 1, 30))

    def test_rules_require_both_hashes_and_expire(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / '.github').mkdir()
            (root / 'ci').mkdir()
            (root / '.github/gradle-cve-ignore-list.xml').write_text(f'<suppressions xmlns="{java.NS}"/>')
            state = root / 'ci/state-metadata.json'
            state.write_text(json.dumps({'stateId': java.STATE}))
            libs = root / 'account-service/build/libs'
            libs.mkdir(parents=True)
            with zipfile.ZipFile(libs / 'app.jar', 'w') as jar:
                jar.writestr('BOOT-INF/lib/reviewed.jar', b'test')
            output = root / 'rules.xml'
            sha1, sha256 = hashlib.sha1(b'test').hexdigest(), hashlib.sha256(b'test').hexdigest()
            for first, second in [('0' * 40, sha256), (sha1, '0' * 64), (sha1, sha256)]:
                (root / 'ci/java-evidence.csv').write_text(
                    f'JAR,SHA-1,SHA-256,Advisories\nreviewed.jar,{first},{second},CVE-2026-54285\n')
                if first != sha1 or second != sha256:
                    with self.assertRaises(ValueError):
                        java.prepare(root, 'account-service', output, TODAY)
            java.prepare(root, 'account-service', output, TODAY)
            rule, = ET.parse(output).getroot()
            self.assertEqual(rule.attrib, {'until': '2027-01-30Z'})
            self.assertEqual([e.tag.split('}')[-1] for e in rule], ['notes', 'sha1', 'cve'])
            self.assertEqual((rule[1].text, rule[2].text), (sha1, 'CVE-2026-54285'))
            for module, date in [('account-service', java.EXPIRES), ('database', TODAY)]:
                java.prepare(root, module, output, date)
                self.assertEqual(len(ET.parse(output).getroot()), 0)
            scopes = (EVIDENCE.parent / '486/reviewed-states.json').read_text()
            (root / 'ci/reviewed-states.json').write_text(scopes)
            for name in json.loads(scopes)['states']:
                state.write_text(json.dumps(dict(stateId=name)))
                java.prepare(root, 'account-service', output, TODAY)
                self.assertEqual(len(ET.parse(output).getroot()), 1)
                java.prepare(root, 'account-service', output, dt.date(2026, 12, 31))
                expected = 1 if name[:3] in {'007', '008'} else 0
                self.assertEqual(len(ET.parse(output).getroot()), expected, name)
                java.prepare(root, 'account-service', output, java.EXPIRES)
                self.assertEqual(len(ET.parse(output).getroot()), 0)
            state.write_text('{"stateId":"other"}')
            java.prepare(root, 'account-service', output, TODAY)
            self.assertEqual(len(ET.parse(output).getroot()), 0)


class GrafanaScope(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads((EVIDENCE.parent / 'state-009-grafana-fixed-findings.json').read_text())
        self.proof = json.loads((EVIDENCE / 'grafana-evidence.json').read_text())
        self.snapshot = 'b' * 40
        self.meta = {'stateId': java.STATE, 'modules': {'docker': [
            dict(imageName='grafana', directory='order-management-matcher/runtime-images/grafana',
                 dockerfile='Dockerfile.compose')]}}
        repo = self.policy['repository']
        # A fresh build has a different index from the evidence snapshot.
        manifest = json.dumps({'schemaVersion': 2, 'manifests': [
            dict(platform=dict(os='linux', architecture='amd64'), digest='sha256:' + 'e' * 64)]})
        self.record = dict(key='compose/grafana', source=repo + ':' + self.snapshot,
                           platform='linux/amd64', image=repo + '@sha256:' + 'e' * 64,
                           index_image=repo + '@sha256:' + hashlib.sha256(manifest.encode()).hexdigest(),
                           index_manifest=manifest)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.recipe = self.root / self.policy['recipe']
        self.recipe.parent.mkdir(parents=True)
        self.recipe.write_text('FROM ' + self.policy['base'] + '\nUSER root\n'
                               'RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y '
                               '&& rm -rf /var/lib/apt/lists/*\nUSER 472\n')
        self.now = dt.datetime(2026, 12, 23, tzinfo=dt.timezone.utc)

    def bind(self, **kwargs):
        return runtime.grafana_policy(self.policy, self.record, self.meta, self.snapshot, **kwargs)

    def test_only_published_007_and_012_use_their_own_runtime_keys(self):
        ci = self.root / 'ci'
        ci.mkdir()
        scopes = (EVIDENCE.parent / '486/reviewed-states.json').read_text()
        (ci / 'reviewed-states.json').write_text(scopes)
        (ci / 'state-009-grafana-fixed-findings.json').write_text(json.dumps(self.policy))
        for state in json.loads(scopes)['states']:
            policy = runtime.reviewed_grafana(self.root, state, 'published')
            if state.startswith('008-'):
                local = runtime.reviewed_grafana(self.root, state, 'local')
                self.assertEqual(local['expires'], '2027-01-30T00:00:00Z')
                self.assertNotIn('repository', local)
            if state[:3] not in ('007', '012'):
                self.assertIsNone(policy)
                continue
            expected = '2027-01-30' if state.startswith('007-') else '2026-12-30'
            self.assertEqual(policy['expires'], expected + 'T00:00:00Z')
            self.assertIsNone(runtime.reviewed_grafana(self.root, state, 'local'))
            ns = 'c1' if state.startswith('007-') else 'c3'
            repo = 'ghcr.io/finos/traderx-' + ns + '/grafana'
            key = 'compose/grafana' if ns == 'c1' else 'traderx/Deployment/grafana/spec/template/spec/containers/grafana'
            self.meta['stateId'] = state
            self.meta['modules']['docker'][0]['directory'] = str(Path(policy['recipe']).parent)
            target = self.root / policy['recipe']
            target.parent.mkdir(parents=True)
            target.write_bytes(self.recipe.read_bytes())
            record = {k: v.replace(self.policy['repository'], repo) for k, v in self.record.items()}
            record['key'] = key
            with patch.object(runtime, 'executable_digest', return_value=self.proof['binary_sha256']):
                bound = runtime.grafana_policy(policy, record, self.meta, self.snapshot, root=self.root)
            self.assertEqual(bound['image'], record['index_image'])
            self.assertEqual(bound, runtime.grafana_policy(policy, record, self.meta, self.snapshot))
            for change in [dict(key='compose/other'), dict(source=self.record['source'])]:
                self.assertIsNone(runtime.grafana_policy(policy, record | change, self.meta, self.snapshot))

    def test_ci_lock_and_host_require_matching_proof(self):
        with self.assertRaises(ValueError):
            self.bind()
        with patch.object(runtime, 'executable_digest', return_value=self.proof['binary_sha256']) as digest:
            policy = self.bind(root=self.root)
            self.assertEqual(policy, self.bind())
            self.assertEqual(policy, self.bind(host=True))
            self.assertEqual(digest.call_count, 2)
            digest.return_value = 'sha256:' + '0' * 64
            for context in [dict(host=True), dict(root=self.root)]:
                with self.assertRaises(ValueError):
                    self.bind(**context)
        self.recipe.write_text('FROM other\n')
        with self.assertRaisesRegex(ValueError, 'Dockerfile'):
            self.bind(root=self.root)
        proof = self.record['grafana_proof']
        for key in proof:
            self.record['grafana_proof'] = dict(proof, **{key: 'changed'})
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.bind()
        self.record['grafana_proof'] = proof
        self.meta['stateId'] = 'other'
        self.assertIsNone(self.bind())
        self.meta['stateId'] = java.STATE
        self.record['image'] = self.proof['image']
        with self.assertRaises(ValueError):
            self.bind()

    def test_only_reviewed_high_findings_on_the_exact_executable(self):
        with patch.object(runtime, 'executable_digest', return_value=self.proof['binary_sha256']):
            policy = self.bind(root=self.root)
        self.assertEqual(policy['fixed_findings'], {k: v['fix'] for k, v in self.proof['fixes'].items()})
        self.assertEqual(policy['source_commit'], self.proof['revision'])
        self.assertEqual(policy['expires'], '2027-01-30T00:00:00Z')
        index = self.record['index_image']
        finding = dict(Target=self.proof['binary'], Type='gobinary', Severity='HIGH',
                       PkgName='github.com/grafana/tempo', InstalledVersion=self.proof['version'])
        for cve in self.proof['fixes']:
            finding['VulnerabilityID'] = cve
            self.assertTrue(runtime.accepted_disposition(finding, index, policy, self.now))
        self.assertFalse(runtime.accepted_disposition(finding, index, self.policy, self.now))
        for key in finding:
            changed = dict(finding, **{key: 'CRITICAL' if key == 'Severity' else 'other'})
            self.assertFalse(runtime.accepted_disposition(changed, index, policy, self.now))
        for change in [dict(approved=False), dict(expires=self.now.isoformat())]:
            with self.assertRaises(ValueError):
                runtime.accepted_disposition(finding, index, dict(policy, **change), self.now)


if __name__ == '__main__':
    unittest.main()
