from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
import json
import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from unittest.mock import patch

from app.ingestion_resources import record_version, register_resource
from app.ingestion_routes import RouteChanged, set_route
from app.ingestion_work import begin_association, complete_association, fail_association, repair_association_jobs, request_association
from app.job_queue import Acknowledged, JobQueue, LeaseLost


class IngestionContractsTest(unittest.TestCase):
    def setUp(self):
        # Existing contract fixtures exercise the explicit legacy transition independently of ingress tests.
        legacy=patch.dict(os.environ,{'DENTRO_PAGE_VALIDATION_MODE':'legacy'})
        legacy.start()
        self.addCleanup(legacy.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = self.repository(Path(directory.name) / 'test.sqlite')
        self.queue = JobQueue(self.repo)
        for route in ('shared-resources', 'source:source'):
            set_route(self.repo, route, 'v2', 0, {'reason': 'isolated fixture'})
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('workspace','edition:one','{}',0)")
        self.resource = register_resource(self.repo, 'source', 'https://publisher.example.org/edital.pdf?a=2&a=1')
        self.context = {'ownership': 'container', 'institution': 'institution-one', 'policy_revision': 1,
                        'permission': {'container': 'https://publisher.example.org/concurso/1', 'proof': 'fixture'}}

    def repository(self, path):
        return LocalRepository(str(path))

    def version(self, label, media_type='application/pdf', projection=None, prefix='source'):
        digest = hashlib.sha256(label.encode()).hexdigest()
        document = {'sha256': digest, 'archive_key': prefix + '/' + digest, 'media_type': media_type, 'url': 'https://publisher.example.org/edital.pdf'}
        return record_version(self.repo, self.resource, document, projection)

    def associate(self, edge='one', context=None):
        return request_association(self.repo, 'workspace', self.resource, 'whole',
            self.context if context is None else context, {'parent_url': edge, 'source_id': 'source'}, 'source')

    def row(self, table, key, value):
        with self.repo.connection() as db:
            return dict(db.execute(f'SELECT * FROM {table} WHERE {key}=?', (value,)).fetchone())

    def test_provenance_paths_do_not_create_processing_generations(self):
        self.version('A')
        keys = {self.associate(str(index)) for index in range(100)}
        self.assertEqual(len(keys), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 100)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 1)
        self.assertEqual(self.row('contest_resources', 'id', keys.pop())['desired_generation'], 1)

    def test_many_raw_revisions_coalesce_to_one_outstanding_job(self):
        for number in range(100):
            self.version(str(number))
            association = self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        self.assertEqual(execution['generation'], 100)
        self.assertEqual(execution['input']['raw_revision'], 100)
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 0)

    def test_ten_thousand_evidence_edges_need_one_reconciliation(self):
        self.version('A')
        edges = [{'parent_url': f'https://publisher.example.org/path/{number}'} for number in range(10000)]
        request_association(self.repo, 'workspace', self.resource, 'whole', self.context, edges, 'source')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 10000)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 1)

    def test_shared_bytes_keep_distinct_concurso_associations(self):
        self.version('A')
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('other','edition:other','{}',0)")
        first = self.associate()
        second = request_association(self.repo, 'other', self.resource, 'whole', self.context,
            {'parent_url': 'second-edition', 'source_id': 'source'}, 'source')
        self.assertNotEqual(first, second)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs WHERE kind=?', ('ingestion_reconcile',)).fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)

    def test_content_reversion_preserves_chronology(self):
        for number, label in enumerate(('A', 'B', 'A'), 1):
            self.assertEqual(self.version(label)['raw_revision'], number)
            association = self.associate()
            job = self.queue.claim(['ingestion_reconcile'])
            execution = begin_association(self.repo, job)
            complete_association(self.repo, job, execution['id'], {'value': label})
        current = self.row('contest_resources', 'id', association)
        self.assertEqual(current['applied_generation'], 3)
        self.assertEqual(json.loads(current['result']), {'value': 'A'})

    def test_superseded_completion_preserves_one_newer_continuation(self):
        self.version('A')
        association = self.associate()
        old_job = self.queue.claim(['ingestion_reconcile'])
        old_execution = begin_association(self.repo, old_job)
        self.version('B')
        self.associate()
        self.assertEqual(old_execution['input']['document']['sha256'], hashlib.sha256(b'A').hexdigest())
        self.assertEqual(complete_association(self.repo, old_job, old_execution['id'], {'old': True}), Acknowledged('superseded'))
        current = self.row('contest_resources', 'id', association)
        self.assertEqual(current['applied_generation'], 0)
        self.assertIsNone(current['result'])
        new_job = self.queue.claim(['ingestion_reconcile'])
        new_execution = begin_association(self.repo, new_job)
        complete_association(self.repo, new_job, new_execution['id'], {'value': 'B'})
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 2)

    def test_superseded_completion_does_not_revive_nonrunnable_inputs(self):
        self.version('A')
        for state in ('waiting', 'suppressed', 'failed'):
            with self.subTest(state=state):
                association = request_association(self.repo, 'workspace', self.resource, 'unit:' + state,
                                                  self.context, {'reason': state}, 'source')
                job = self.queue.claim(['ingestion_reconcile'])
                execution = begin_association(self.repo, job)
                with self.repo.connection() as db:
                    db.execute('UPDATE contest_resources SET state=?,desired_generation=desired_generation+1 WHERE id=?',
                               (state, association))
                self.assertEqual(complete_association(self.repo, job, execution['id'], {'obsolete': True}), Acknowledged('superseded'))
                self.assertEqual(self.row('contest_resources', 'id', association)['state'], state)
                self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 0)
                self.assertIsNone(self.queue.claim(['ingestion_reconcile']))

    def test_unchanged_bytes_and_archive_alias_do_not_repeat_work(self):
        self.version('A')
        self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        complete_association(self.repo, job, execution['id'], {'complete': True})
        self.assertEqual(self.version('A', prefix='other'), {'raw_revision': 1, 'semantic_generation': 1})
        self.associate('another parent')
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))

    def test_raw_only_html_changes_do_not_reclassify_but_changed_links_do(self):
        projection = {'text': 'Concurso público', 'links': ['https://publisher.example.org/one.pdf']}
        self.assertEqual(self.version('raw A', 'text/html', projection)['semantic_generation'], 1)
        association = self.associate()
        self.assertEqual(self.version('raw B', 'text/html', projection), {'raw_revision': 2, 'semantic_generation': 1})
        self.associate()
        self.assertEqual(self.row('contest_resources', 'id', association)['desired_generation'], 1)
        projection['links'].append('https://publisher.example.org/two.pdf')
        self.assertEqual(self.version('raw C', 'text/html', projection)['semantic_generation'], 2)

    def test_lost_lease_cannot_write_or_acknowledge(self):
        self.version('A')
        association = self.associate()
        old = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, old)
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (old['id'],))
        replacement = self.queue.claim(['ingestion_reconcile'])
        with self.assertRaises(LeaseLost):
            complete_association(self.repo, old, execution['id'], {'stale': True})
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 0)
        self.assertEqual(self.queue.get(old['job_key'])['lease_token'], replacement['lease_token'])

    def test_atomic_commit_is_not_applied_twice_after_process_return_failure(self):
        self.version('A')
        association = self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        complete_association(self.repo, job, execution['id'], {'accepted': True})
        with self.assertRaises(LeaseLost):
            complete_association(self.repo, job, execution['id'], {'accepted': True})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_applications').fetchone()[0], 1)
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 1)
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'succeeded')

    def test_database_failure_rolls_back_result_generation_and_ack(self):
        self.version('A')
        association = self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        original = self.repo.connection

        @contextmanager
        def failing_connection():
            with original() as db:
                yield db
                raise RuntimeError('simulated connection failure before commit')

        with patch.object(self.repo, 'connection', failing_connection), self.assertRaises(RuntimeError):
            complete_association(self.repo, job, execution['id'], {'accepted': True})
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 0)
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'running')

    def test_route_epoch_change_fences_existing_execution(self):
        self.version('A')
        self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'cutover'})
        with self.assertRaises(RouteChanged):
            complete_association(self.repo, job, execution['id'], {'stale': True})
        self.queue.cancel_superseded(job, 'route changed')
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'cancelled')

    def test_shared_owner_pauses_legacy_producers_without_crashing_dispatch(self):
        self.assertIsNone(self.queue.enqueue('document_links', 'legacy-fetch', {'source_id': 'source'}))
        self.assertEqual(self.queue.summary(), [])

    def test_auxiliary_legacy_consumers_cannot_bypass_shared_ownership(self):
        for kind in ('workspace_backfill', 'semantic_index', 'layout_validation', 'processing_recovery', 'publication_reassessment'):
            self.assertIsNone(self.queue.enqueue(kind, 'legacy-' + kind, {}))
        self.assertEqual(self.queue.summary(), [])

    def test_paused_jobs_cannot_be_revived_or_promoted_by_old_ownership(self):
        set_route(self.repo, 'shared-resources', 'legacy', 1, {'reason': 'isolated legacy fixture'})
        job = self.queue.enqueue('layout_validation', 'legacy-layout', {})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE id=?", (job,))
        set_route(self.repo, 'shared-resources', 'paused', 2, {'reason': 'migration pause'})
        self.assertFalse(self.queue.retry(job))
        self.assertEqual(self.queue.get('legacy-layout')['state'], 'dead')
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='queued' WHERE id=?", (job,))
        self.assertFalse(self.queue.promote('legacy-layout', {}))
        self.assertEqual(self.queue.get('legacy-layout')['priority'], 0)

    def test_shadow_route_cannot_write_canonical_production_work(self):
        set_route(self.repo, 'shared-resources', 'shadow', 1, {'reason': 'shadow has separate storage'})
        with self.assertRaises(RouteChanged):
            register_resource(self.repo, 'source', 'https://publisher.example.org/other.pdf')

    def test_unchanged_discovery_does_not_revive_failed_generation(self):
        self.version('A')
        association = self.associate()
        for number in range(5):
            job = self.queue.claim(['ingestion_reconcile'])
            execution = begin_association(self.repo, job)
            self.assertEqual(fail_association(self.repo, job, execution['id'], 'reader timeout'),
                             Acknowledged('failed' if number == 4 else 'retry'))
            with self.repo.connection() as db:
                db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
        self.assertEqual(self.row('contest_resources', 'id', association)['state'], 'failed')
        self.associate('new path')
        repair_association_jobs(self.repo)
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))
        self.version('B')
        self.associate()
        self.assertIsNotNone(self.queue.claim(['ingestion_reconcile']))

    def test_repair_skips_association_with_paused_route(self):
        self.version('A')
        association = self.associate()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE job_key=?", ('contest_resource:' + association,))
        set_route(self.repo, 'source:source', 'paused', 1, {'reason': 'source paused'})
        self.assertEqual(repair_association_jobs(self.repo), 1)
        self.assertEqual(self.queue.get('contest_resource:' + association)['state'], 'cancelled')

    def test_alias_resolution_prevents_duplicate_new_association(self):
        self.version('A')
        expected = self.associate()
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at,canonical_id) VALUES ('alias','old','{}',0,'workspace')")
        actual = request_association(self.repo, 'alias', self.resource, 'whole', self.context, {'parent_url': 'alias'}, 'source')
        self.assertEqual(actual, expected)

    def test_alias_change_during_execution_fences_old_results(self):
        self.version('A')
        self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('canonical','edition:canonical','{}',0)")
            db.execute("UPDATE contest_workspaces SET canonical_id='canonical' WHERE id='workspace'")
        with self.assertRaises(RouteChanged):
            complete_association(self.repo, job, execution['id'], {'stale': True})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_applications').fetchone()[0], 0)

    def test_legacy_worker_checks_route_before_calling_network(self):
        from app.worker import process_job
        set_route(self.repo, 'shared-resources', 'legacy', 1, {'reason': 'fixture compatibility'})
        set_route(self.repo, 'source:source', 'legacy', 1, {'reason': 'fixture compatibility'})
        self.queue.enqueue('collection', 'old-collection', {'source_id': 'source', 'mode': 'daily'})
        job = self.queue.claim(['collection'])
        set_route(self.repo, 'shared-resources', 'paused', 2, {'reason': 'maintenance'})

        def forbidden_network(*args, **kwargs):
            self.fail('A fenced worker reached the network boundary')

        self.assertEqual(process_job(self.repo, self.queue, job, '/tmp/unused-ingestion-snapshot', forbidden_network), 'superseded')
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'cancelled')

    def test_publication_owner_change_fences_the_old_publisher(self):
        from app.job_queue import verify_lease
        set_route(self.repo, 'catalog-publication', 'legacy', 0, {'reason': 'compatibility publisher'})
        self.queue.enqueue('catalog_publish', 'publisher', {})
        job = self.queue.claim(['catalog_publish'])
        set_route(self.repo, 'catalog-publication', 'paused', 1, {'reason': 'rollback fence'})
        with self.repo.connection() as db, self.assertRaises(RouteChanged):
            verify_lease(db, job)

    def test_legacy_materialization_writes_check_ownership_again(self):
        from app.domain import Opportunity
        from app.extraction_jobs import register_documents
        set_route(self.repo, 'shared-resources', 'legacy', 1, {'reason': 'compatibility'})
        set_route(self.repo, 'source:source', 'legacy', 1, {'reason': 'compatibility'})
        self.queue.enqueue('collection', 'old-collection', {'source_id': 'source', 'mode': 'daily'})
        job = self.queue.claim(['collection'])
        set_route(self.repo, 'shared-resources', 'paused', 2, {'reason': 'cutover after evidence commit'})
        item = Opportunity('candidate', 'Concurso', 'Official institution', 'state', 'authorized',
                           'unconfirmed', None, 'unknown', 'concurso', 'https://publisher.example.org/')
        with self.assertRaises(RouteChanged):
            register_documents(self.repo, [], job)
        with self.assertRaises(RouteChanged):
            self.repo.put_reviewed_opportunity(item, automatic=True, job_lease=job)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionPostgresTest(IngestionContractsTest):
    def repository(self, path):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'ingestion_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        return PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))

    def test_concurrent_first_registration_has_one_association_and_job(self):
        self.version('A')
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(self.associate, [str(index) for index in range(24)]))
        self.assertEqual(len(set(results)), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 24)

    def test_concurrent_ten_thousand_provenance_edges_coalesce(self):
        self.version('A')
        def submit(batch):
            edges = [{'parent_url': f'https://publisher.example.org/{number}', 'origin_group': number % 2}
                     for number in range(batch * 1000, (batch + 1) * 1000)]
            return request_association(self.repo, 'workspace', self.resource, 'whole', self.context, edges, 'source')
        with ThreadPoolExecutor(max_workers=4) as pool:
            associations = list(pool.map(submit, range(10)))
        self.assertEqual(len(set(associations)), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 10000)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)

    def test_concurrent_resource_registration_reuses_legacy_url_identity(self):
        url = 'https://publisher.example.org/another.pdf'
        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = list(pool.map(lambda _: register_resource(self.repo, 'source', url), range(16)))
        self.assertEqual(len(set(keys)), 1)

    def test_refresh_between_execution_start_and_commit_uses_real_connections(self):
        self.version('A')
        association = self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        pinned, release = Event(), Event()

        def processing():
            execution = begin_association(self.repo, job)
            pinned.set()
            if not release.wait(5):
                raise TimeoutError('test did not release execution')
            return complete_association(self.repo, job, execution['id'], {'old': True})

        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(processing)
            self.assertTrue(pinned.wait(5))
            self.version('B')
            self.associate()
            release.set()
            self.assertEqual(future.result(timeout=5), Acknowledged('superseded'))
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 0)
        self.assertIsNotNone(self.queue.claim(['ingestion_reconcile']))
