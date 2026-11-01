import copy
from datetime import date
import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from unittest.mock import patch

from app.assessment import assess_observation
from app.document_quality import validated_publication_evidence
from app.document_pipeline import stored_document
from app.document_facts import request_document_facts, dispatch_document_facts, seed_document_facts
from app.job_queue import JobQueue, LeaseLost
from app.official_context import document_metadata
from app.pdf_refresh import refresh_pdf_text
import test_document_pipeline as pipeline_tests


class ProgressiveFactsTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {'DENTRO_PROGRESSIVE_PUBLICATION': '1', 'DENTRO_REQUIRE_VALIDATED_PDF': '1'})
        env.start(); self.addCleanup(env.stop)
        text = ('Tribunal Regional Federal da Região Exemplo, torna público o concurso. '
                'EDITAL 01/2026 DE ABERTURA DO CONCURSO PÚBLICO. Regime estatutário. '
                'Quadro permanente de pessoal com jurisdição no Estado de Minas Gerais. '
                'Cargo: Analista de Tecnologia da Informação. Vagas: 2. '
                'Inscrições no período de 05/11/2026 a 20/11/2026.')
        self.document = {'url': 'https://official.example/opening.pdf', 'kind': 'edital',
            'media_type': 'application/pdf', 'status': 'extracted_partial', 'archive_key': 'fixture/'+'a'*64,
            'sha256': 'a'*64, 'validation_policy': 1,
            'validation': {'policy_version': 1, 'accepted_pages': 1, 'total_pages': 2, 'unresolved_pages': [2]},
            'pages': [{'page': 1, 'text': text, 'extraction_method': 'native', 'validation': {'accepted': True}},
                      {'page': 2, 'text': 'Processo seletivo simplificado. Regime celetista. Inscrições até 01/01/2020.',
                       'validation': {'accepted': False}}]}
        self.observation = {'url': 'https://official.example/contest', 'title': 'Concurso',
            'institution': 'Tribunal Regional Federal da Região Exemplo',
            'source_definition': {'jurisdiction': 'federal', 'role': 'institution'}, 'documents': [self.document]}

    def assess(self):
        return assess_observation('fixture', self.observation, today=date(2026, 11, 1))

    def test_required_verified_fields_publish_before_an_unrelated_page_finishes(self):
        result = self.assess()
        self.assertTrue(result['auto_publish'], result['missing'])
        self.assertEqual(result['fields']['regime'], 'statutory')
        self.assertEqual(result['lifecycle']['registration_closes_at'][:10], '2026-11-20')
        self.assertEqual(result['details']['processing_coverage']['accepted_pages'], 1)
        self.assertEqual(result['details']['field_evidence']['institution'][0]['page'], 1)

    def test_unvalidated_roles_or_employment_cannot_complete_required_fields(self):
        for phrase in ('Regime estatutário.', 'Cargo: Analista de Tecnologia da Informação. Vagas: 2.'):
            with self.subTest(phrase=phrase):
                original = self.document['pages'][0]['text']
                self.document['pages'][0]['text'] = original.replace(phrase, '')
                self.assertFalse(self.assess()['auto_publish'])
                self.document['pages'][0]['text'] = original

    def test_issuing_officer_takes_precedence_over_a_logo_slogan(self):
        self.document['pages'][0]['text'] = ('TRIBUNAL DO ESTADO DEMOCRÁTICO DE DIREITO\n'
            'EDITAL 01/2026\nO PRESIDENTE DO ' + self.document['pages'][0]['text'])
        result = self.assess()
        self.assertTrue(result['auto_publish'], result['missing'])
        self.assertEqual(result['details']['issuer']['name'], 'Tribunal Regional Federal da Região Exemplo')

    def test_unknown_registration_period_and_missing_first_page_stay_unpublished(self):
        original = self.document['pages'][0]['text']
        self.document['pages'][0]['text'] = original.split('Inscrições')[0]
        self.assertIn('validated_registration_period', self.assess()['missing'])
        self.document['pages'][0].update(page=2, text=original)
        self.assertIn('validated_notice_identity', self.assess()['missing'])

    def test_flag_and_current_quality_policy_are_required(self):
        with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_PUBLICATION': '0'}):
            self.assertFalse(self.assess()['auto_publish'])
        self.document['validation_policy'] = 0
        self.assertIsNone(validated_publication_evidence(self.document))

    def test_official_metadata_exposes_incomplete_and_failed_coverage(self):
        doc = {**self.document, 'id': 'fixture', 'title': 'Official notice', 'status': 'quarantined'}
        doc['pages'] = [self.document['pages'][0]]
        item = document_metadata([doc])[0]
        self.assertEqual(item['processing_coverage'], {'status': 'quarantined', 'accepted_pages': 1, 'total_pages': 2})


class ProgressiveFactsQueueTest(unittest.TestCase):
    setUp = pipeline_tests.ProgressiveDocumentTest.setUp
    register = pipeline_tests.ProgressiveDocumentTest.register
    step = pipeline_tests.ProgressiveDocumentTest.step

    def setUp(self):
        pipeline_tests.ProgressiveDocumentTest.setUp(self)
        env = patch.dict(os.environ, {'DENTRO_PROGRESSIVE_PUBLICATION': '1'})
        env.start(); self.addCleanup(env.stop)

    def test_completed_extraction_enters_a_revisioned_classification_handoff(self):
        document = self.register(); self.step()
        job = self.queue.claim(['document_classification'])
        self.assertIsNotNone(job)
        from app.extraction_jobs import classify_archive
        self.assertIsNotNone(classify_archive(self.repo, job))
        self.queue.finish(job)
        dispatch_document_facts(self.repo, self.queue)
        self.assertIsNone(self.queue.claim(['document_classification']))

    def test_update_during_a_running_job_is_not_lost_after_its_acknowledgement(self):
        document = self.register(); self.step()
        running = self.queue.claim(['document_classification'])
        with self.repo.connection() as db:
            old = db.execute('SELECT requested_revision FROM document_fact_requests').fetchone()['requested_revision']
        current = stored_document(self.repo, document['sha256'])
        current['pages'][0]['text'] += ' Updated official text.'
        request_document_facts(self.repo, running, document['archive_key'], current)
        with self.repo.connection() as db:
            db.execute('UPDATE document_fact_requests SET completed_revision=?', (old,))
        self.queue.finish(running)
        dispatch_document_facts(self.repo, self.queue)
        self.assertIsNotNone(self.queue.claim(['document_classification']))

    def test_expired_lease_cannot_schedule_classification(self):
        document = self.register(); self.step()
        job = self.queue.claim(['document_classification'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        current = stored_document(self.repo, document['sha256'])
        current['pages'][0]['text'] += ' Changed.'
        with self.assertRaises(LeaseLost):
            request_document_facts(self.repo, job, document['archive_key'], current)

    def test_canonical_cache_cannot_reintroduce_an_unvalidated_legacy_page(self):
        document = self.register(); self.step()
        legacy = {**document, 'pages': [{'page': 3, 'text': 'Unvalidated legacy salary 999999'}]}
        refreshed = refresh_pdf_text(legacy, repo=self.repo)
        self.assertEqual([page['page'] for page in refreshed['pages']], [1, 2])

    def test_two_edital_pdfs_from_one_listing_create_two_concursos(self):
        from app.extraction_jobs import classify_archive
        documents = []
        for number in (1, 2):
            text = (f'Tribunal Regional Federal da Regiao Exemplo, torna publico o concurso. '
                    f'EDITAL {number:02}/2026 DE ABERTURA DO CONCURSO PUBLICO. Regime estatutario. '
                    'Quadro permanente de pessoal com jurisdicao no Estado de Minas Gerais. '
                    'Cargo: Analista de Tecnologia da Informacao. Vagas: 2. '
                    'Inscricoes no periodo de 05/11/2026 a 20/11/2026.')
            documents.append(self.register(text=text, url=f'https://publisher.example.org/opening-{number}.pdf'))
        self.repo.record_source_run('fixture', {'status': 'partial', 'checked_at': '2026-11-01T12:00:00Z',
            'observations': [{'url': 'https://publisher.example.org/concursos', 'title': 'Concursos',
                'source_definition': {'jurisdiction': 'federal', 'role': 'institution'}, 'documents': documents}]})
        self.step(); self.step()
        while (job := self.queue.claim(['document_classification'])) is not None:
            classify_archive(self.repo, job)
            self.queue.finish(job)
        records = self.repo.public_records()
        self.assertEqual({item['source_url'] for item in records}, {document['url'] for document in documents})
        self.assertEqual(len(records), 2)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresProgressiveFactsTest(ProgressiveFactsQueueTest):
    def setUp(self):
        super().setUp()
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        schema = 'progressive_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        self.queue = JobQueue(self.repo)

    def test_truncation_recovery_preserves_running_jobs_and_audits_changes(self):
        import psycopg
        from psycopg.rows import dict_row
        from tools.retry_truncated_vision import retry_truncated
        for identity in ('dead', 'running', 'unrelated', 'queued'):
            self.queue.enqueue('document_vision', identity, {'archive_key': 'fixture/' + 'a'*64, 'page': 1})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',attempts=5,last_error='Vision output limit reached' WHERE job_key='dead'")
            db.execute("UPDATE worker_jobs SET state='running',last_error='Vision output limit reached' WHERE job_key='running'")
            db.execute("UPDATE worker_jobs SET last_error='Vision output limit reached',attempts=2 WHERE job_key='queued'")
        receipt = str(self.root / 'vision-recovery.json')
        with psycopg.connect(self.repo.database_url, row_factory=dict_row) as db:
            self.assertEqual(retry_truncated(db), {'eligible': 2, 'applied': False})
            self.assertEqual(retry_truncated(db, receipt), {'eligible': 2, 'applied': True})
            self.assertEqual(retry_truncated(db), {'eligible': 0, 'applied': False})
        self.assertEqual(self.queue.get('dead')['attempts'], 0)
        self.assertEqual(self.queue.get('queued')['attempts'], 2)
        self.assertEqual(self.queue.get('running')['state'], 'running')
        self.assertNotIn('vision_parts', self.queue.get('unrelated')['payload'])
        self.assertEqual(len(json.loads(Path(receipt).read_text())['jobs_before']), 2)
        self.assertEqual(Path(receipt).stat().st_mode & 0o777, 0o600)
