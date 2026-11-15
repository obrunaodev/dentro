"""Exercise operation receipts and opt-in writer enforcement on real PostgreSQL."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
import tempfile
import unittest
import uuid
from unittest.mock import patch

import test_observation_reads as reads
from test_direct_observation_storage import enable_required_storage
import test_source_observation_storage as source_storage
from app.job_queue import JobQueue
from app.observation_commit_schema import SCHEMA
from app.scheduler import _run_source


class ObservationOperationsTest(unittest.TestCase):
    observation = source_storage.SourceObservationStorageTest.observation

    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        from app.postgres import PostgresRepository
        self.repo = PostgresRepository(self.repo.database_url)
        enable_required_storage(self.repo)
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {'DENTRO_DATA_DIR': folder.name, 'DENTRO_DOWNLOAD_RESERVE_BYTES': '0',
            'DENTRO_PROGRESSIVE_EXTRACTION': '1', 'DENTRO_CONTEST_FIRST': '0'})
        env.start(); self.addCleanup(env.stop)
        self.queue = JobQueue(self.repo)

    def job(self, key='operation'):
        self.queue.enqueue('fixture', key, {'source_id': 'official'})
        return self.queue.claim(['fixture'])

    def result(self, **extra):
        body = self.observation()
        body['documents'][0]['validation_policy'] = {'fixture': 'scan'}
        return {'status': 'partial', 'checked_at': '2026-11-15T00:00:00Z',
                'observations': [body], 'document_batch': {'next_offset': 0}, **extra}

    def rows(self, table):
        with self.repo.connection() as db:
            return [dict(row) for row in db.execute('SELECT * FROM '+table)]

    def test_post_commit_retry_preserves_run_observation_and_outbox_ids(self):
        job = self.job(); result = self.result()
        first = self.repo.record_source_run('official', result, job_lease=job)
        before = self.rows('source_observations'), self.rows('source_document_references'), self.rows('worker_jobs')
        again = self.repo.record_source_run('official', {**result, 'checked_at': '2026-11-15T01:00:00Z'}, job_lease=job)
        self.assertEqual(again, first)
        self.assertEqual((self.rows('source_observations'), self.rows('source_document_references'), self.rows('worker_jobs')), before)
        self.assertEqual(len(self.rows('observation_write_receipts')), 1)
        self.assertEqual(self.rows('source_runs')[0]['checked_at'], result['checked_at'])

    def test_two_connections_coalesce_the_same_committed_operation(self):
        job = self.job(); result = self.result()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.repo.record_source_run, 'official', deepcopy(result), job_lease=job) for _ in range(2)]
            runs = [future.result(timeout=30) for future in futures]
        self.assertEqual(runs[0], runs[1])
        for table in ('source_runs', 'source_observations', 'source_document_references', 'observation_write_receipts'):
            self.assertEqual(len(self.rows(table)), 1, table)

    def test_crash_before_receipt_commit_rolls_back_every_effect_then_retries(self):
        job = self.job()
        with self.repo.connection() as db:
            db.execute('CREATE TABLE st10_failure(enabled BOOLEAN)')
            db.execute('INSERT INTO st10_failure VALUES(true)')
            db.execute("""CREATE FUNCTION st10_fail_receipt() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                IF (SELECT enabled FROM st10_failure) THEN RAISE EXCEPTION 'ST10 receipt failure'; END IF;
                RETURN NEW; END $$""")
            db.execute('CREATE TRIGGER st10_fail_receipt BEFORE INSERT ON observation_write_receipts FOR EACH ROW EXECUTE FUNCTION st10_fail_receipt()')
        with self.assertRaisesRegex(Exception, 'ST10 receipt failure'):
            self.repo.record_source_run('official', self.result(), job_lease=job)
        for table in ('source_runs', 'source_observations', 'source_document_references',
                      'observation_write_receipts', 'observation_snapshots', 'observation_text_blobs'):
            self.assertEqual(self.rows(table), [], table)
        self.assertEqual(len(self.rows('worker_jobs')), 1)
        with self.repo.connection() as db:
            db.execute('UPDATE st10_failure SET enabled=false')
        run = self.repo.record_source_run('official', self.result(), job_lease=job)
        self.assertEqual(self.rows('observation_write_receipts')[0]['run_id'], run)
        self.assertEqual(self.queue.get(job['job_key'])['attempts'], job['attempts'])

    def test_reclaimed_job_resumes_materialization_without_network_or_newer_refresh_consumption(self):
        job = self.job(); result = self.result()
        checkpoint = self.repo.source_checkpoint('official')
        run = self.repo._persist_source_run('official', result, checkpoint, None, job)
        observed = self.rows('source_observations')[0]['id']
        user = self.repo.create_user('refresh-owner', 'fixture-password')
        self.repo.queue_collection_refresh(user, ['official'])
        pending = self.repo.pending_collection_refreshes()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        reclaimed = self.queue.claim(['fixture'])
        self.assertNotEqual(reclaimed['lease_token'], job['lease_token'])
        self.assertEqual(reclaimed['observation_operation_epoch'], job['observation_operation_epoch'])
        def forbidden(*args, **kwargs):
            raise AssertionError('Committed input must resume before another HTTP request')
        resumed = _run_source(self.repo, 'official', forbidden, job_lease=reclaimed)
        self.assertEqual(resumed['checked_at'], result['checked_at'])
        self.assertEqual(resumed['observations'][0]['id'], observed)
        self.assertEqual(len(self.rows('source_runs')), 1)
        self.assertEqual(self.repo.pending_collection_refreshes(), pending)
        self.assertIn('materialized_at', self.repo.source_run(run))

    def test_history_suboperations_cannot_resume_another_contest(self):
        from app.observation_operations import resume_source_write
        job = self.job()
        runs = [self.repo.record_source_run('history', self.result(focus_opportunity_id=focus,
            history_research_key='research'), job_lease=job) for focus in ('first', 'second')]
        for focus, run in zip(('first', 'second'), runs, strict=True):
            result = resume_source_write(self.repo, 'history', 'collection', job,
                suboperation={'focus': focus, 'research': 'research'})
            self.assertEqual(result['observations'][0]['run_id'], run)

    def test_new_enqueue_cycle_keeps_freshness_and_independent_history(self):
        job = self.job(); first = self.repo.record_source_run('official', self.result(), job_lease=job)
        self.queue.finish(job)
        fresh = self.job()
        self.assertEqual(fresh['id'], job['id'])
        self.assertNotEqual(fresh['observation_operation_epoch'], job['observation_operation_epoch'])
        second = self.repo.record_source_run('official', self.result(checked_at='2026-11-15T02:00:00Z'), job_lease=fresh)
        self.assertNotEqual(first, second)
        self.assertEqual(len(self.rows('observation_write_receipts')), 2)
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)

    def test_context_inputs_source_and_purpose_cannot_borrow_an_old_receipt(self):
        job = self.job()
        runs = [self.repo.record_source_run('official', self.result(), job_lease=job)]
        runs.append(self.repo.record_source_run('independent', self.result(), job_lease=job))
        runs.append(self.repo.record_source_run('official', self.result(collection_mode='backfill'), job_lease=job))
        changed = self.result(); changed['observations'][0]['documents'][0]['pages'][0]['text'] += ' changed'
        runs.append(self.repo.record_source_run('official', changed, job_lease=job))
        runs.append(self.repo.record_source_run('official', self.result(), expected_checkpoint=self.repo.source_checkpoint('official'), job_lease=job))
        self.assertEqual(len(set(runs)), 5)
        self.assertEqual(len(self.rows('observation_write_receipts')), 5)

    def test_unprovable_legacy_callers_keep_separate_audit_rows(self):
        self.repo.record_source_run('official', self.result())
        self.repo.record_source_run('official', self.result())
        job = self.job()
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET observation_operation_epoch=NULL WHERE id=?', (job['id'],))
        self.repo.record_source_run('official', self.result(), job_lease=job)
        self.repo.record_source_run('official', self.result(), job_lease=job)
        self.assertEqual(len(self.rows('source_runs')), 4)
        self.assertEqual(self.rows('observation_write_receipts'), [])
        self.assertEqual(len(self.rows('observation_text_blobs')), 1)

    def test_receipt_and_event_identity_are_immutable(self):
        job = self.job(); run = self.repo.record_source_run('official', self.result(), job_lease=job)
        before = self.rows('observation_write_receipts'), self.rows('source_runs')
        mutations = [("UPDATE observation_write_receipts SET purpose='forged'", ()),
            ("UPDATE source_runs SET source_id='foreign' WHERE id=?", (run,)),
            ("UPDATE source_runs SET checked_at='2099-01-01' WHERE id=?", (run,))]
        for query, args in mutations:
            with self.assertRaises(Exception) as caught, self.repo.connection() as db:
                db.execute(query, args)
            self.assertEqual(caught.exception.sqlstate, 'P0001')
        self.assertEqual((self.rows('observation_write_receipts'), self.rows('source_runs')), before)

    def test_required_mode_rejects_unaware_role_even_with_a_self_declared_capability(self):
        role = 'st10_legacy_'+uuid.uuid4().hex
        with self.repo.connection() as db:
            db.execute('CREATE ROLE '+role)
            db.execute('GRANT USAGE ON SCHEMA '+self.schema+' TO '+role)
            db.execute('GRANT SELECT ON ALL TABLES IN SCHEMA '+self.schema+' TO '+role)
            db.execute('GRANT INSERT,UPDATE ON source_runs,source_observations TO '+role)
            db.execute('GRANT INSERT ON source_document_references TO '+role)
            db.execute('GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA '+self.schema+' TO '+role)
        for body, reason in (({'url': 'https://publisher.example.org/metadata'}, 'canonical storage evidence'),
                             (self.observation(), 'heavy inline')):
            with self.subTest(body=reason), self.assertRaisesRegex(Exception, reason):
                with self.repo.connection() as db:
                    db.execute('SET LOCAL ROLE '+role)
                    db.execute("SELECT set_config('dentro.observation_writer','observation-storage-v1',true)")
                    db.execute("CREATE TEMP TABLE observation_storage_control(mode TEXT)")
                    db.execute("INSERT INTO pg_temp.observation_storage_control VALUES('inline_only')")
                    run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                                     ('official', 'partial', '2026-11-15', '{}')).lastrowid
                    db.execute('INSERT INTO source_observations(run_id,payload) VALUES(?,?)', (run, json.dumps(body)))
            self.assertTrue(db.raw.closed, 'A rejected COMMIT must close its connection')
        self.assertEqual(self.rows('source_runs'), [])
        self.assertEqual(self.rows('source_observations'), [])

    def test_unknown_heavy_metadata_is_not_mistaken_for_an_eligible_text_path(self):
        from app.observation_storage import prepare_storage, store_observation
        body = {'url': 'https://publisher.example.org/metadata', 'documents': {'text': 'x'*6000}}
        with self.repo.connection() as db:
            db.execute('BEGIN')
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                             ('official', 'partial', '2026-11-15', '{}')).lastrowid
            stored = store_observation(db, prepare_storage(json.dumps(body)), run)
            self.assertEqual(stored.storage_version, 1)
        self.assertEqual(self.repo.observation(stored.observation_id)['documents'], body['documents'])

    def test_required_mode_rejects_legacy_updates_without_losing_the_accepted_row(self):
        from app.observation_storage import prepare_storage, store_observation
        with self.repo.connection() as db:
            db.execute('BEGIN')
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES(?,?,?,?)',
                             ('official', 'partial', '2026-11-15', '{}')).lastrowid
            stored = store_observation(db, prepare_storage(json.dumps({'url': 'https://publisher.example.org/metadata'})), run)
        before = self.rows('source_observations'), self.rows('observation_listing_keys')
        for body, reason in (({'url': 'https://publisher.example.org/metadata', 'title': 'changed'}, 'canonical storage evidence'),
                             (self.observation(), 'heavy inline')):
            with self.subTest(reason=reason), self.assertRaisesRegex(Exception, reason):
                with self.repo.connection() as db:
                    db.execute('UPDATE source_observations SET payload=? WHERE id=?', (json.dumps(body), stored.observation_id))
            self.assertTrue(db.raw.closed)
        self.assertEqual((self.rows('source_observations'), self.rows('observation_listing_keys')), before)
        self.assertEqual(self.rows('source_document_references'), [])

    def test_additive_schema_replay_preserves_existing_rows_and_does_not_enable_a_mode(self):
        with self.repo.connection() as db:
            db.execute("UPDATE observation_storage_control SET mode='inline_only'")
        self.repo.record_source_run('official', self.result())
        tables = ('source_runs', 'source_observations', 'source_document_references', 'worker_jobs', 'observation_storage_control')
        before = {table: self.rows(table) for table in tables}
        with self.repo.connection() as db:
            db.raw.execute(SCHEMA); db.raw.execute(SCHEMA)
        self.assertEqual({table: self.rows(table) for table in tables}, before)
