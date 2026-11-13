"""Reader fixtures must await native evidence without skipping delayed or partial work."""
import hashlib
import json
import os
import time
import unittest
from unittest.mock import patch

from app.document_pipeline import stored_document
from app.ingestion_downloads import download_owned_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_resource_handoffs import materialize_resource
from native_fixture import extract_native_fixture
from test_ingestion_gazette import edition_pdf
from test_ingestion_validated_pages import select_pages
import test_document_validation_status as progress
import test_ingestion_contracts as contracts


class NativeFixtureTest(unittest.TestCase):
    setUp=progress.DocumentProgressTest.setUp
    repository=contracts.IngestionContractsTest.repository
    prepare=progress.DocumentProgressTest.prepare
    record=progress.DocumentProgressTest.record
    retain=progress.DocumentProgressTest.retain
    job=progress.DocumentProgressTest.job
    pending=progress.DocumentProgressTest.pending

    def pending_pdf(self,total):
        _,job=self.pending()
        body=edition_pdf([['Concurso publico para cargos de tecnologia da informacao.',
            'Edital de abertura com remuneracao de 12345 e requisitos especificos.']]*total)
        with patch('app.ingestion_downloads.fetch',return_value=body):
            download_owned_resource(self.repo,job)
        materialize_resource(self.repo,self.queue.claim(['ingestion_materialize']))
        return hashlib.sha256(body).hexdigest()

    def test_scheduled_continuation_is_not_mistaken_for_finished_extraction(self):
        digest=self.pending_pdf(3)
        reconcile_pdf(self.repo,self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=? WHERE kind='ingestion_reconcile'",(int(time.time())+2,))
        for _ in range(3):
            self.assertIsNone(self.queue.claim(['ingestion_reconcile']))
        extract_native_fixture(self.repo,self.queue,digest,3)
        select_pages(self.repo,[(number,'native') for number in range(1,4)],digest)
        with self.repo.connection() as db:
            db.execute('UPDATE document_page_versions SET validation=? WHERE digest=?',
                (json.dumps({'accepted':False}),digest))
            db.execute('DELETE FROM document_processing WHERE digest=?',(digest,))
        with patch('app.pdf_refresh._extract_archive',side_effect=AssertionError('Read invoked extraction')):
            result=stored_document(self.repo,digest)
        self.assertEqual([page['page'] for page in result['pages']],[1,2,3])
        self.assertEqual(result['status'],'extracted')

    def test_configured_small_batches_can_require_more_than_three_turns(self):
        digest=self.pending_pdf(6)
        with self.repo.connection() as db:
            policy=json.loads(db.execute('SELECT payload FROM ingestion_processing_policy WHERE id=1').fetchone()[0])
            policy['native_pages']=1
            db.execute('UPDATE ingestion_processing_policy SET payload=? WHERE id=1',(json.dumps(policy),))
        extract_native_fixture(self.repo,self.queue,digest,6)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions WHERE digest=?',(digest,)).fetchone()[0],6)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0],6)

    def test_terminal_failure_is_reported_without_recreating_work(self):
        digest=self.pending_pdf(3)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',last_error='fixture dependency unavailable' WHERE kind='ingestion_reconcile'")
        with self.assertRaisesRegex(AssertionError,'no runnable continuation.*fixture dependency unavailable'):
            extract_native_fixture(self.repo,self.queue,digest,3)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT state FROM worker_jobs WHERE kind='ingestion_reconcile'").fetchone()[0],'dead')

    def test_wait_budget_preserves_scheduled_work_and_reports_missing_pages(self):
        digest=self.pending_pdf(3)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=? WHERE kind='ingestion_reconcile'",(int(time.time())+60,))
        with self.assertRaisesRegex(AssertionError,'exceeded its bounds.*missing.*1, 2, 3'):
            extract_native_fixture(self.repo,self.queue,digest,3,max_wait=.1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT attempts FROM worker_jobs WHERE kind='ingestion_reconcile'").fetchone()[0],0)

    def test_turn_budget_preserves_completed_pages(self):
        digest=self.pending_pdf(3)
        with self.assertRaisesRegex(AssertionError,'exceeded its bounds.*missing.*2, 3'):
            extract_native_fixture(self.repo,self.queue,digest,3,max_turns=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions WHERE digest=?',(digest,)).fetchone()[0],1)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'),'PostgreSQL test database not configured')
class NativeFixturePostgresTest(NativeFixtureTest):
    repository=contracts.IngestionPostgresTest.repository
