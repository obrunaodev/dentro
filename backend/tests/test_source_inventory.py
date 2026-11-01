import json
from pathlib import Path
import tempfile
import unittest

from app.repository import LocalRepository
from app.source_inventory import resource_manifest


class SourceInventoryTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repo = LocalRepository(str(Path(self.folder.name) / 'inventory.sqlite'))
        self.result = {'source': 'dynamic-source', 'status': 'partial', 'checked_at': '2026-11-01T12:00:00Z',
            'sweep_complete': False, 'search_batch': {'pages': [], 'listing_complete': True,
                'start_date': '2021-11-01', 'end_date': '2026-11-01', 'next_cursor': None},
            'observations': [{'url': 'https://publisher.org.br/contest', 'title': 'Concurso público',
                'document_inventory': [{'url': 'https://publisher.org.br/notice.pdf', 'kind': 'edital'}]}]}

    def test_expected_attachment_remains_pending_until_downloaded(self):
        pending = resource_manifest(self.result)
        self.assertEqual(pending['pending_download_urls'], ['https://publisher.org.br/notice.pdf'])
        self.assertTrue(pending['listing_complete'])
        self.assertFalse(pending['collection_complete'])
        self.result['observations'][0]['documents'] = [{'url': 'https://publisher.org.br/notice.pdf',
            'sha256': 'a' * 64, 'archive_key': 'source/' + 'a' * 64, 'pages': [], 'status': 'pending'}]
        self.assertEqual(resource_manifest(self.result)['pending_download_urls'], [])

    def test_failed_later_run_never_deletes_previously_observed_resource(self):
        first = self.repo.record_source_run('dynamic-source', self.result)
        second = self.repo.record_source_run('dynamic-source', {**self.result, 'status': 'failed', 'observations': []})
        with self.repo.connection() as db:
            resources = [dict(row) for row in db.execute('SELECT * FROM collection_resources')]
            manifests = [dict(row) for row in db.execute('SELECT * FROM collection_manifests ORDER BY run_id')]
        self.assertEqual(len(resources), 2)
        self.assertTrue(all(row['first_seen_run'] == first == row['last_seen_run'] for row in resources))
        self.assertEqual([row['run_id'] for row in manifests], [first, second])
        self.assertFalse(json.loads(manifests[1]['payload'])['collection_complete'])

    def test_resource_identity_is_independent_of_research_configuration(self):
        first = resource_manifest(self.result)['resources']
        second = resource_manifest({**self.result, 'source': 'other-user-query'})['resources']
        self.assertEqual([row['id'] for row in first], [row['id'] for row in second])

    def test_invalid_manifest_rolls_back_run_and_checkpoint_together(self):
        self.result['observations'][0]['document_inventory'][0]['url'] = 'https://127.0.0.1/private'
        with self.assertRaises(ValueError):
            self.repo.record_source_run('dynamic-source', self.result)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) AS n FROM source_runs').fetchone()['n'], 0)
