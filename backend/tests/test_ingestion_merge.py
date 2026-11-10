import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

from app.ingestion_merge import merge_workspaces
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import IngestionContention, lock_admission_pool
from app.ingestion_work import request_association, begin_association, complete_association
from app.job_queue import LeaseLost
import test_ingestion_contracts as contracts
from test_ingestion_admission import AdmissionAssertions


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

    def test_scoped_permission_uses_the_canonical_row_identity(self):
        self.prepare()
        context = {**self.context, 'permission': {'workspace_id': 'alias', 'resource_key': self.resource, 'unit_key': 'whole'}}
        self.alias_association(context=context)
        # The database row owns identity; imported payloads may omit or retain an older ID.
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', ('workspace',)).fetchone()[0])
            payload['id'] = 'stale-import-id'
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), 'workspace'))
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        with self.repo.connection() as db:
            row = db.execute('SELECT desired_input FROM contest_resources WHERE workspace_id=?', ('workspace',)).fetchone()
            permission = json.loads(row['desired_input'])['context']['permission']
            self.assertEqual(permission, {'workspace_id': 'workspace', 'resource_key': self.resource, 'unit_key': 'whole'})

    def test_scoped_permission_does_not_require_identity_inside_payload(self):
        self.prepare()
        context = {**self.context, 'permission': {'workspace_id': 'alias', 'resource_key': self.resource, 'unit_key': 'whole'}}
        self.alias_association(context=context)
        merge_workspaces(self.repo, 'alias', 'workspace', self.proof)
        with self.repo.connection() as db:
            target = json.loads(db.execute('SELECT desired_input FROM contest_resources WHERE workspace_id=?', ('workspace',)).fetchone()[0])
        self.assertEqual(target['context']['permission']['workspace_id'], 'workspace')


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

    def test_alias_registration_and_merge_preserve_one_required_job(self):
        self.prepare()
        self.alias_association()
        start = Barrier(2)

        def merge():
            start.wait(timeout=5)
            return merge_workspaces(self.repo, 'alias', 'workspace', self.proof)

        def register():
            start.wait(timeout=5)
            try:
                return request_association(self.repo, 'alias', self.resource, 'whole', self.context,
                                           {'parent_url': 'concurrent-proof'}, 'source')
            except ValueError as error:
                if str(error) != 'Workspace alias changed; retry transaction':
                    raise
                return request_association(self.repo, 'alias', self.resource, 'whole', self.context,
                                           {'parent_url': 'concurrent-proof'}, 'source')

        with ThreadPoolExecutor(max_workers=2) as pool:
            merged, registered = pool.submit(merge), pool.submit(register)
            self.assertTrue(merged.result(timeout=10)['merged'])
            registered.result(timeout=10)
        canonical = self.associate('after concurrent producer')
        with self.repo.connection() as db:
            active = db.execute("SELECT payload FROM worker_jobs WHERE state IN ('queued','running')").fetchall()
            self.assertEqual([json.loads(row['payload'])['association_id'] for row in active], [canonical])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance WHERE association_id=?', (canonical,)).fetchone()[0], 3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources WHERE workspace_id=? AND state<>?', ('alias', 'suppressed')).fetchone()[0], 0)


class OfficialPermissionMergeTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job
    workspace = AdmissionAssertions.workspace
    downloaded_record = AdmissionAssertions.downloaded_record

    def test_current_official_grant_survives_merge_without_payload_identity(self):
        self.prepare()
        record, resource = self.downloaded_record()
        original = self.workspace(record)
        payload = json.loads(original['payload'])
        payload.pop('id', None)
        with self.repo.connection() as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('canonical', 'edition:verified-merge', json.dumps(payload), 0))
        old_job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, old_job)
        proof = {'method': 'confirmed institution and notice', 'citations': [{'source_url': record['url']}]}
        self.assertTrue(merge_workspaces(self.repo, original['id'], 'canonical', proof)['merged'])
        with self.assertRaises((RouteChanged, LeaseLost)):
            complete_association(self.repo, old_job, execution['id'], {'obsolete': True})
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        self.assertEqual(execution['input']['context']['permission']['workspace_id'], 'canonical')
        complete_association(self.repo, job, execution['id'], {'official_grant_retained': True})
        with self.repo.connection() as db:
            grant = db.execute('SELECT workspace_id,resource_key,active FROM ingestion_resource_grants').fetchone()
            self.assertEqual(dict(grant), {'workspace_id': 'canonical', 'resource_key': resource, 'active': 1})
            self.assertEqual(db.execute('SELECT workspace_id FROM workspace_record_links').fetchone()[0], 'canonical')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance WHERE association_id=?', (job['payload']['association_id'],)).fetchone()[0], 1)
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class OfficialPermissionMergePostgresTest(OfficialPermissionMergeTest):
    repository = contracts.IngestionPostgresTest.repository

    def test_busy_merge_worker_defers_and_retries_without_losing_work(self):
        from concurrent.futures import TimeoutError
        from app.ingestion_routes import capture_routes
        from app.ingestion_storage import transaction
        from app.worker import process_job

        self.prepare()
        record, _ = self.downloaded_record()
        original = self.workspace(record)
        with transaction(self.repo) as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('canonical', 'edition:merge-worker-fixture', original['payload'], 0))
            fence = capture_routes(db, ['shared-resources', 'source:' + self.source], 'v2')
            payload = {'source_id': self.source, 'alias_id': original['id'], 'canonical_id': 'canonical',
                       'proof': {'method': 'confirmed institution and notice', 'citations': [{'source_url': record['url']}]},
                       '_ingestion_fence': fence}
            self.queue.enqueue('ingestion_merge', 'merge:contention-fixture', payload, transaction=db)
        job = self.queue.claim(['ingestion_merge'])
        timed_out = False
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction(self.repo) as db:
                lock_admission_pool(db)
                running = pool.submit(process_job, self.repo, self.queue, job, '/unused/catalog.json')
                try:
                    outcome = running.result(timeout=3)
                except TimeoutError:
                    timed_out = True
            if timed_out:
                running.result(timeout=10)
        self.assertFalse(timed_out, 'Merge waited on the pool while holding source locks')
        self.assertEqual(outcome, 'deferred')
        queued = self.queue.get('merge:contention-fixture')
        self.assertEqual((queued['state'], queued['attempts']), ('queued', 0))
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
        retried = self.queue.claim(['ingestion_merge'])
        self.assertEqual(process_job(self.repo, self.queue, retried, '/unused/catalog.json'), 'merged')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?',
                                        (original['id'],)).fetchone()[0], 'canonical')

    def test_authority_revision_locks_workspace_before_projection(self):
        self.prepare()
        record, _ = self.downloaded_record()
        workspace = self.workspace(record)['id']
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.repo.connection() as holder:
                holder.execute('SELECT id FROM contest_workspaces WHERE id=? FOR UPDATE', (workspace,)).fetchone()
                pid = holder.execute('SELECT pg_backend_pid()').fetchone()[0]
                future = pool.submit(self.registry.revise, entry, entry['revision'], 'lock-order fixture')
                deadline = time.monotonic() + 8
                while not holder.execute('SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted AND ?=ANY(pg_blocking_pids(pid)))', (pid,)).fetchone()[0]:
                    if time.monotonic() >= deadline:
                        self.fail('Authority revision did not reach the workspace lock')
                    time.sleep(0.01)
                holder.execute("SET LOCAL lock_timeout='2s'")
                request = holder.execute('SELECT workspace_id FROM ingestion_projection_requests WHERE workspace_id=? FOR UPDATE', (workspace,)).fetchone()
                self.assertIsNotNone(request)
            future.result(timeout=10)
        self.assertEqual(self.registry.get(self.source)['authority_status'], 'rejected')

    def test_five_way_revocation_race_never_applies_stale_work(self):
        from app.ingestion_fetch import request_fetch
        self.prepare()
        record, resource = self.downloaded_record()
        original = self.workspace(record)
        second, = self.retain(self.record('second', document_url='https://publisher.example.org/journal/second.pdf'))
        from app.ingestion_admission import admit_record
        from app.ingestion_resources import record_version
        admit_record(self.repo, self.job(second))
        with self.repo.connection() as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('canonical', 'edition:five-way', original['payload'], 0))
            row = db.execute('SELECT desired_input FROM contest_resources WHERE workspace_id=? AND resource_key=?',
                             (original['id'], resource)).fetchone()
            next_resource = db.execute('SELECT resource_key FROM ingestion_resource_grants WHERE record_key=?',
                                       (second['record_key'],)).fetchone()['resource_key']
            document = json.loads(db.execute('SELECT payload FROM resource_versions WHERE resource_key=?', (resource,)).fetchone()['payload'])
            self.assertIsNone(db.execute('SELECT id FROM contest_resources WHERE resource_key=?', (next_resource,)).fetchone())
        record_version(self.repo, next_resource, {**document, 'url': second['document_url']})
        context = json.loads(row['desired_input'])['context']
        context['permission'] = {**context['permission'], 'resource_key': next_resource}
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        entry = self.registry.get(self.source)
        entry['authority_status'] = 'rejected'
        proof = {'method': 'confirmed institution and notice', 'citations': [{'source_url': record['url']}]}
        start, revoked = Barrier(5), Event()

        def register():
            start.wait(timeout=10)
            try:
                return request_association(self.repo, original['id'], next_resource, 'whole', context,
                                           {'record': 'five-way'}, self.source)
            except RouteChanged:
                return 'route-changed'
            except ValueError as error:
                if str(error) not in ('Workspace alias changed; retry transaction',
                                      'Permission belongs to another concurso/resource unit'):
                    raise
                return 'alias-changed'

        def apply():
            start.wait(timeout=10)
            if not revoked.wait(15):
                raise TimeoutError('authority revocation did not finish')
            try:
                return complete_association(self.repo, job, execution['id'], {'stale': True})
            except (RouteChanged, LeaseLost):
                return 'fenced'

        def refresh():
            start.wait(timeout=10)
            try:
                return request_fetch(self.repo, resource, self.source, int(time.time()), force=True)
            except RouteChanged:
                return 'route-changed'

        def revoke():
            start.wait(timeout=10)
            try:
                return self.registry.revise(entry, entry['revision'], 'five-way fixture revocation')
            finally:
                revoked.set()

        def merge():
            start.wait(timeout=10)
            try:
                return merge_workspaces(self.repo, original['id'], 'canonical', proof)
            except RouteChanged:
                return 'route-changed'
            except ValueError as error:
                if str(error) not in ('Association inputs changed; retry identity merge',
                                      'Workspace records changed; retry identity merge'):
                    raise
                return 'retry'

        with ThreadPoolExecutor(max_workers=5) as pool:
            futures = [pool.submit(fn) for fn in (register, apply, refresh, revoke, merge)]
            results = [future.result(timeout=25) for future in futures]
        self.assertEqual(results[1], 'fenced')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_applications').fetchone()[0], 0)
            active = db.execute("SELECT payload FROM worker_jobs WHERE kind IN ('ingestion_reconcile','ingestion_layout','ingestion_ocr') AND state IN ('queued','running')").fetchall()
            self.assertLessEqual(len(active), 2)
            identifiers = [json.loads(row['payload'])['association_id'] for row in active]
            self.assertEqual(len(identifiers), len(set(identifiers)))
            self.assertEqual(self.registry.get(self.source)['authority_status'], 'rejected')

    def test_merge_observes_record_before_workspace_lock_order(self):
        self.prepare()
        record, _ = self.downloaded_record()
        original = self.workspace(record)
        with self.repo.connection() as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('canonical', 'edition:lock-order-fixture', original['payload'], 0))
        proof = {'method': 'confirmed institution and notice', 'citations': [{'source_url': record['url']}]}
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.repo.connection() as owner:
                owner.execute('SELECT record_key FROM discovery_records WHERE source_id=? AND record_key=? FOR UPDATE',
                              (self.source, record['record_key'])).fetchone()
                pid = owner.execute('SELECT pg_backend_pid()').fetchone()[0]
                future = pool.submit(merge_workspaces, self.repo, original['id'], 'canonical', proof)
                deadline = time.monotonic() + 5
                while not owner.execute('SELECT EXISTS (SELECT 1 FROM pg_locks WHERE NOT granted AND ?=ANY(pg_blocking_pids(pid)))',
                                        (pid,)).fetchone()[0]:
                    if time.monotonic() >= deadline:
                        self.fail('Merge did not reach the record lock barrier')
                    time.sleep(0.01)
                # A permission/admission transaction already owns its discovery record.
                # It must be able to finish before the waiting identity merge proceeds.
                owner.execute("SET LOCAL lock_timeout='2s'")
                owner.execute('SELECT id FROM contest_workspaces WHERE id=? FOR UPDATE', (original['id'],)).fetchone()
            self.assertTrue(future.result(timeout=10)['merged'])

    def test_new_record_binding_retries_merge_before_workspace_locks(self):
        self.prepare()
        record, _ = self.downloaded_record()
        original = self.workspace(record)
        with self.repo.connection() as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,?)',
                       ('canonical', 'edition:new-record-fixture', original['payload'], 0))
        proof = {'method': 'confirmed institution and notice', 'citations': [{'source_url': record['url']}]}
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.repo.connection() as admission:
                lock_admission_pool(admission)
                future = pool.submit(merge_workspaces, self.repo, original['id'], 'canonical', proof)
                with self.assertRaises(IngestionContention):
                    future.result(timeout=5)
                # A deferred merge must not prevent the current owner from
                # binding a new record, which its next attempt must include.
                admission.execute('''INSERT INTO discovery_records
                    SELECT source_id,?,revision,kind,payload,outcome,budget,workspace_id,updated_at
                    FROM discovery_records WHERE source_id=? AND record_key=?''',
                    ('new-record', self.source, record['record_key']))
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', (original['id'],)).fetchone()[0])
            self.assertEqual(db.execute('SELECT workspace_id FROM discovery_records WHERE record_key=?', ('new-record',)).fetchone()[0], original['id'])
        self.assertTrue(merge_workspaces(self.repo, original['id'], 'canonical', proof)['merged'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records WHERE workspace_id=?', ('canonical',)).fetchone()[0], 2)
