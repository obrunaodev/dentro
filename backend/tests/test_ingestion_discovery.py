import os
import json
import unittest
from unittest.mock import patch

from app.ingestion_discovery import reserve_inspection, retain_record
from app.ingestion_routes import RouteChanged, capture_routes
from app.ingestion_storage import transaction
import test_ingestion_contracts as contracts


class DiscoveryAssertions:
    def record(self, kind='unresolved'):
        return {'record_key': 'native-one', 'record_type': kind, 'title': 'Edital 01/2026',
                'url': 'https://publisher.example.org/concursos/one', 'excerpt': 'Analista',
                'listing_evidence': {'archive_key': 'source/' + 'a' * 64, 'sha256': 'a' * 64}}

    def retain(self, item):
        with transaction(self.repo) as db:
            return retain_record(db, 'source', item)

    def inspection_job(self, revision=1):
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['shared-resources', 'source:source'], 'v2')
            self.queue.enqueue('ingestion_inspection', 'inspect:native-one', {'source_id': 'source',
                'record_key': 'native-one', 'record_revision': revision, '_ingestion_fence': fence}, transaction=db)
        return self.queue.claim(['ingestion_inspection'])

    def test_unchanged_record_keeps_its_spent_inspection_budget(self):
        item = self.record()
        self.retain(item)
        job = self.inspection_job()
        for _ in range(5):
            self.assertTrue(reserve_inspection(self.repo, job, item['record_key'], 1, {'page_fetches': 1})['allowed'])
        self.assertFalse(reserve_inspection(self.repo, job, item['record_key'], 1, {'page_fetches': 1})['allowed'])
        item['listing_evidence']['archive_key'] = 'source/' + 'b' * 64
        item['listing_evidence']['sha256'] = 'b' * 64
        item['original_published_at'] = None
        self.assertEqual(self.retain(item), 1)
        self.queue.finish(job)
        retry = self.inspection_job()
        result = reserve_inspection(self.repo, retry, item['record_key'], 1, {'page_fetches': 1})
        self.assertFalse(result['allowed'])
        self.assertEqual(result['budget']['page_fetches'], 5)

    def test_changed_semantic_input_has_a_new_budget_and_history(self):
        item = self.record()
        self.retain(item)
        job = self.inspection_job()
        reserve_inspection(self.repo, job, item['record_key'], 1, {'file_previews': 2, 'active_seconds': 120, 'depth': 2})
        self.assertFalse(reserve_inspection(self.repo, job, item['record_key'], 1, {'file_previews': 1})['allowed'])
        item['excerpt'] = 'Novo edital e cronograma oficialmente alterados'
        self.assertEqual(self.retain(item), 2)
        with self.assertRaises(RouteChanged):
            reserve_inspection(self.repo, job, item['record_key'], 1, {'page_fetches': 1})
        with self.assertRaises(RouteChanged):
            reserve_inspection(self.repo, job, item['record_key'], 2, {'page_fetches': 1})
        self.queue.finish(job)
        current = self.inspection_job(revision=2)
        self.assertTrue(reserve_inspection(self.repo, current, item['record_key'], 2, {'page_fetches': 1})['allowed'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_record_versions').fetchone()[0], 2)

    def test_navigation_cannot_own_a_workspace_or_document_inspection(self):
        item = self.record('listing')
        self.retain(item)
        job = self.inspection_job()
        with self.assertRaisesRegex(ValueError, 'Navigation'):
            reserve_inspection(self.repo, job, item['record_key'], 1, {'page_fetches': 1})
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT workspace_id FROM discovery_records').fetchone()[0])

    def test_malformed_or_unpinned_inspection_requests_are_rejected(self):
        item = self.record()
        self.retain(item)
        job = self.inspection_job()
        for increments in ({'page_fetches': True}, {'depth': -1}, {'arbitrary': 1}):
            with self.assertRaises(ValueError):
                reserve_inspection(self.repo, job, item['record_key'], 1, increments)
        wrong = {**job, 'payload': {**job['payload'], 'record_revision': True}}
        with self.assertRaises(RouteChanged):
            reserve_inspection(self.repo, wrong, item['record_key'], 1, {'page_fetches': 1})

    def test_source_run_persists_typed_records_without_old_attachment_jobs(self):
        items = [self.record('listing'), {**self.record(), 'record_key': 'another-act'}]
        for progressive in ('0', '1'):
            with patch.dict('os.environ', {'DENTRO_PROGRESSIVE_EXTRACTION': progressive, 'DENTRO_CONTEST_FIRST': '1'}):
                run = self.repo.record_source_run('source', {'status': 'partial', 'checked_at': '2026-11-04T12:00:00Z',
                    'metadata_only': True, 'observations': items})
            self.assertEqual(len(self.repo.source_observations(run)), 2 if progressive == '0' else 0)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM linked_resources').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_candidates').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_record_observations').fetchone()[0], 2)

    def test_observation_binding_rejects_a_different_source_or_record_revision(self):
        item = self.record()
        with transaction(self.repo) as db:
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                             ('another-source', 'partial', '2026-11-04T12:00:00Z', '{}')).lastrowid
            observation = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                                     (run, json.dumps(item))).fetchone()['id']
        with self.assertRaisesRegex(ValueError, 'another source'), transaction(self.repo) as db:
            retain_record(db, 'source', item, observation)
        changed = {**item, 'excerpt': 'A different semantic revision'}
        with self.assertRaisesRegex(ValueError, 'semantic record revision'), transaction(self.repo) as db:
            retain_record(db, 'another-source', changed, observation)


class IngestionDiscoveryTest(DiscoveryAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionDiscoveryPostgresTest(DiscoveryAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
