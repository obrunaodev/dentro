import json
import os
import unittest

from app.document_quality import POLICY_VERSION
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_units import isolated_act_pages
from app.job_queue import Acknowledged
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


class UnitAssertions:
    prepare = GazetteAssertions.prepare
    act = GazetteAssertions.act
    run_turn = GazetteAssertions.run_turn

    def admit_all(self):
        from app.ingestion_candidate_jobs import admit_candidate
        while job := self.queue.claim(['ingestion_admission']):
            self.assertEqual(admit_candidate(self.repo, job), Acknowledged('admitted'))

    def test_facts_from_a_shared_gazette_do_not_cross_act_boundaries(self):
        from app.ingestion_facts import extract_page_facts
        first = self.act('A1', 'Instituto Um')
        second = self.act('A2', 'Tribunal Dois')
        first.insert(-1, 'Homologo o resultado final do concurso publico regido pelo Edital 01/2026.')
        second.insert(-1, 'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.')
        self.prepare([first + second])
        self.run_turn()
        self.admit_all()
        for _ in range(2):
            reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        while job := self.queue.claim(['ingestion_facts']):
            extract_page_facts(self.repo, job)
        with self.repo.connection() as db:
            facts = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_page_facts')]
        self.assertEqual(len(facts), 2)
        kinds = [{event['type'] for event in fact['events']} for fact in facts]
        self.assertIn({'finalized'}, kinds)
        self.assertIn({'registration_opening', 'registration_deadline'}, kinds)
        for fact in facts:
            for event in fact['events']:
                self.assertIn('first_line', event['evidence'][0])
                self.assertIn('unit_text_sha256', event['evidence'][0])

    def test_two_concursos_sharing_one_page_only_reconcile_their_own_lines(self):
        self.prepare([self.act('A1', 'Instituto Um') + self.act('A2', 'Tribunal Dois')])
        self.run_turn()
        self.admit_all()
        for _ in range(2):
            self.assertEqual(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])), Acknowledged('succeeded'))
        with self.repo.connection() as db:
            rows = db.execute('SELECT * FROM contest_resources ORDER BY unit_key').fetchall()
            self.assertEqual(len(rows), 2)
            texts = []
            for row in rows:
                result = json.loads(row['result'])
                pages = isolated_act_pages(db, row['id'], row['applied_generation'], result['digest'])
                texts.append('\n'.join(page['text'] for page in pages))
            self.assertEqual(sum('Instituto Um' in text for text in texts), 1)
            self.assertEqual(sum('Tribunal Dois' in text for text in texts), 1)
            self.assertFalse(any('Instituto Um' in text and 'Tribunal Dois' in text for text in texts))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], 0)
        from app.ingestion_workspace_text import owned_text_batch
        views = [owned_text_batch(self.repo, row['workspace_id'], row['id']) for row in rows]
        self.assertEqual(sum('Instituto Um' in view['pages'][0]['text'] for view in views), 1)
        self.assertFalse(any('Instituto Um' in view['pages'][0]['text'] and 'Tribunal Dois' in view['pages'][0]['text'] for view in views))
        with self.assertRaisesRegex(ValueError, 'does not belong'):
            owned_text_batch(self.repo, rows[0]['workspace_id'], rows[1]['id'])

    def test_act_longer_than_eight_pages_retains_a_bounded_reference_continuation(self):
        first = self.act()[:-1]
        middle = ['Continuacao do mesmo ato oficial com requisitos detalhados de tecnologia da informacao.']
        self.prepare([first] + [middle] * 7 + [['Texto final do ato com informacoes oficiais detalhadas.', 'END A1']])
        self.run_turn()
        self.run_turn()
        self.admit_all()
        self.assertEqual(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])), Acknowledged('checkpointed'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_unit_page_refs').fetchone()[0], 8)
            self.assertEqual(db.execute('SELECT applied_generation FROM contest_resources').fetchone()[0], 0)
        self.assertEqual(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])), Acknowledged('succeeded'))
        with self.repo.connection() as db:
            row = db.execute('SELECT id,applied_generation,result FROM contest_resources').fetchone()
            pages = isolated_act_pages(db, row['id'], row['applied_generation'], json.loads(row['result'])['digest'])
            self.assertEqual(len(pages), 8)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_unit_page_refs').fetchone()[0], 9)

    def test_changed_page_text_cannot_reuse_old_act_line_locators(self):
        self.prepare([self.act()])
        self.run_turn()
        self.admit_all()
        with self.repo.connection() as db:
            row = db.execute('SELECT digest FROM ingestion_pdf_metadata').fetchone()
            db.execute("UPDATE document_page_versions SET payload=? WHERE digest=? AND policy_version=? AND stage='native'",
                (json.dumps({'page': 1, 'text': 'Changed page layout from another extraction policy'}), row['digest'], POLICY_VERSION))
        self.assertEqual(reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile'])), Acknowledged('waiting'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT applied_generation FROM contest_resources').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_unit_page_refs').fetchone()[0], 0)

    def test_cached_unit_cannot_borrow_another_digest_or_outlive_publisher_permission(self):
        self.prepare([self.act()])
        self.run_turn()
        self.admit_all()
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            row = db.execute('SELECT id,applied_generation,result FROM contest_resources').fetchone()
            with self.assertRaisesRegex(ValueError, 'another resource'):
                isolated_act_pages(db, row['id'], row['applied_generation'], 'f' * 64)
        from app.source_registry import SourceRegistry
        from app.ingestion_routes import RouteChanged
        registry = SourceRegistry(self.repo)
        publisher = registry.get(self.source)
        publisher['authority_status'] = 'rejected'
        registry.revise(publisher, publisher['revision'], 'publisher permission revoked')
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            isolated_act_pages(db, row['id'], row['applied_generation'], json.loads(row['result'])['digest'])


class UnitSqliteTest(UnitAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class UnitPostgresTest(UnitSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
