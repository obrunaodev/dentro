import hashlib
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.ingestion_discovery import retain_record
from app.ingestion_routes import capture_routes
from app.ingestion_storage import transaction
from app.worker import process_job
from collectors.protocols import parse_json
from collectors.registry import validate_source
from collectors.sources import archive_response
from test_ingestion_gazette import GazetteAssertions, edition_pdf
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class EditionAcquisitionAssertions:
    prepare = GazetteAssertions.prepare
    act = GazetteAssertions.act
    admission_job = AdmissionAssertions.job

    def edition_record(self, published='2026-11-04'):
        body = json.dumps({'items': [{'id': 'new-edition', 'title': 'Edicao oficial',
            'url': 'https://publisher.example.org/new-edition.pdf', 'date': published}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('edition_listing', body, digest)
        records, _ = parse_json(body, validate_source(self.entry['definition']), self.entry['definition']['url'])
        record = {**records[0], 'listing_evidence': {'url': self.entry['definition']['url'], 'sha256': digest, 'archive_key': archive}}
        with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_EXTRACTION': '0'}):
            self.repo.record_source_run(self.source, {'status': 'partial', 'checked_at': '2026-11-04T12:00:00+00:00',
                'metadata_only': True, 'observations': [record]})
        return record

    def execute(self, kinds):
        job = self.queue.claim(kinds, lease_seconds=150)
        self.assertIsNotNone(job)
        return process_job(self.repo, self.queue, job, '/unused/catalog.json')

    def test_official_edition_download_and_index_do_not_require_a_concurso_workspace(self):
        self.prepare([self.act()])
        record = self.edition_record()
        job = self.admission_job(record)
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'edition_inventoried')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_edition_requests').fetchone()[0], 1)
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([self.act('A2')])):
            self.assertEqual(self.execute(['ingestion_fetch']), 'succeeded')
        self.assertEqual(self.execute(['ingestion_materialize']), 'materialized')
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}):
            self.assertEqual(self.execute(['ingestion_gazette']), 'complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_admission' AND state='queued'").fetchone()[0], 1)
        self.assertEqual(self.execute(['ingestion_admission']), 'admitted')

    def test_known_edition_outside_window_is_retained_without_download(self):
        self.prepare([self.act()])
        record = self.edition_record('2020-01-01')
        job = self.admission_job(record)
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'outside_window')
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_edition_requests').fetchone()[0], 0)

    def test_revoked_publisher_cannot_download_through_an_edition_request(self):
        self.prepare([self.act()])
        record = self.edition_record()
        job = self.admission_job(record)
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'edition_inventoried')
        from app.source_registry import SourceRegistry
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.source)
        entry['authority_status'] = 'rejected'
        registry.revise(entry, entry['revision'], 'authority removed before download')
        with patch('app.ingestion_downloads.fetch', side_effect=AssertionError('Revoked source must not download')):
            self.assertEqual(self.execute(['ingestion_fetch']), 'superseded')


class EditionAcquisitionSqliteTest(EditionAcquisitionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class EditionAcquisitionPostgresTest(EditionAcquisitionSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
