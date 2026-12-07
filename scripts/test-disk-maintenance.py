#!/usr/bin/env python3
import datetime as dt
import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location('maintenance', Path(__file__).resolve().parents[1] / 'pipeline/demo-disk-maintenance.py')
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

class CleanupTests(unittest.TestCase):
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
