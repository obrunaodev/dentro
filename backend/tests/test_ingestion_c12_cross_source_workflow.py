"""Replay independent official agency and opening evidence through CPU workers."""
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_storage import encode, transaction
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

    def test_official_agency_claim_reaches_original_owned_opening(self):
        institution = 'Controladoria-Geral da União'
        self.candidate(institution=institution)
        class HttpBody(bytes):
            pass
        root = Path(__file__).resolve().parents[2]
        agency = HttpBody(gzip.decompress((root / 'backend/tests/fixtures/c12-outside-cgu.html.gz').read_bytes()))
        agency.http_evidence = {'content_type': 'text/html; charset=utf-8', 'sha256': hashlib.sha256(agency).hexdigest()}
        self.assertEqual(self.run_inspection_fetch(agency), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']),
                                     '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            organization = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=?',
                                      (self.source,)).fetchone()[0]
        with transaction(self.repo) as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('auth-fixture', 'authorization:fixture', '{}', 0))
            db.execute('INSERT INTO workspace_authorizations VALUES (?,?,?,?)',
                       ('authorization:fixture', 'auth-fixture', organization, encode({'reference': '5093/2026'})))
        capture = json.loads((root / 'docs/verification/ingestion-v2-cgu-opening-canary.json').read_text())['requests'][0]
        pdf = gzip.decompress(base64.b64decode(capture['body']))
        self.assertEqual(hashlib.sha256(pdf).hexdigest(), capture['sha256'])
        record, = self.retain(self.record('opening', '1/2026', institution=institution,
            title='Concurso público — Edital 1/2026', document_url=capture['url'],
            published_at='2026-10-14', original_published_at='2026-10-09'))
        self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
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
