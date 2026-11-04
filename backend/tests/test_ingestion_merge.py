import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from app.ingestion_merge import merge_workspaces
from app.ingestion_routes import RouteChanged
from app.ingestion_work import request_association, begin_association, complete_association
from app.job_queue import LeaseLost
import test_ingestion_contracts as contracts


class MergeAssertions:
    def prepare(self):
        self.version('A')
        self.context['notice_id'] = '1/2026'
        payload = {'institution_id': 'institution-one', 'notice_id': '01/2026', 'identity_state': 'confirmed', 'kind': 'edition'}
        with self.repo.connection() as db:
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), 'workspace'))
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('alias', 'provisional:fixture', json.dumps(payload), 0))
        self.proof = {'method': 'verified fixture identity', 'citations': [{'source_url': 'https://publisher.example.org/edital.pdf', 'page': 1}]}

    def alias_association(self, unit='whole', context=None):
        return request_association(self.repo, 'alias', self.resource, unit, self.context if context is None else context,
                                   {'parent_url': 'https://publisher.example.org/alias'}, 'source')

    def test_merge_cancels_alias_execution_and_preserves_one_canonical_job(self):
        self.prepare()
        old = self.alias_association()
        old_job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, old_job)
        canonical = self.associate()
        self.assertTrue(merge_workspaces(self.repo, 'alias', 'workspace', self.proof)['merged'])
        with self.assertRaises((RouteChanged, LeaseLost)):
            complete_association(self.repo, old_job, execution['id'], {'stale': True})
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state IN ('queued','running')").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance WHERE association_id=?', (canonical,)).fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT state FROM contest_resources WHERE id=?', (old,)).fetchone()[0], 'suppressed')
            before = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', ('workspace',)).fetchone()[0]
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', ('workspace',)).fetchone()[0], before)

    def test_equivalent_provenance_does_not_reprocess_an_applied_canonical_input(self):
        self.prepare()
        canonical = self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        complete_association(self.repo, job, execution['id'], {'verified': True})
        self.alias_association()
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        with self.repo.connection() as db:
            row = db.execute('SELECT desired_generation,applied_generation,result FROM contest_resources WHERE id=?', (canonical,)).fetchone()
            self.assertEqual((row['desired_generation'], row['applied_generation']), (1, 1))
            self.assertEqual(json.loads(row['result']), {'verified': True})
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state IN ('queued','running')").fetchone()[0], 0)

    def test_new_identity_context_supersedes_a_running_canonical_generation(self):
        self.prepare()
        old_context = {key: value for key, value in self.context.items() if key != 'notice_id'}
        canonical = request_association(self.repo, 'workspace', self.resource, 'whole', old_context, {'path': 'canonical'}, 'source')
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        self.alias_association()
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        self.assertEqual(complete_association(self.repo, job, execution['id'], {'obsolete': True}).outcome, 'superseded')
        with self.repo.connection() as db:
            row = db.execute('SELECT desired_generation,applied_generation FROM contest_resources WHERE id=?', (canonical,)).fetchone()
            self.assertEqual((row['desired_generation'], row['applied_generation']), (2, 0))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state IN ('queued','running')").fetchone()[0], 1)

    def test_conflicting_document_context_retracts_current_facts_without_deep_work(self):
        self.prepare()
        canonical = request_association(self.repo, 'workspace', self.resource, 'whole',
            {**self.context, 'notice_id': '2/2026'}, {'path': 'mixed legacy fixture'}, 'source')
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        complete_association(self.repo, job, execution['id'], {'wrong_edition': True})
        self.alias_association()
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason,result FROM contest_resources WHERE id=?', (canonical,)).fetchone()
            self.assertEqual((row['state'], row['reason']), ('waiting', 'edition_ownership_requires_requalification'))
            self.assertIsNone(row['result'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_applications').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state IN ('queued','running')").fetchone()[0], 0)

    def test_different_editions_remain_separate_with_a_conflict_receipt(self):
        self.prepare()
        with self.repo.connection() as db:
            payload = {'institution_id': 'institution-one', 'notice_id': '02/2026', 'identity_state': 'confirmed'}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), 'alias'))
        result = merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        self.assertFalse(result['merged'])
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', ('alias',)).fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_identity_conflicts').fetchone()[0], 1)

    def test_act_locator_is_not_reused_after_raw_page_reflow(self):
        self.prepare()
        context = {**self.context, 'ownership': 'isolated_act', 'unit_locator': {'raw_revision': 1, 'start': {'page': 1}}}
        self.alias_association('act:one', context)
        self.version('B')
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason FROM contest_resources WHERE workspace_id=?', ('workspace',)).fetchone()
            self.assertEqual((row['state'], row['reason']), ('waiting', 'act_locator_requires_revalidation'))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state IN ('queued','running')").fetchone()[0], 0)

    def test_unproven_legacy_inventory_is_retained_without_becoming_canonical(self):
        self.prepare()
        self.alias_association()
        with self.repo.connection() as db:
            url = db.execute('SELECT url FROM linked_resources WHERE resource_key=?', (self.resource,)).fetchone()[0]
            for candidate in (url, 'https://publisher.example.org/unrelated.pdf'):
                db.execute('INSERT INTO workspace_documents VALUES (?,?,?,?,?,?,?)', ('alias', candidate, 'edital', 90, None, '{}', 0))
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_documents WHERE workspace_id=?', ('workspace',)).fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM workspace_documents WHERE workspace_id=?', ('alias',)).fetchone()[0], 2)


class IngestionMergeTest(MergeAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionMergePostgresTest(IngestionMergeTest):
    repository = contracts.IngestionPostgresTest.repository

    def test_merge_fences_an_independent_connection_before_result_commit(self):
        self.prepare()
        self.alias_association()
        job = self.queue.claim(['ingestion_reconcile'])
        started, release = Event(), Event()

        def process():
            execution = begin_association(self.repo, job)
            started.set()
            if not release.wait(5):
                raise TimeoutError('test did not release association')
            return complete_association(self.repo, job, execution['id'], {'old': True})

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(process)
            self.assertTrue(started.wait(5))
            merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
            release.set()
            with self.assertRaises((RouteChanged, LeaseLost)):
                future.result(timeout=5)
