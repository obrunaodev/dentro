"""Verify storage adoption at real PostgreSQL publication boundaries without an extractor."""
from dataclasses import replace
import json
import os
import tempfile
import unittest
from unittest.mock import patch

import test_observation_reads as reads
import test_observation_workers as workers

from app.domain import Opportunity
from app.job_queue import JobQueue, LeaseLost
from app.legacy_publication_validation import opportunity_current
from app.observation_content import StorageCodecError
from app.observation_inputs import observation_input
from app.page_validation_store import retain_candidate, retain_decision, retain_policy


class ObservationCommitFencesTest(unittest.TestCase):
    payload = reads.ObservationReadsTest.payload
    add = reads.ObservationReadsTest.add
    compact = workers.ObservationWorkersTest.compact

    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        self.digest = 'a'*64
        with self.repo.connection() as db:
            db.execute('''INSERT INTO registry_sources(id,jurisdiction,branch,url,payload,authority_status,updated_at)
                VALUES ('official','state','executive','https://official.invalid',?,'approved','2026-11-15')''',
                (json.dumps({'id': 'official', 'url': 'https://official.invalid', 'definition': None}),))
            self.policy = retain_policy(db, 'commit-fixture', 'b'*64, 'selected-page-contract')
            self.candidate = retain_candidate(db, self.digest, 1, 'native',
                {'page': 1, 'text': 'x'*5000}, 'fixture', 'c'*64)
            self.decision = retain_decision(db, self.candidate, self.policy,
                [{'role': 'native', 'ordinal': 0, 'kind': 'candidate', 'id': self.candidate}],
                'accepted', 'fixture accepted', {})
            db.execute('INSERT INTO page_validation_requirements VALUES (?,?)', (self.digest, self.policy))
            db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,1,?,?)',
                (self.digest, 1, self.policy, self.candidate, self.decision))

    def evidence(self, normalized=False, source='official', label='fixture'):
        payload = self.payload()
        payload['url'] += '/'+label
        payload['documents'][0]['pages'][0]['validation'] = {
            'policy_id': self.policy, 'candidate_id': self.candidate,
            'decision_id': self.decision, 'selection_generation': 1}
        observed, _ = self.add(payload, normalized, source)
        item = Opportunity('worker-'+str(observed), 'Official concurso', 'Test institution', 'state',
            'published', 'confirmed_it', 'AA', 'statutory', 'concurso', payload['documents'][0]['url'],
            observation_id=observed, verification='automatic_evidence')
        with self.repo.connection() as db:
            row = observation_input(db, observed, source)
        return item, row['storage_token']

    def reject(self):
        with self.repo.connection() as db:
            rejected = retain_decision(db, self.candidate, self.policy,
                [{'role': 'review', 'ordinal': 0, 'kind': 'candidate', 'id': self.candidate}],
                'rejected', 'independent rejection', {})
            db.execute('UPDATE page_validation_selections SET decision_id=?,generation=generation+1 WHERE document_sha256=?',
                (rejected, self.digest))

    def test_compaction_between_assessment_and_publication_refuses_stale_work_then_retries(self):
        item, token = self.evidence()
        self.compact(item.observation_id)
        with self.assertRaises(StorageCodecError) as failure:
            self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token)
        self.assertEqual(failure.exception.code, 'storage_changed')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0], 0)
            fresh = observation_input(db, item.observation_id)
        self.assertTrue(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=fresh['storage_token']))

    def test_selection_change_after_verified_read_blocks_both_formats(self):
        inputs = [self.evidence(normalized, label=str(normalized)) for normalized in (False, True)]
        self.reject()
        for item, token in inputs:
            with self.subTest(storage=token.binding[0]):
                self.assertFalse(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0], 0)

    def test_all_pages_rejected_withholds_prior_success_without_deleting_history(self):
        item, token = self.evidence(True)
        self.assertTrue(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))
        self.reject()
        with self.repo.connection() as db:
            self.assertFalse(opportunity_current(db, item.id))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_versions').fetchone()[0], 1)
        self.assertFalse(self.repo.put_reviewed_opportunity(replace(item, title='Stale replacement'),
            automatic=True, observation_token=token))

    def test_same_snapshot_cannot_donate_publisher_permission(self):
        approved, token = self.evidence(True)
        foreign, other = self.evidence(True, source='unapproved')
        with self.repo.connection() as db:
            snapshots = db.execute('SELECT COUNT(DISTINCT payload_snapshot_id) FROM source_observations').fetchone()[0]
        self.assertEqual(snapshots, 1)
        self.assertTrue(self.repo.put_reviewed_opportunity(approved, automatic=True, observation_token=token))
        self.assertFalse(self.repo.put_reviewed_opportunity(foreign, automatic=True, observation_token=other))

    def test_source_revocation_after_read_still_blocks_shared_bytes(self):
        item, token = self.evidence(True)
        with self.repo.connection() as db:
            db.execute("UPDATE registry_sources SET authority_status='rejected',revision=revision+1 WHERE id='official'")
        self.assertFalse(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))

    def test_removed_selection_withholds_history_and_refuses_new_publication(self):
        item, token = self.evidence(True)
        self.assertTrue(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))
        with self.repo.connection() as db:
            db.execute('DELETE FROM page_validation_selections WHERE document_sha256=?', (self.digest,))
        with self.repo.connection() as db:
            self.assertFalse(opportunity_current(db, item.id))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_versions').fetchone()[0], 1)
        self.assertFalse(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))

    def test_expired_lease_does_not_spend_or_reset_another_attempt(self):
        item, token = self.evidence(True)
        queue = JobQueue(self.repo)
        queue.enqueue('fixture', 'fenced-publication', {})
        job = queue.claim(['fixture'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with self.assertRaises(LeaseLost):
            self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token, job_lease=job)
        self.assertEqual(queue.get('fenced-publication')['attempts'], job['attempts'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0], 0)

    def test_failure_before_commit_rolls_back_then_post_commit_retry_coalesces(self):
        item, token = self.evidence(True)
        with self.repo.connection() as db:
            db.execute('CREATE TABLE commit_failure_gate(enabled BOOLEAN)')
            db.execute('INSERT INTO commit_failure_gate VALUES (true)')
            db.execute("""CREATE FUNCTION test_fail_publication() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN IF (SELECT enabled FROM commit_failure_gate) THEN RAISE EXCEPTION 'publication fault';
                END IF; RETURN NEW; END $$""")
            db.execute('CREATE TRIGGER test_fail_publication BEFORE INSERT ON opportunity_versions FOR EACH ROW EXECUTE FUNCTION test_fail_publication()')
        with self.assertRaisesRegex(Exception, 'publication fault'):
            self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunities').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_evidence').fetchone()[0], 0)
            db.execute('UPDATE commit_failure_gate SET enabled=false')
        for _ in range(2):
            self.assertTrue(self.repo.put_reviewed_opportunity(item, automatic=True, observation_token=token))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM opportunity_versions').fetchone()[0], 1)

    def test_newer_reassessment_request_remains_pending_without_spending_retry_budget(self):
        from app.document_facts import publish_document_facts
        from app.job_queue import Acknowledged
        self.evidence(True)
        key = 'original/'+self.digest
        queue = JobQueue(self.repo)
        queue.enqueue('document_classification', 'newer-evidence', {'archive_key': key})
        job = queue.claim(['document_classification'])
        with self.repo.connection() as db:
            db.execute('''INSERT INTO document_fact_requests
                (archive_key,job_key,requested_revision,assessment_version,updated_at) VALUES (?,?,?,?,0)''',
                (key, 'newer-evidence', 'a'*64, 1))
        persist = self.repo._persist_source_run
        def newer_then_persist(*args, **kwargs):
            with self.repo.connection() as db:
                db.execute('UPDATE document_fact_requests SET requested_revision=? WHERE archive_key=?', ('b'*64, key))
            return persist(*args, **kwargs)
        with tempfile.TemporaryDirectory(prefix='st06-cache-') as folder, \
                patch.dict(os.environ, {'DENTRO_DATA_DIR': folder}), \
                patch.object(self.repo, '_persist_source_run', newer_then_persist):
            result = publish_document_facts(self.repo, job)
        self.assertIsInstance(result, Acknowledged)
        with self.repo.connection() as db:
            row = db.execute('SELECT requested_revision,completed_revision FROM document_fact_requests WHERE archive_key=?', (key,)).fetchone()
        self.assertEqual((row['requested_revision'], row['completed_revision']), ('b'*64, 'a'*64))
        current = queue.get('newer-evidence')
        self.assertEqual((current['state'], current['attempts'], current['lease_token']), ('queued', 0, None))
