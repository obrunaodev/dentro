"""Keep literal singular and plural concurso headings equivalent without relaxing identity boundaries."""
import json
import os
import unittest

from app.worker import process_job
from test_ingestion_inspection import InspectionAssertions
import test_ingestion_contracts as contracts


class PluralInspectionAssertions:
    prepare = InspectionAssertions.prepare
    record = InspectionAssertions.record
    candidate = InspectionAssertions.candidate
    run_inspection_fetch = InspectionAssertions.run_inspection_fetch

    def inspect_heading(self, heading, expected, extra=''):
        self.candidate()
        page = ('<main><h1>' + heading + '</h1>' + extra + '</main>').encode()
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']), '/unused/catalog.json'), expected)

    def test_singular_public_concurso_remains_admissible(self):
        self.inspect_heading('Concurso Público: Edital 1/2026', 'inspection_verified')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused/catalog.json'), 'admitted')

    def test_plural_public_concursos_heading_is_verified_and_admitted(self):
        self.inspect_heading('Concursos Públicos: Edital 1/2026', 'inspection_verified')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_admission']), '/unused/catalog.json'), 'admitted')
        with self.repo.connection() as db:
            evidence = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            workspace = json.loads(db.execute('SELECT workspace.payload FROM contest_workspaces workspace JOIN discovery_records record ON record.workspace_id=workspace.id WHERE record.source_id=?', (self.source,)).fetchone()[0])
        self.assertEqual(evidence['headings'], ['Concursos Públicos: Edital 1/2026'])
        self.assertEqual(workspace['notice_id'], '1/2026')
        self.assertEqual(evidence['selector'], {'html_tag': 'main'})

    def test_plural_without_public_concurso_context_is_not_admitted(self):
        self.inspect_heading('Concursos Culturais: Edital 1/2026', 'inspection_incomplete')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_plural_heading_does_not_hide_a_second_edition(self):
        self.inspect_heading('Concursos Públicos: Edital 1/2026', 'inspection_incomplete', '<p>Edital 2/2026</p>')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))

    def test_plural_heading_does_not_hide_a_second_title(self):
        self.inspect_heading('Concursos Públicos: Edital 1/2026', 'inspection_incomplete', '<h1>Pesquisa no portal</h1>')
        self.assertIsNone(self.queue.claim(['ingestion_admission']))


class PluralInspectionSqliteTest(PluralInspectionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PluralInspectionPostgresTest(PluralInspectionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
