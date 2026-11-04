import os
import unittest
from unittest.mock import patch

from app.ingestion_downloads import download_owned_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_routes import RouteChanged
from app.ingestion_workspace_text import owned_text_batch
from app.source_registry import SourceRegistry
from test_ingestion_downloads import DownloadsAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class OwnedTextAssertions:
    prepare = DownloadsAssertions.prepare
    record = DownloadsAssertions.record
    retain = DownloadsAssertions.retain
    job = DownloadsAssertions.job
    workspace = DownloadsAssertions.workspace
    pending = DownloadsAssertions.pending

    def test_accepted_pdf_pages_are_scoped_and_recheck_authority(self):
        _, job = self.pending()
        body = edition_pdf([['Concurso publico para cargos de tecnologia da informacao e desenvolvimento.',
                             'Edital de abertura com remuneracao de 12345 e requisitos especificos.']])
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            association = db.execute('SELECT id,workspace_id FROM contest_resources').fetchone()
        content = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        self.assertTrue(content['document_complete'])
        self.assertIn('12345', content['pages'][0]['text'])
        self.assertIsNone(content['next_after'])
        publisher = SourceRegistry(self.repo).get(self.source)
        publisher['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(publisher, publisher['revision'], 'publisher permission revoked')
        with self.assertRaises(RouteChanged):
            owned_text_batch(self.repo, association['workspace_id'], association['id'])

    def test_unqualified_storage_fixture_cannot_be_exposed_as_owned_text(self):
        self.version('fixture')
        association = self.associate()
        with self.assertRaisesRegex(ValueError, 'exact qualified'):
            owned_text_batch(self.repo, 'workspace', association)

    def test_partial_pdf_returns_bounded_pages_without_claiming_complete_extraction(self):
        _, job = self.pending()
        body = edition_pdf([['Concurso publico para cargos de tecnologia da informacao e desenvolvimento.',
                             'Edital de abertura com remuneracao de 12345 e requisitos especificos.']] * 10)
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            association = db.execute('SELECT id,workspace_id FROM contest_resources').fetchone()
        partial = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        self.assertFalse(partial['document_complete'])
        self.assertEqual([page['page'] for page in partial['pages']], [1])
        self.assertEqual(partial['next_after'], 8)
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        first = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        second = owned_text_batch(self.repo, association['workspace_id'], association['id'], after=first['next_after'])
        self.assertEqual([page['page'] for page in first['pages']], list(range(1, 9)))
        self.assertEqual([page['page'] for page in second['pages']], [9, 10])
        self.assertTrue(first['document_complete'])
        self.assertIsNone(second['next_after'])


class OwnedTextSqliteTest(OwnedTextAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class OwnedTextPostgresTest(OwnedTextAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate
