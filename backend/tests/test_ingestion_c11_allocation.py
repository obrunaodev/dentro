"""Exercise authorization allocation through owned CPU pages and catalog publication."""
import os
import time
from datetime import datetime
from unittest.mock import patch
import unittest

from app.catalog_projection import catalog_items, dispatch_catalog
from app.ingestion_projection import dispatch_workspace_projections
from app.worker import process_job
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
from test_ingestion_gazette import edition_pdf
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts


class AfterDeadline(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat('2026-12-01T12:00:00-03:00').astimezone(tz)


class AfterReopening(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat('2026-12-03T12:00:00-03:00').astimezone(tz)


class AllocationAssertions(IntegratedReleaseAssertions):
    def test_owned_opening_automatically_allocates_authorization(self):
        self.allocation_case(True)

    def test_partial_allocation_remains_authorized_after_edition_closes(self):
        self.allocation_case(False)

    def test_existing_null_order_reference_is_readmitted_without_new_identity(self):
        self.allocation_case(True, legacy=True)

    def test_removed_evidence_republishes_authorization_without_selected_sources(self):
        self.allocation_case(True)
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_page_facts')
            db.execute('UPDATE authorization_allocation_watches SET next_check_at=0')
        dispatch_workspace_projections(self.repo, set())
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        dispatch_workspace_projections(self.repo, set())
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 120)
        self.assertEqual(self.run_job(['catalog_publish']), 'succeeded')
        self.assertEqual([item['lifecycle']['stage'] for item in self.main.catalog(self.request)['items']], ['authorized'])

    def allocation_case(self, complete, legacy=False):
        entry = self.registry.get(self.source)
        entry['definition']['role'] = 'authorization'
        self.registry.revise(entry, entry['revision'], 'isolated allocation source')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        source = self.select()
        authorization = self.record('authorization', title='Portaria 9/2026. Fica autorizado concurso publico para provimento de cargos.',
                                    original_published_at=None)
        if legacy:
            with patch('app.ingestion_admission._authorization_reference', return_value=None):
                self.enumerate(source, [authorization])
        else:
            self.enumerate(source, [authorization])
        self.publish(source)
        self.assertEqual([item['status'] for item in catalog_items(self.repo)], ['authorized'])
        authorization_id = catalog_items(self.repo)[0]['id']
        url = 'https://files.example.org/opening.pdf'
        self.enumerate(source, [authorization, self.record(document_url=url)], '2026-11-04T12:03:00+00:00')
        self.process_pdfs({url: edition_pdf([[
            'Concurso publico. Instituto de Pesquisa. Edital 01/2026.',
            'Concurso publico autorizado pela Portaria 9/2026.' + (' Este edital esgota a autorizacao.' if complete else ''),
            'Quadro de cargos e vagas.', 'Cargo: Analista de informatica', 'Regime estatutario.',
            'Local de trabalho: AA.',
            'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])})
        self.publish(source)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_editions').fetchone()[0], 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces WHERE canonical_id IS NULL').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT workspace_id FROM workspace_authorizations').fetchone()[0], authorization_id)
        if complete:
            dispatch_workspace_projections(self.repo, {source['id']})
            while (job := self.queue.claim(['ingestion_project'])) is not None:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
            dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 60)
            if (job := self.queue.claim(['catalog_publish'])) is not None:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'succeeded')
        items = self.main.catalog(self.request)['items']
        self.assertEqual(sorted(item['lifecycle']['stage'] for item in items),
                         ['registration_open'] if complete else ['authorized', 'registration_open'])
        with patch('app.ingestion_projection.datetime', AfterDeadline), patch('app.lifecycle.datetime', AfterDeadline):
            self.publish(source)
            current = self.main.catalog(self.request)['items']
            self.assertEqual([item['lifecycle']['stage'] for item in current], [] if complete else ['authorized'])
            if current:
                self.assertEqual(current[0]['role_status'], 'unconfirmed')
        if complete:
            with patch('app.ingestion_projection.datetime', AfterReopening), patch('app.lifecycle.datetime', AfterReopening):
                amendment_url = 'https://files.example.org/reopening.pdf'
                amendment = self.record('amendment', title='Concurso publico — Edital 01/2026 — Reabertura das inscricoes',
                                        document_url=amendment_url, published_at='2026-12-01')
                self.enumerate(source, [authorization, self.record(document_url=url), amendment],
                               '2026-12-03T12:03:00+00:00')
                self.process_pdfs({amendment_url: edition_pdf([[
                    'Concurso publico. Instituto de Pesquisa. Edital 01/2026.',
                    'Quadro de cargos e vagas.', 'Cargo: Analista de informatica', 'Regime estatutario.',
                    'Local de trabalho: AA.', 'Ficam reabertas as inscricoes do concurso publico.',
                    'As inscricoes para todos os cargos serao realizadas no periodo de 02/12/2026 a 20/12/2026.']])})
                self.publish(source)
                reopened = self.main.catalog(self.request)['items']
                self.assertEqual([item['lifecycle']['stage'] for item in reopened], ['registration_open'])
                self.assertEqual(reopened[0]['id'], items[0]['id'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_editions').fetchone()[0], 1)


class AllocationSqliteTest(AllocationAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class AllocationPostgresTest(AllocationAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
