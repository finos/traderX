#!/usr/bin/env python3
"""Regression tests for API explorer static contract route prefixes.

Reference Data has no runtime OpenAPI spec, so the explorer serves its static
contract. Without a `servers` entry, Swagger UI "Try it out" calls the edge root
(e.g. /stocks) and receives the web UI's index.html instead of stock data.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / 'pipeline/install-generated-api-explorer.sh'
VALIDATOR = ROOT / 'pipeline/validate-generated-api-explorer-contracts.sh'
STATE_ID = '004-containerized-compose-runtime'
PROCESS_STATE_IDS = (
    '001-baseline-uncontainerized-parity',
    '002-edge-proxy-uncontainerized',
    '003-agentic-harness-foundation',
)
EDGE_SPEC = ROOT / 'specs/002-edge-proxy-uncontainerized'
CATALOG = json.loads((ROOT / 'catalog/state-catalog.json').read_text())['apiCatalog']


def catalog_step_source():
    """The installer's real catalog/contract step (the node heredoc that reads state-catalog.json)."""
    text = INSTALLER.read_text()
    for chunk in text.split("node <<'NODE'\n")[1:]:
        body = chunk.split('\nNODE\n', 1)[0]
        if "'state-catalog.json'" in body:
            return body
    raise AssertionError('catalog step not found in install-generated-api-explorer.sh')


def server_blocks(text):
    return [line for line in text.splitlines() if line.rstrip() == 'servers:']


def run_catalog_step(target, root=ROOT, components=None, state_id=STATE_ID):
    explorer = target / 'api-explorer'
    (explorer / 'contracts').mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, ROOT=str(root), STATE_ID=state_id, TARGET_ROOT=str(target),
               EXPLORER_ROOT=str(explorer), PUBSUB_INSPECTOR_ENABLED='0')
    if components is not None:
        env['COMPONENTS_ROOT'] = str(components)
    subprocess.run(['node'], input=catalog_step_source(), text=True, env=env, check=True, capture_output=True)
    return explorer


def make_target(tmp, service_ids):
    target = Path(tmp) / 'target-generated'
    for service_id in service_ids:
        (target / service_id).mkdir(parents=True)
    return target


def make_components(tmp, service_ids):
    """Uncontainerized states generate each service as a spec-first component."""
    components = Path(tmp) / 'components'
    for service_id in service_ids:
        (components / f'{service_id}-specfirst').mkdir(parents=True)
    return components


def run_validator(target, components, state_id=STATE_ID):
    return subprocess.run(['bash', str(VALIDATOR), state_id, str(target), str(components)],
                          text=True, capture_output=True)


class StaticContractServersTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.target = make_target(self.tmp, [s['id'] for s in CATALOG['services']])

    def tearDown(self):
        self._tmp.cleanup()

    def test_reference_data_contract_declares_route_prefix(self):
        explorer = run_catalog_step(self.target)
        contract = (explorer / 'contracts/reference-data-openapi.yaml').read_text()
        self.assertEqual(len(server_blocks(contract)), 1, contract)
        self.assertIn('servers:\n- url: /reference-data\n', contract)
        catalog = json.loads((explorer / 'catalog.json').read_text())
        entry = next(s for s in catalog['services'] if s['id'] == 'reference-data')
        self.assertEqual(entry['runtimeBasePath'], '/reference-data')
        self.assertIsNone(entry['runtimeSpecPath'])

    def test_rerunning_installer_does_not_duplicate_servers_block(self):
        explorer = run_catalog_step(self.target)
        first = (explorer / 'contracts/reference-data-openapi.yaml').read_text()
        run_catalog_step(self.target)
        second = (explorer / 'contracts/reference-data-openapi.yaml').read_text()
        self.assertEqual(first, second)
        self.assertEqual(len(server_blocks(second)), 1)

    def test_source_contract_with_servers_is_not_given_a_second_block(self):
        fixture_root = Path(self.tmp) / 'fixture-root'
        contract = fixture_root / 'contracts/static.yaml'
        contract.parent.mkdir(parents=True)
        source = 'openapi: 3.0.0\nservers:\n- url: /already-declared\npaths: {}\n'
        contract.write_text(source)
        (fixture_root / 'catalog').mkdir()
        (fixture_root / 'catalog/state-catalog.json').write_text(json.dumps({'apiCatalog': {
            'mountPath': '/api/docs',
            'services': [{'id': 'static', 'runtimeBasePath': '/static', 'contractPath': 'contracts/static.yaml'}],
        }}))
        target = make_target(self.tmp + '/fixture', [])
        explorer = run_catalog_step(target, root=fixture_root)
        self.assertEqual((explorer / 'contracts/static-openapi.yaml').read_text(), source)

    def test_contracts_for_services_with_runtime_specs_are_unchanged(self):
        explorer = run_catalog_step(self.target)
        runtime = [s for s in CATALOG['services'] if s.get('runtimeSpecPath') and s.get('contractPath')]
        self.assertTrue(runtime, 'expected catalog services with runtime specs')
        for service in runtime:
            with self.subTest(service=service['id']):
                copied = (explorer / f"contracts/{service['id']}-openapi.yaml").read_bytes()
                self.assertEqual(copied, (ROOT / service['contractPath']).read_bytes())

    def test_final_check_covers_every_served_explorer_copy(self):
        explorer = run_catalog_step(self.target)
        components = Path(self.tmp) / 'components'
        served = {
            'Compose ingress': self.target / 'ingress/api-explorer',
            'edge proxy component': components / 'edge-proxy-specfirst/api-explorer',
        }
        (self.target / 'kubernetes-runtime').mkdir()
        for copy in served.values():
            shutil.copytree(explorer, copy)

        result = run_validator(self.target, components)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('3 served copies', result.stdout)

        # A later overlay restoring the raw upstream contract must be caught, per copy.
        raw = (ROOT / 'specs/001-baseline-uncontainerized-parity/contracts/reference-data/openapi.yaml').read_text()
        for label, copy in {**served, 'api-explorer (Kubernetes image source)': explorer}.items():
            with self.subTest(copy=label):
                contract = copy / 'contracts/reference-data-openapi.yaml'
                good = contract.read_text()
                contract.write_text(raw)
                result = run_validator(self.target, components)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f'{label}: reference-data contract must declare exactly one servers block', result.stderr)
                contract.write_text(good.replace('paths:', 'servers:\n- url: /reference-data\npaths:', 1))
                self.assertNotEqual(run_validator(self.target, components).returncode, 0)
                contract.write_text(good)

    def test_final_check_rejects_catalog_without_reference_data_prefix(self):
        explorer = run_catalog_step(self.target)
        catalog_file = explorer / 'catalog.json'
        catalog = json.loads(catalog_file.read_text())
        for entry in catalog['services']:
            if entry['id'] == 'reference-data':
                entry['runtimeBasePath'] = None
        catalog_file.write_text(json.dumps(catalog))
        result = run_validator(self.target, Path(self.tmp) / 'components')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('reference-data runtimeBasePath is null, expected /reference-data', result.stderr)


class UncontainerizedServiceDiscoveryTests(unittest.TestCase):
    """States 001-003 keep their services in components/*-specfirst, not under the target root (#502)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.service_ids = [s['id'] for s in CATALOG['services']]
        self.target = make_target(self.tmp, [])
        self.components = make_components(self.tmp, self.service_ids)

    def tearDown(self):
        self._tmp.cleanup()

    def test_catalog_lists_services_generated_as_components(self):
        explorer = run_catalog_step(self.target, components=self.components, state_id=PROCESS_STATE_IDS[1])
        catalog = json.loads((explorer / 'catalog.json').read_text())
        self.assertEqual([s['id'] for s in catalog['services']], self.service_ids)
        with_contract = [s['id'] for s in CATALOG['services']
                         if s.get('contractPath') and (ROOT / s['contractPath']).exists()]
        self.assertTrue(with_contract, 'expected catalog services with a contract')
        for service_id in with_contract:
            with self.subTest(service=service_id):
                self.assertTrue((explorer / f'contracts/{service_id}-openapi.yaml').exists())

    def test_catalog_skips_services_that_were_not_generated(self):
        shutil.rmtree(self.components / 'people-service-specfirst')
        explorer = run_catalog_step(self.target, components=self.components, state_id=PROCESS_STATE_IDS[1])
        catalog = json.loads((explorer / 'catalog.json').read_text())
        self.assertNotIn('people-service', [s['id'] for s in catalog['services']])
        self.assertEqual(len(catalog['services']), len(self.service_ids) - 1)

    def test_each_process_state_discovers_components(self):
        for state_id in PROCESS_STATE_IDS:
            with self.subTest(state=state_id):
                explorer = run_catalog_step(self.target, components=self.components, state_id=state_id)
                catalog = json.loads((explorer / 'catalog.json').read_text())
                self.assertEqual([s['id'] for s in catalog['services']], self.service_ids)

    def test_mixed_layout_only_counts_the_layout_of_the_state(self):
        # Each layout is missing one service that the other one still has.
        target = make_target(self.tmp + '/mixed', [i for i in self.service_ids if i != 'people-service'])
        shutil.rmtree(self.components / 'account-service-specfirst')
        for state_id, missing in ((STATE_ID, 'people-service'), (PROCESS_STATE_IDS[2], 'account-service')):
            with self.subTest(state=state_id):
                explorer = run_catalog_step(target, components=self.components, state_id=state_id)
                catalog = json.loads((explorer / 'catalog.json').read_text())
                self.assertEqual([s['id'] for s in catalog['services']],
                                 [i for i in self.service_ids if i != missing])
                result = run_validator(target, self.components, state_id)
                self.assertEqual(result.returncode, 0, result.stderr)

                (explorer / 'catalog.json').write_text(json.dumps({'services': []}))
                result = run_validator(target, self.components, state_id)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn(f'does not list {missing}', result.stderr)

    def test_target_root_services_are_still_found_without_components(self):
        target = make_target(self.tmp + '/compose', self.service_ids)
        explorer = run_catalog_step(target, components=self.tmp + '/no-components')
        catalog = json.loads((explorer / 'catalog.json').read_text())
        self.assertEqual([s['id'] for s in catalog['services']], self.service_ids)

    def test_final_check_rejects_an_empty_catalog_when_services_were_generated(self):
        explorer = run_catalog_step(self.target, components=self.components, state_id=PROCESS_STATE_IDS[1])
        served = self.components / 'edge-proxy-specfirst/api-explorer'
        shutil.copytree(explorer, served)
        self.assertEqual(run_validator(self.target, self.components, PROCESS_STATE_IDS[1]).returncode, 0)

        (served / 'catalog.json').write_text(json.dumps({'services': []}))
        result = run_validator(self.target, self.components, PROCESS_STATE_IDS[1])
        self.assertNotEqual(result.returncode, 0)
        for service_id in self.service_ids:
            self.assertIn(f'edge proxy component: catalog does not list {service_id}', result.stderr)

    def test_final_check_accepts_an_empty_catalog_when_no_services_were_generated(self):
        components = Path(self.tmp) / 'no-services'
        explorer = run_catalog_step(self.target, components=components, state_id=PROCESS_STATE_IDS[1])
        shutil.copytree(explorer, components / 'edge-proxy-specfirst/api-explorer')
        catalog = json.loads((explorer / 'catalog.json').read_text())
        self.assertEqual(catalog['services'], [])
        result = run_validator(self.target, components, PROCESS_STATE_IDS[1])
        self.assertEqual(result.returncode, 0, result.stderr)


class EdgeProxyExplorerTests(unittest.TestCase):
    """States 002 and 003 serve the explorer through the edge proxy."""

    def test_every_advertised_runtime_spec_has_an_edge_route(self):
        patch = (EDGE_SPEC / 'generation/patches/0001-state-overlay.patch').read_text()
        section = patch.split('+++ b/edge-proxy-specfirst/config/routes.json\n', 1)[1].split('\ndiff --git ', 1)[0]
        generated = json.loads('\n'.join(line[1:] for line in section.splitlines() if line.startswith('+')))
        documented = json.loads((EDGE_SPEC / 'system/edge-routing.json').read_text())
        self.assertEqual(generated, documented)

        prefixes = [route['prefix'] for route in generated['apiRoutes']]
        for service in CATALOG['services']:
            # Order Matcher first appears in state 009.
            if service['id'] == 'order-matcher' or not service.get('runtimeSpecPath'):
                continue
            with self.subTest(service=service['id']):
                self.assertTrue(any(service['runtimeSpecPath'].startswith(p + '/') for p in prefixes))

    def test_edge_server_leaves_the_trailing_slash_to_express_static(self):
        server = INSTALLER.read_text().split('cat > "${edge_server}" <<\'EOF\'\n', 1)[1].split('\nEOF\n', 1)[0]
        self.assertIn("app.use('/api/docs', express.static(apiExplorerDir));", server)
        self.assertNotIn("app.get('/api/docs'", server)


if __name__ == '__main__':
    unittest.main()
