"""Replay independent official agency and opening evidence through CPU workers."""
import base64
import gzip
import hashlib
import json
import os
import time
from pathlib import Path
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_storage import transaction
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import set_route
from app.catalog_projection import catalog_items
from app.catalog_eligibility import visible_catalog
from app.worker import process_job
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_inspection import InspectionAssertions
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DOCLING') == '1', 'CPU Docling runtime is not configured')
class CrossSourceAllocationTest(InspectionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job
    process_pdfs = IntegratedReleaseAssertions.process_pdfs

    def _prepare_official_allocation(self, prepared=False, authorization_record=None):
        institution = 'Controladoria-Geral da União'
        if not prepared:
            self.prepare(institution=institution)
        environment = patch.dict('os.environ', {'DENTRO_INCREMENTAL_CATALOG': '1'})
        environment.start()
        self.addCleanup(environment.stop)
        with self.repo.connection() as db:
            route = db.execute("SELECT mode FROM ingestion_routes WHERE id='catalog-publication'").fetchone()
        if route is None:
            set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated allocation publication'})
        else:
            self.assertEqual(route['mode'], 'v2')
        entry = self.registry.get(self.source)
        entry['authority_review']['verified_institution'] = institution
        entry['definition']['config']['document'] = {'html_tag': 'main'}
        self.registry.revise(entry, entry['revision'], 'isolated agency page reader')
        self.entry = self.registry.get(self.source)
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        candidate, = self.retain(self.record('agency', title='Publicação sem identidade completa',
            excerpt='Detalhes no conteúdo oficial.', institution=institution))
        self.assertEqual(process_job(self.repo, self.queue, self.job(candidate), '/unused/catalog.json'), 'waiting_inspection')
        class HttpBody(bytes):
            pass
        root = Path(__file__).resolve().parents[2]
        agency = HttpBody(gzip.decompress((root / 'backend/tests/fixtures/c12-outside-cgu.html.gz').read_bytes()))
        agency.http_evidence = {'content_type': 'text/html; charset=utf-8', 'sha256': hashlib.sha256(agency).hexdigest()}
        self.assertEqual(self.run_inspection_fetch(agency), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']),
                                     '/unused/catalog.json'), 'inspection_incomplete')
        self._admit_authorization(institution, authorization_record)
        capture = json.loads((root / 'docs/verification/ingestion-v2-cgu-opening-canary.json').read_text())['requests'][0]
        pdf = gzip.decompress(base64.b64decode(capture['body']))
        self.assertEqual(hashlib.sha256(pdf).hexdigest(), capture['sha256'])
        record, = self.retain(self.record('opening', '1/2026', institution=institution,
            title='Concurso público — Edital 1/2026', document_url=capture['url'],
            published_at='2026-10-14', original_published_at='2026-10-09'))
        self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
        if not hasattr(self, 'snapshot'):
            self.snapshot = '/unused/catalog.json'
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '0', 'DENTRO_PROGRESSIVE_EXTRACTION': '0'}):
            self.process_pdfs({capture['url']: pdf})
            self._drain_layout()
        dispatch_workspace_projections(self.repo, {self.source})
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        with self.repo.connection() as db:
            links = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM authorization_editions')]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]['quantity_comparison'], {'state': 'equal', 'authorized': 60, 'allocated': 60})
        self.assertEqual(links[0]['institution_claims'][0]['inspection_sha256'], hashlib.sha256(agency).hexdigest())
        self.assertFalse(links[0]['allocation_complete'])
        with self.repo.connection() as db:
            authorization = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.authorization_id,)).fetchone()[0])
        self.assertTrue(authorization['allocation_complete'])
        self.assertTrue(links[0]['numeric_allocation_complete'])
        return links[0]

    def _admit_authorization(self, institution, supplied_record=None):
        primary, primary_entry = self.source, self.entry
        with self.repo.connection() as db:
            organization = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=?',
                                      (primary,)).fetchone()[0]
        entry = json.loads(json.dumps(primary_entry))
        entry.update(id='authorization_fixture', url='https://orders.example.org/journal', institution_id=organization)
        entry['definition'].update(url=entry['url'], role='authorization')
        entry['authority_review'].update(evidence_url=entry['url'], verified_namespace=entry['url'])
        self.assertTrue(self.registry.discover(entry))
        self.registry.revise(entry, 1, 'isolated independent authorization publisher')
        self.source, self.entry = entry['id'], self.registry.get(entry['id'])
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'isolated authorization source'})
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        metadata = {'url': entry['url'] + '/authorization',
            'title': 'Portaria 5093/2026. Fica autorizado concurso publico para provimento de cargos.',
            'institution': institution, 'published_at': '2026-06-22', 'original_published_at': None}
        if supplied_record is not None:
            metadata.update(supplied_record)
        authorization, = self.retain(self.record('authorization', **metadata))
        self.assertEqual(admit_record(self.repo, self.job(authorization)).outcome, 'admitted')
        with self.repo.connection() as db:
            self.authorization_id = db.execute('SELECT workspace_id FROM workspace_authorizations').fetchone()[0]
        self.source, self.entry = primary, primary_entry

    def _visible_ids(self):
        return {item['id'] for item in visible_catalog(catalog_items(self.repo))}

    def _recheck(self, seconds):
        from app.ingestion_allocation_rechecks import dispatch_allocation_rechecks
        dispatch_allocation_rechecks(self.repo, now=int(time.time()) + seconds)
        for _ in range(2):
            while (job := self.queue.claim(['ingestion_project'])) is not None:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
            dispatch_workspace_projections(self.repo, set())
        with self.repo.connection() as db:
            return json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.authorization_id,)).fetchone()[0])

    def test_official_agency_claim_reaches_original_owned_opening(self):
        self._prepare_official_allocation()
        self.assertTrue(self._recheck(61)['allocation_complete'])
        self.assertNotIn(self.authorization_id, self._visible_ids())
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_page_facts')
        authorization = self._recheck(122)
        self.assertFalse(authorization['allocation_complete'])
        self.assertIsNone(authorization['allocation_evidence'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_editions').fetchone()[0], 0)

    def test_revoked_publisher_retracts_allocation_without_selected_sources(self):
        self._prepare_official_allocation()
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        self.registry.revise(entry, entry['revision'], 'isolated numeric allocation revocation')
        from app.ingestion_projection import dispatch_workspace_projections
        dispatch_workspace_projections(self.repo, set())
        authorization = self._recheck(61)
        self.assertFalse(authorization['allocation_complete'])
        self.assertIsNone(authorization['allocation_evidence'])
        self.assertIn(self.authorization_id, self._visible_ids())

    def test_removed_institution_claim_restores_authorization_but_retains_reference(self):
        self._prepare_official_allocation()
        with self.repo.connection() as db:
            claims = [dict(row) for row in db.execute('SELECT * FROM authorization_quantity_claims')]
            db.execute('DELETE FROM authorization_quantity_claims')
        authorization = self._recheck(61)
        self.assertFalse(authorization['allocation_complete'])
        with self.repo.connection() as db:
            link = json.loads(db.execute('SELECT payload FROM authorization_editions').fetchone()[0])
        self.assertFalse(link['numeric_allocation_complete'])
        self.assertNotIn('institution_claims', link)
        self.assertIn(self.authorization_id, self._visible_ids())
        with self.repo.connection() as db:
            for claim in claims:
                db.execute('INSERT INTO authorization_quantity_claims VALUES (?,?,?,?,?,?,?,?,?)',
                           tuple(claim.values()))
        self.assertTrue(self._recheck(122)['allocation_complete'])
        self.assertNotIn(self.authorization_id, self._visible_ids())
        amendment, = self.retain(self.record('amendment', '1/2026',
            title='Concurso publico — Edital 1/2026 — Retificacao', institution='Controladoria-Geral da União',
            document_url='https://files.example.org/pending-amendment.pdf', original_published_at='2026-10-09'))
        self.assertEqual(admit_record(self.repo, self.job(amendment)).outcome, 'admitted')
        self.assertFalse(self._recheck(183)['allocation_complete'])
        self.assertIn(self.authorization_id, self._visible_ids())

    def _drain_layout(self):
        for _ in range(80):
            job = self.queue.claim(['ingestion_reconcile', 'ingestion_layout', 'ingestion_facts'])
            if job is None:
                break
            result = process_job(self.repo, self.queue, job, self.snapshot)
            self.assertNotIn(result, ('retry', 'dead', 'failed', 'superseded'), self.queue.get(job['job_key']))
            if job['kind'] == 'ingestion_facts':
                with self.repo.connection() as db:
                    rows = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_page_facts')]
                if any(row.get('allocation_tables') for row in rows):
                    return
        self.fail('Original opening did not retain a bounded allocation table')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL') and os.environ.get('DENTRO_TEST_DOCLING') == '1',
                     'PostgreSQL CPU Docling runtime is not configured')
class CrossSourceAllocationPostgresTest(CrossSourceAllocationTest):
    repository = contracts.IngestionPostgresTest.repository
