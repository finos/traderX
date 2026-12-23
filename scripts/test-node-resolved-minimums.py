#!/usr/bin/env python3
import importlib.util
import json
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / 'pipeline/validate-node-resolved-minimums.py'
spec = importlib.util.spec_from_file_location('minimums', path)
minimums = importlib.util.module_from_spec(spec)
spec.loader.exec_module(minimums)


class MinimumTests(unittest.TestCase):
    def test_catalog_rejects_stale_nested_web_dependencies(self):
        policy = json.loads((path.parents[1] / 'catalog/dependency-version-targets.json').read_text())['npm']
        self.assertNotIn('ws', policy['overrides'])
        for name, stale, fixed in [('ws', '8.21.3', '8.23.0'),
                                   ('domutils', '3.2.2', '4.1.0'),
                                   ('domutils', '4.0.2', '4.1.0')]:
            with self.subTest(name=name, stale=stale):
                nested = f'node_modules/parent/node_modules/{name}'
                lock = {'packages': {f'node_modules/{name}': {'version': fixed},
                                     nested: {'version': stale}}}
                with self.assertRaisesRegex(ValueError, nested):
                    minimums.validate(lock, policy['resolvedMinimums'])
                lock['packages'][nested]['version'] = fixed
                minimums.validate(lock, policy['resolvedMinimums'])

    def test_nested_stale_resolution_is_rejected(self):
        lock = {'packages': {'node_modules/engine.io': {'version': '6.6.13'},
            'node_modules/karma/node_modules/engine.io': {'version': '6.6.12'}}}
        with self.assertRaises(ValueError):
            minimums.validate(lock, {'engine.io': '6.6.13'})

    def test_patched_stable_versions_pass(self):
        for version in ['6.6.13', '6.6.14', '6.7.0']:
            minimums.validate({'packages': {'node_modules/engine.io': {'version': version}}}, {'engine.io': '6.6.13'})

    def test_middleware_minimum_only_applies_to_the_3x_line(self):
        policy = {'http-proxy-middleware@3': '3.0.11'}
        lock = {'packages': {'node_modules/http-proxy-middleware': {'version': '2.0.12'},
                             'node_modules/foo/node_modules/http-proxy-middleware': {'version': '3.0.11'}}}
        minimums.validate(lock, policy)
        lock['packages']['node_modules/foo/node_modules/http-proxy-middleware']['version'] = '3.0.7'
        with self.assertRaises(ValueError):
            minimums.validate(lock, policy)

    def test_unverifiable_and_prerelease_versions_fail_closed(self):
        for version in [None, '6.6.13-beta.1', 'latest', 'file:../engine']:
            with self.assertRaises(ValueError):
                minimums.validate({'packages': {'node_modules/engine.io': {'version': version}}}, {'engine.io': '6.6.13'})
        with self.assertRaises(ValueError):
            minimums.validate({}, {'engine.io': '6.6.13'})


if __name__ == '__main__':
    unittest.main()
