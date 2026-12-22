#!/usr/bin/env python3
import datetime as dt
import json
from unittest.mock import patch
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('maintenance', Path(__file__).resolve().parents[1] / 'pipeline/demo-disk-maintenance.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class CleanupTests(unittest.TestCase):
    def test_preview_uses_protected_inventory_without_removing_images(self):
        images = [dict(Id=name, Size=100, RepoTags=['ghcr.io/finos/traderx-test:' + name],
                       Created='2020-01-01T00:00:00Z') for name in ('in-use', 'old')]
        with patch.object(m, 'protected_images', return_value={'in-use'}) as protect, patch.object(
                m, 'run', side_effect=['in-use old', json.dumps(images)]) as run:
            self.assertEqual(m.cleanup_preview([], Path('/audit')),
                             dict(available=True, eligible_images=1, logical_bytes=100))
            self.assertEqual([c.args[2] for c in run.call_args_list], ['ls', 'inspect'])
            protect.side_effect = ValueError('missing history')
            self.assertEqual(m.cleanup_preview([], Path('/audit')), dict(available=False))

    def test_only_old_unprotected_traderx_images(self):
        def image(i, repo='ghcr.io/finos/traderx-test', date='2026-01-01T00:00:00.123456789Z'):
            return {'Id': i, 'RepoTags': [repo + ':tag'], 'RepoDigests': [repo + '@sha256:' + i], 'Created': date}
        images = [image('old'), image('running'), image('rollback'), image('other', 'postgres'),
                  image('new', date='2026-12-07T00:00:00Z')]
        protected = {'running', 'ghcr.io/finos/traderx-test@sha256:rollback'}
        self.assertEqual(m.image_candidates(images, protected, dt.datetime(2026,12,7,tzinfo=dt.timezone.utc)), ['old'])

    def test_untagged_and_mixed_ownership_images_are_retained(self):
        images = [{'Id': 'x', 'RepoTags': [], 'RepoDigests': []},
                  {'Id': 'y', 'RepoTags': ['private:test', 'ghcr.io/finos/traderx-test:old']}]
        self.assertEqual(m.image_candidates(images, set(), dt.datetime.now(dt.timezone.utc)), [])

if __name__ == '__main__':
    unittest.main()
