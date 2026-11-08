"""Reprocess legacy scoped inspections from their original archived bytes."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_authorization_quantity import CLAIM_POLICY
from app.source_registry import SourceRegistry
from app.worker import process_job
from test_ingestion_inspection import InspectionAssertions
import test_ingestion_contracts as contracts


class ClaimBackfillAssertions:
    candidate = InspectionAssertions.candidate
    prepare = InspectionAssertions.prepare
    record = InspectionAssertions.record
    run_inspection_fetch = InspectionAssertions.run_inspection_fetch

    def legacy_page(self):
        self.candidate(institution='Controladoria-Geral da União')
        class HttpBody(bytes):
            pass
        path = Path(__file__).parent / 'fixtures/c12-outside-cgu.html.gz'
        page = HttpBody(gzip.decompress(path.read_bytes()))
        page.http_evidence = {'content_type': 'text/html; charset=utf-8', 'sha256': hashlib.sha256(page).hexdigest()}
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']),
                                     '/unused/catalog.json'), 'inspection_incomplete')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM ingestion_inspection_evidence').fetchone()
            previous = json.loads(row['payload'])
            previous.pop('authorization_quantities')
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(previous),))
            db.execute('DELETE FROM authorization_quantity_claims')
        return previous, row['state']

    def test_legacy_page_is_reparsed_from_archive_once_without_network(self):
        previous, state = self.legacy_page()
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertIn('authorization_claim_backfill', job['payload'])
        with patch('app.ingestion_inspection.fetch', side_effect=AssertionError('network used')):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'claims_backfilled')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM ingestion_inspection_evidence').fetchone()
            retained = json.loads(row['payload'])
            claim = json.loads(db.execute('SELECT payload FROM authorization_quantity_claims').fetchone()[0])
        self.assertEqual((row['state'], retained['sha256']), (state, previous['sha256']))
        self.assertEqual((claim['reference'], claim['total']), ('5093/2026', 60))
        self.assertEqual(dispatch_workspace_projections(self.repo, {self.source}), [])

    def test_revoked_source_cannot_backfill_archived_claim(self):
        self.legacy_page()
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        self.registry.revise(entry, entry['revision'], 'isolated claim-source revocation')
        self.assertIn(process_job(self.repo, self.queue, job, '/unused/catalog.json'), ('superseded', 'retry'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_quantity_claims').fetchone()[0], 0)

    def test_candidate_cursor_rotates_across_bounded_batches(self):
        from app.ingestion_claim_backfill import _backfill_candidates
        self.legacy_page()
        with self.repo.connection() as db:
            original = db.execute('SELECT record_key FROM discovery_records WHERE source_id=?', (self.source,)).fetchone()[0]
            for key in ('page-a', 'page-b', 'page-c'):
                db.execute('''INSERT INTO discovery_records(source_id,record_key,revision,kind,payload,outcome,budget,workspace_id,updated_at)
                    SELECT source_id,?,revision,kind,payload,outcome,budget,workspace_id,updated_at FROM discovery_records
                    WHERE source_id=? AND record_key=?''', (key, self.source, original))
                db.execute('''INSERT INTO ingestion_inspection_evidence(source_id,record_key,record_revision,state,payload,updated_at)
                    SELECT source_id,?,record_revision,state,payload,updated_at FROM ingestion_inspection_evidence
                    WHERE source_id=? AND record_key=?''', (key, self.source, original))
        first = _backfill_candidates(self.repo, [self.source], 2)
        second = _backfill_candidates(self.repo, [self.source], 2)
        repeated = _backfill_candidates(self.repo, [self.source], 2)
        self.assertEqual(len({row['record_key'] for row in first + second}), 4)
        self.assertEqual([row['record_key'] for row in repeated], [row['record_key'] for row in first])

    def test_new_record_revision_does_not_retarget_backfill_as_admission(self):
        self.legacy_page()
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        with self.repo.connection() as db:
            db.execute('UPDATE discovery_records SET revision=revision+1 WHERE source_id=?', (self.source,))
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'superseded')
        with self.repo.connection() as db:
            stored = db.execute('SELECT kind,state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual(stored['kind'], 'ingestion_inspection_cpu')
            self.assertNotEqual(stored['state'], 'queued')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_quantity_claims').fetchone()[0], 0)

    def test_changed_archive_does_not_create_a_claim(self):
        previous, _ = self.legacy_page()
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        archive = Path(os.environ['DENTRO_SOURCE_ARCHIVE'], previous['archive_key'])
        archive.write_bytes(b'changed')
        self.assertIn(process_job(self.repo, self.queue, job, '/unused/catalog.json'), ('retry', 'dead'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_quantity_claims').fetchone()[0], 0)

    def test_old_claim_policy_is_reparsed_even_when_a_result_exists(self):
        from datetime import datetime, timezone
        from app.ingestion_authorization_claims import current_authorization_claims
        previous, _ = self.legacy_page()
        previous.update(authorization_quantities=[], authorization_claim_policy=0)
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(previous),))
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'claims_backfilled')
        with self.repo.connection() as db:
            retained = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            claim = json.loads(db.execute('SELECT payload FROM authorization_quantity_claims').fetchone()[0])
        self.assertEqual(retained['authorization_claim_policy'], CLAIM_POLICY)
        self.assertEqual((claim['reference'], claim['total']), ('5093/2026', 60))
        retained['authorization_claim_policy'] = 0
        old_claim = {**claim, 'total': 1}
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(retained),))
            db.execute('UPDATE authorization_quantity_claims SET payload=?,observed_at=?', (json.dumps(old_claim), 1))
            organization = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=?',
                                      (self.source,)).fetchone()[0]
        self.assertEqual(current_authorization_claims(self.repo, organization, '5093/2026', datetime.now(timezone.utc))['state'], 'unavailable')
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'claims_backfilled')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload,observed_at FROM authorization_quantity_claims').fetchone()
        self.assertEqual(json.loads(row['payload'])['total'], 60)
        self.assertGreater(row['observed_at'], 1)

    def test_changed_inspection_is_requeued_with_a_new_input_identity(self):
        previous, _ = self.legacy_page()
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        old_job = self.queue.claim(['ingestion_inspection_cpu'])
        previous['reason'] = 'inspection requalified'
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(previous),))
        self.assertEqual(process_job(self.repo, self.queue, old_job, '/unused/catalog.json'), 'claim_backfill_not_needed')
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        new_job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertNotEqual(new_job['job_key'], old_job['job_key'])
        self.assertEqual(process_job(self.repo, self.queue, new_job, '/unused/catalog.json'), 'claims_backfilled')

    def test_inspection_change_during_cpu_turn_discards_old_claims(self):
        from app.ingestion_controlled_process import run_controlled_process
        previous, _ = self.legacy_page()
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        def run_then_change(*args, **kwargs):
            result = run_controlled_process(*args, **kwargs)
            with self.repo.connection() as db:
                db.execute('UPDATE ingestion_inspection_evidence SET payload=?',
                           (json.dumps({**previous, 'reason': 'changed during CPU turn'}),))
            return result
        with patch('app.ingestion_claim_backfill.run_controlled_process', side_effect=run_then_change):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_quantity_claims').fetchone()[0], 0)

    def test_unchanged_invalid_encoding_is_not_retried_until_evidence_changes(self):
        previous, _ = self.legacy_page()
        invalid = {**previous, 'encoding_evidence': {**previous['encoding_evidence'], 'policy': 0}}
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(invalid),))
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'superseded')
        self.assertEqual(dispatch_workspace_projections(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(previous),))
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'claims_backfilled')

    def test_verified_edition_inspection_remains_verified_after_backfill(self):
        self.candidate()
        page = (b'<html><main><h1>Concurso publico - Edital 01/2026</h1>'
                b'<p>O concurso foi autorizado pela Portaria 29/2025. '
                b'Sao 17 vagas para o cargo de Analista de Sistemas.</p></main></html>')
        self.assertEqual(self.run_inspection_fetch(page), ('awaiting_inspection_cpu', 1))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']),
                                     '/unused/catalog.json'), 'inspection_verified')
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()
            original = json.loads(row['payload'])
            legacy = {key: value for key, value in original.items() if key not in ('authorization_quantities', 'authorization_claim_policy')}
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(legacy),))
            db.execute('DELETE FROM authorization_quantity_claims')
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_inspection_cpu']),
                                     '/unused/catalog.json'), 'claims_backfilled')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM ingestion_inspection_evidence').fetchone()
            retained = json.loads(row['payload'])
        self.assertEqual(row['state'], 'verified')
        self.assertEqual(retained['headings'], original['headings'])
        self.assertEqual(retained['links'], original['links'])
        self.assertEqual(retained['authorization_quantities'][0]['total'], 17)


class ClaimBackfillSqliteTest(ClaimBackfillAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ClaimBackfillPostgresTest(ClaimBackfillAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
