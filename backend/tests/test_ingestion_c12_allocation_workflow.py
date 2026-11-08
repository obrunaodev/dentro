"""Replay a real opening through owned native and CPU-layout processing."""
import base64
import gzip
import hashlib
import json
import os
from pathlib import Path
import unittest

from app.ingestion_authority import publisher_scope
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_registry import validate_reader_result
from app.ingestion_storage import transaction
from app.worker import process_job
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DOCLING') == '1', 'CPU Docling runtime is not configured')
class RealOpeningAllocationTest(IntegratedReleaseAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def test_real_opening_requests_layout_and_retains_cited_table_facts(self):
        capture = json.loads((Path(__file__).resolve().parents[2]
            / 'docs/verification/ingestion-v2-cgu-opening-canary.json').read_text())['requests'][0]
        pdf = gzip.decompress(base64.b64decode(capture['body']))
        self.assertEqual(hashlib.sha256(pdf).hexdigest(), capture['sha256'])
        entry = self.registry.get(self.source)
        entry['definition']['role'] = 'authorization'
        institution = 'Controladoria-Geral da União'
        entry['authority_review'].update(verified_institution=institution, verified_scope=publisher_scope(entry))
        self.registry.revise(entry, entry['revision'], 'isolated allocation evidence replay')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        source = self.select()
        authorization = self.record('authorization', title='Portaria 5.093/2026. Fica autorizado concurso público para provimento de cargos.',
                                    institution=institution, original_published_at=None)
        opening = self.record('opening', '1/2026', title='Concurso publico — Edital 1/2026',
                              institution=institution, document_url=capture['url'])
        self.enumerate(source, [authorization, opening])
        self.process_pdfs({capture['url']: pdf})
        outcomes, proofs = [], []
        for _ in range(80):
            job = self.queue.claim(['ingestion_reconcile', 'ingestion_layout', 'ingestion_facts'])
            if job is None:
                break
            result = process_job(self.repo, self.queue, job, self.snapshot)
            outcomes.append((job['kind'], result))
            self.assertNotIn(result, ('retry', 'dead', 'failed', 'superseded'), self.queue.get(job['job_key']))
            if job['kind'] == 'ingestion_facts':
                with self.repo.connection() as db:
                    rows = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_page_facts')]
                proofs = [proof for row in rows for proof in row.get('allocation_tables', [])]
                if proofs:
                    break
            if sum(kind == 'ingestion_layout' for kind, _ in outcomes) >= 4 and job['kind'] == 'ingestion_facts':
                break
        else:
            self.fail('Allocation fixture exceeded its bounded processing turns')
        self.assertTrue(any(kind == 'ingestion_layout' for kind, _ in outcomes), outcomes)
        self.assertTrue(any(proof['total'] == 60 and proof['table']['page'] == 3
                            and proof['header']['page'] == 2 for proof in proofs), proofs)
        dispatch_workspace_projections(self.repo, {source['id']})
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        with self.repo.connection() as db:
            links = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM authorization_editions')]
        self.assertEqual(len(links), 1)
        self.assertTrue(any(table['total'] == 60 for table in links[0].get('opening_vacancy_tables', [])), links)
        self.assertFalse(links[0]['allocation_complete'])
