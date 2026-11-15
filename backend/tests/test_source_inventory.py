from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
from pathlib import Path
import tempfile
import unittest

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

    def test_rejected_provenance_rolls_back_without_changing_retained_inventory(self):
        self.repo.record_source_run('dynamic-source', self.result)
        tables = ('source_runs', 'source_observations', 'collection_resources', 'collection_manifests')
        with self.repo.connection() as db:
            before = {table: [dict(row) for row in db.execute('SELECT * FROM '+table)] for table in tables}
        for suffix in ('example', 'invalid'):
            bad = {**self.result, 'observations': [{'url': 'https://publisher.'+suffix+'/contest', 'title': 'Untrusted origin'}]}
            with self.subTest(suffix=suffix), self.assertRaisesRegex(ValueError, 'Invalid resource provenance URL'):
                self.repo.record_source_run('dynamic-source', bad)
            with self.repo.connection() as db:
                after = {table: [dict(row) for row in db.execute('SELECT * FROM '+table)] for table in tables}
            self.assertEqual(after, before)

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

    def test_metadata_root_is_pending_and_listing_completion_is_separate(self):
        result = resource_manifest({**self.result, 'metadata_only': True})
        self.assertIn('https://publisher.org.br/contest', result['pending_download_urls'])
        self.assertTrue(result['listing_complete'])
        self.assertFalse(result['collection_complete'])

    def test_search_coverage_reports_actual_periods_and_unchecked_sources(self):
        from app.search_coverage import search_coverage
        self.repo.record_source_run('dynamic-source', self.result)
        definitions = [{'id': 'dynamic-source'}, {'id': 'unchecked'}]
        result = search_coverage(self.repo, definitions)
        self.assertEqual((result['checked'], result['unchecked'], result['listing_complete']), (1, 1, 1))
        self.assertEqual(result['checks'][0]['window']['start_date'], '2021-11-01')
        self.assertFalse(result['national_coverage_verified'])
        self.repo.record_source_run('dynamic-source', {**self.result, 'status': 'failed', 'observations': []})
        result = search_coverage(self.repo, definitions)
        self.assertEqual((result['failed'], result['listing_complete']), (1, 0))

    def test_invalid_manifest_rolls_back_run_and_checkpoint_together(self):
        self.result['observations'][0]['document_inventory'][0]['url'] = 'https://127.0.0.1/private'
        with self.assertRaises(ValueError):
            self.repo.record_source_run('dynamic-source', self.result)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) AS n FROM source_runs').fetchone()['n'], 0)


class CandidateLedgerTest(unittest.TestCase):
    def test_exclusion_is_replaced_when_official_metadata_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = LocalRepository(str(Path(folder) / 'ledger.db'))
            item = {'url': 'https://publisher.org.br/contest', 'title': 'Concurso 01/2026',
                'contest_metadata': {'notice_id': '01/2026', 'status_text': 'Inscrições encerradas'}}
            result = {'status': 'partial', 'checked_at': '2026-11-01T12:00:00Z', 'observations': [item]}
            first = repo.record_source_run('archive', result)
            with repo.connection() as db:
                self.assertEqual(db.execute('SELECT action FROM contest_candidates').fetchone()['action'], 'exclude')
            item['contest_metadata']['status_text'] = 'Inscrições abertas'
            second = repo.record_source_run('archive', result)
            with repo.connection() as db:
                row = db.execute('SELECT * FROM contest_candidates').fetchone()
                self.assertEqual(row['action'], 'inspect')
                self.assertEqual(row['first_seen_run'], first)
                self.assertEqual(row['last_seen_run'], second)

    def test_delayed_old_processing_cannot_replace_a_newer_official_decision(self):
        with tempfile.TemporaryDirectory() as folder:
            repo = LocalRepository(str(Path(folder) / 'ledger.db'))
            item = {'url': 'https://publisher.org.br/contest', 'title': 'Concurso 01/2026',
                'contest_metadata': {'notice_id': '01/2026', 'status_text': 'Inscrições encerradas'}}
            fresh = repo.record_source_run('archive', {'status': 'partial', 'checked_at': '2026-11-01T12:00:00Z', 'observations': [item]})
            item['contest_metadata']['status_text'] = 'Inscrições abertas'
            repo.record_source_run('archive', {'status': 'partial', 'checked_at': '2026-11-01T11:00:00Z', 'observations': [item]})
            with repo.connection() as db:
                row = db.execute('SELECT action,last_seen_run FROM contest_candidates').fetchone()
                self.assertEqual(row['action'], 'exclude')
                self.assertEqual(row['last_seen_run'], fresh)
