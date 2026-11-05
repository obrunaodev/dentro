import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_downloads import download_owned_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_facts import extract_page_facts
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_routes import RouteChanged
from app.source_registry import SourceRegistry
from test_ingestion_downloads import DownloadsAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class FactsAssertions:
    prepare = DownloadsAssertions.prepare
    record = DownloadsAssertions.record
    retain = DownloadsAssertions.retain
    job = DownloadsAssertions.job
    workspace = DownloadsAssertions.workspace
    pending = DownloadsAssertions.pending

    def extracted(self, pages=1, lines=None):
        _, job = self.pending()
        lines = ['Quadro de cargos e vagas', 'Cargo: Analista de informatica',
            'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.'] if lines is None else lines
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([lines] * pages)):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        while (stage := self.queue.claim(['ingestion_reconcile'])) is not None:
            reconcile_pdf(self.repo, stage)

    def test_role_and_lifecycle_facts_are_cited_from_accepted_owned_pages(self):
        self.extracted()
        result = extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(result.outcome, 'facts_complete')
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM ingestion_page_facts').fetchall()
        self.assertEqual(len(rows), 1)
        facts = json.loads(rows[0]['payload'])
        role, = facts['roles']
        self.assertEqual(role['regime'], 'statutory')
        self.assertEqual(role['workplaces'][0]['state'], 'AA')
        self.assertEqual(role['evidence']['is_it'][0]['page'], 1)
        self.assertEqual({event['type'] for event in facts['events']}, {'registration_opening', 'registration_deadline'})
        self.assertTrue(all(event['evidence'][0]['sha256'] == facts['digest'] for event in facts['events']))

    def test_eight_page_turns_continue_and_do_not_repeat_completed_facts(self):
        self.extracted(9)
        first = self.queue.claim(['ingestion_facts'])
        self.assertEqual(extract_page_facts(self.repo, first).outcome, 'facts_continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 8)
            before = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 9)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], before)
            db.execute("UPDATE worker_jobs SET state='queued' WHERE id=?", (first['id'],))
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 9)

    def test_revoked_publisher_cannot_supply_new_facts(self):
        self.extracted()
        publisher = SourceRegistry(self.repo).get(self.source)
        publisher['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(publisher, publisher['revision'], 'revoke fact permission')
        with self.assertRaises(RouteChanged):
            extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 0)


class FactsSqliteTest(FactsAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class FactsPostgresTest(FactsAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
