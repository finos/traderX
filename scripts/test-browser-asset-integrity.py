#!/usr/bin/env python3
"""Exercise browser asset pinning and integrity rejection before extraction."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / 'pipeline/install-generated-api-explorer.sh').read_text()
FUNCTION = 'install_verified_browser_package() {' + SOURCE.split('install_verified_browser_package() {', 1)[1].split('\nif (( PUBSUB_INSPECTOR_ENABLED', 1)[0]


class BrowserAssetTests(unittest.TestCase):
    def exercise(self, disposition):
        package_name = "nats.ws"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / 'fixture.tgz'
            with tarfile.open(archive, 'w:gz') as tar:
                assets = [('esm/nats.js', b'export const fixture = true;'), ('LICENSE', b'Apache-2.0')]
                for name, content in assets:
                    item = tarfile.TarInfo('package/' + name)
                    item.size = len(content)
                    tar.addfile(item, io.BytesIO(content))
            integrity = 'sha512-' + base64.b64encode(hashlib.sha512(archive.read_bytes()).digest()).decode()
            policy = {'npm': {'browserAssets': {package_name: {'version': '1.30.3', 'integrity': integrity}}}}
            if disposition == 'missing':
                policy['npm']['browserAssets'] = {}
            elif disposition == 'mismatch':
                policy['npm']['browserAssets'][package_name]['integrity'] = 'sha512-' + base64.b64encode(b'0' * 64).decode()
            policy_path = root / 'policy.json'
            policy_path.write_text(json.dumps(policy))
            binary = root / 'bin'
            binary.mkdir()
            npm = binary / 'npm'
            npm.write_text('#!/bin/sh\nset -eu\n[ "$*" = "pack nats.ws@1.30.3 --ignore-scripts --silent" ]\ntouch "$NPM_MARKER"\ncp "$NPM_FIXTURE" package.tgz\necho package.tgz\n'.replace('nats.ws@', package_name + '@'))
            npm.chmod(0o755)
            explorer = root / 'api-explorer'
            explorer.mkdir()
            result = subprocess.run(['bash', '-eu', '-c', FUNCTION + '\ninstall_nats_ws_vendor'],
                                    env=dict(os.environ, ROOT=str(ROOT), EXPLORER_ROOT=str(explorer),
                                             TRADERX_DEPENDENCY_TARGETS_FILE=str(policy_path),
                                             PATH=str(binary) + os.pathsep + os.environ['PATH'],
                                             NPM_MARKER=str(root / 'npm-called'), NPM_FIXTURE=str(archive)),
                                    capture_output=True, text=True)
            vendor = explorer / 'vendor' / package_name
            if disposition == 'valid':
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((vendor / 'nats.js').read_bytes(), b'export const fixture = true;')
                self.assertEqual((vendor / 'LICENSE-nats.ws').read_bytes(), b'Apache-2.0')
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((vendor / 'nats.js').exists())
                if disposition == 'missing':
                    self.assertFalse((root / 'npm-called').exists())
                else:
                    self.assertIn('integrity mismatch', result.stderr)

    def test_valid_asset_preserves_bundle_and_license(self):
        self.exercise('valid')

    def test_swagger_assets_and_license_are_self_hosted_under_api_basepath(self):
        # Exercise the actual frozen build, including the resolved module graph.
        with tempfile.TemporaryDirectory() as tmp:
            explorer = Path(tmp)
            policy = ROOT / 'catalog/dependency-version-targets.json'
            subprocess.run(['bash', '-eu', '-c', FUNCTION + '\ninstall_swagger_ui_vendor'],
                           env=dict(os.environ, ROOT=str(ROOT), EXPLORER_ROOT=tmp,
                                    TRADERX_DEPENDENCY_TARGETS_FILE=str(policy)), check=True)
            vendor = explorer / 'vendor/swagger-ui-dist'
            for name in ('swagger-ui.css', 'swagger-ui-bundle.js', 'swagger-ui-standalone-preset.js'):
                self.assertIn('./vendor/swagger-ui-dist/' + name, SOURCE)
                self.assertTrue((vendor / name).is_file())
            self.assertNotIn('unpkg.com/swagger-ui-dist', SOURCE)
            for name in ('LICENSE', 'NOTICE', 'LICENSE-DOMPurify', 'swagger-ui-bundle.js.LEGAL.txt'):
                self.assertGreater((vendor / name).stat().st_size, 0)
            bundle = (vendor / 'swagger-ui-bundle.js').read_text()
            version = json.loads(policy.read_text())['npm']['browserAssets']['dompurify']['version']
            self.assertIn(version, bundle)
            self.assertNotIn('3.4.17', bundle)

    def test_mismatch_rejects_before_extracting(self):
        self.exercise('mismatch')

    def test_missing_policy_rejects_before_fetching(self):
        self.exercise('missing')


if __name__ == '__main__':
    unittest.main()
