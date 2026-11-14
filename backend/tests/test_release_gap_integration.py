"""Integrate the pinned official edition with guarded catalog and consultation consumers."""
import json
import os
from datetime import datetime
import unittest
from unittest.mock import patch

from app.catalog_projection import catalog_items
from app.ingestion_fact_policy import fact_policy
from app.ingestion_projection import _workspace_facts, dispatch_workspace_projections, project_workspace
from app.ingestion_routes import set_route
from app.ingestion_workspace_text import workspace_chat_documents
import test_official_source_qualification as official
from test_full_edition_validation import FullEditionReplay


class ReleaseGapReplay(FullEditionReplay):
    def bootstrap(self):
        super().bootstrap()
        self.private_user = self.repo.create_user('unrelated-private-user', 'fixture-only-secret')
        with self.repo.connection() as db:
            db.execute('UPDATE users SET profile_text=? WHERE id=?', ('Preserve unrelated private profile', self.private_user))
            self.private_before = dict(db.execute('SELECT * FROM users WHERE id=?', (self.private_user,)).fetchone())
        self.queue.enqueue('unrelated_task', 'unrelated-work', {'private': 'preserve'})
        self.unrelated_before = self.queue.get('unrelated-work')

    def _consumer_snapshot(self):
        with self.repo.connection() as db:
            counts = {table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                      for table in ('page_validation_candidates', 'page_validation_decisions',
                                    'page_validation_requests', 'processing_turns', 'worker_jobs')}
        return counts

    def _verify_catalog_and_reads(self):
        workspace = self.receipt['units'][0]['workspace_id']
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated P10 publication gate'})
        queued = dispatch_workspace_projections(self.repo, {self.source})
        assert len(queued) == 1, queued
        job = self.queue.claim(['ingestion_project'])
        assert job is not None
        result = project_workspace(self.repo, job, datetime.fromisoformat('2026-11-14T12:00:00-03:00'))
        assert result.outcome == 'workspace_projected', result
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0])
        self.step('catalog_projection_checked', inclusion=payload['catalog_decision']['inclusion'],
                  stage=payload['catalog_decision']['stage'], reason=payload['catalog_decision']['reason'])
        # This original 2025 opening is historical; it must never become an active 2026 opportunity.
        assert payload['catalog_decision']['inclusion'] == 'excluded', payload['catalog_decision']
        assert payload['catalog_decision']['stage'] == 'registration_closed', payload['catalog_decision']
        assert payload['profile_analysis_allowed'] is False
        before = self._consumer_snapshot()
        with patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1'}):
            assert catalog_items(self.repo) == []
        with patch('subprocess.Popen', side_effect=AssertionError('Approved consultation attempted subprocess extraction')):
            for _ in range(2):
                documents = workspace_chat_documents(self.repo, workspace)['documents']
                assert len(documents) == 2
                facts, _, _ = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
                assert len(facts) > 0
        assert self._consumer_snapshot() == before, 'Approved reads scheduled redundant extraction or validation'
        self.step('catalog_and_consultation_reuse_approved_evidence', documents=2)
        return workspace

    def _verify_all_selections_removed(self, workspace):
        digest = self.edition['document']['sha256']
        with self.repo.connection() as db:
            rows = [tuple(row.values()) for row in db.execute('SELECT * FROM page_validation_selections WHERE document_sha256=?', (digest,))]
            facts_before = db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0]
            db.execute('DELETE FROM page_validation_selections WHERE document_sha256=?', (digest,))
        try:
            assert workspace_chat_documents(self.repo, workspace)['documents'] == []
            facts, inputs, _ = _workspace_facts(self.repo, workspace, fact_policy(self.repo)['version'])
            assert facts == [] and inputs == []
            with patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1'}):
                assert catalog_items(self.repo) == []
            with self.repo.connection() as db:
                assert db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0] == facts_before
        finally:
            with self.repo.connection() as db:
                db.executemany('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)', rows)
        assert len(workspace_chat_documents(self.repo, workspace)['documents']) == 2
        self.step('all_removed_selections_withhold_facts_and_chat_without_deleting_history')

    def run(self):
        result = super().run()
        workspace = self._verify_catalog_and_reads()
        self._verify_all_selections_removed(workspace)
        with self.repo.connection() as db:
            assert dict(db.execute('SELECT * FROM users WHERE id=?', (self.private_user,)).fetchone()) == self.private_before
        assert self.queue.get('unrelated-work') == self.unrelated_before
        from backend_verification_receipt import inspect_backend_decisions
        assert result['backend_decisions'] == inspect_backend_decisions(self)
        result['p10_original_workflow_verified'] = True
        self.step('p10_original_workflow_verified', private_account_preserved=True, unrelated_job_preserved=True)
        return result


class ReleaseGapOriginalTest(official.OfficialQualificationTest):
    def test_original_source_uses_normal_workflow(self):
        with patch.object(official, 'OfficialQualificationReplay', ReleaseGapReplay):
            super().test_original_source_uses_normal_workflow()


class ReleaseGapRevisionTest(unittest.TestCase):
    from test_reassessment_turns import ReassessmentTurnsTest as _fixture
    setUp = _fixture.setUp
    repository = _fixture.repository
    seed = _fixture.seed
    claim = _fixture.claim

    def complete_revision(self):
        from app.document_facts import publish_document_facts
        from app.job_queue import Acknowledged
        for _ in range(12):
            job = self.claim()
            self.assertIsNotNone(job)
            result = publish_document_facts(self.repo, job)
            if not isinstance(result, Acknowledged):
                self.queue.finish(job)
                return
        self.fail('Small revision fixture exceeded 12 bounded turns')

    def test_fresh_revision_after_completion_is_processed_once(self):
        from app.document_facts import dispatch_document_facts
        self.seed(total=2, unrelated=5)
        self.complete_revision()
        with self.repo.connection() as db:
            completed = db.execute('SELECT completed_revision FROM document_fact_requests').fetchone()[0]
            self.assertEqual(completed, '1' * 64)
            before = db.execute('SELECT COUNT(*) FROM source_runs').fetchone()[0]
            db.execute('UPDATE document_fact_requests SET requested_revision=?', ('2' * 64,))
        dispatch_document_facts(self.repo, self.queue)
        self.complete_revision()
        with self.repo.connection() as db:
            request = db.execute('SELECT requested_revision,completed_revision FROM document_fact_requests').fetchone()
            self.assertEqual((request[0], request[1]), ('2' * 64, '2' * 64))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_runs').fetchone()[0], before + 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state='running'").fetchone()[0], 0)
        dispatch_document_facts(self.repo, self.queue)
        self.assertIsNone(self.claim())
