import json
import os
from pathlib import Path
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from unittest.mock import patch

from app.catalog_projection import dispatch_catalog, invalidate_catalog
from app.domain import Opportunity
from app.job_queue import JobQueue
from app.worker import process_job


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'Isolated PostgreSQL required')
class CatalogConcurrencyTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1', 'DENTRO_DATA_DIR': self.folder.name})
        environment.start()
        self.addCleanup(environment.stop)
        schema = 'test_catalog_' + uuid.uuid4().hex
        with psycopg.connect(os.environ['DENTRO_TEST_DATABASE_URL'], autocommit=True) as db:
            db.execute('CREATE SCHEMA ' + schema)
        self.url = make_conninfo(os.environ['DENTRO_TEST_DATABASE_URL'], options='-csearch_path=' + schema)
        self.repo = PostgresRepository(self.url)
        self.queue = JobQueue(self.repo)
        self.path = str(Path(self.folder.name) / 'catalog.json')
        self.item = Opportunity('one', 'Analista de TI', 'Órgão', 'federal', 'published', 'confirmed_it',
            'MG', 'statutory', 'concurso', 'https://publisher.org.br/notice', details={'notice_id': '1/2026'})

    def test_update_and_queue_handoff_roll_back_together(self):
        with self.assertRaisesRegex(RuntimeError, 'abort'):
            with self.repo.connection() as db:
                db.execute('INSERT INTO opportunities VALUES (?,?,?)', ('one', json.dumps(asdict(self.item)), 'confirmed'))
                invalidate_catalog(db, 'one')
                raise RuntimeError('abort')
        with self.repo.connection() as db:
            for table in ('opportunities', 'catalog_dirty', 'worker_jobs'):
                self.assertEqual(db.execute('SELECT count(*) AS n FROM ' + table).fetchone()['n'], 0)

    def test_concurrent_revision_rejects_stale_projection_without_deadlock(self):
        import psycopg
        from app.postgres import Connection
        self.repo.put_reviewed_opportunity(self.item)
        job = self.queue.claim(['catalog_project'])
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(self.url) as writer:
                writer.execute('SELECT generation FROM catalog_dirty WHERE opportunity_id=%s FOR UPDATE', ('one',))
                future = pool.submit(process_job, self.repo, self.queue, job, self.path)
                deadline = time.monotonic() + 10
                with psycopg.connect(self.url, autocommit=True) as observer:
                    while True:
                        waiting = observer.execute("SELECT 1 FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'SELECT generation FROM catalog_dirty%FOR UPDATE' LIMIT 1").fetchone()
                        if waiting:
                            break
                        if time.monotonic() >= deadline:
                            self.fail('Projection did not reach the guarded commit')
                        time.sleep(.02)
                invalidate_catalog(Connection(writer), 'one')
            self.assertEqual(future.result(timeout=10), 'deferred')
        self.assertEqual(self.queue.get(job['job_key'])['attempts'], 0)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) AS n FROM catalog_records').fetchone()['n'], 0)
            self.assertEqual(db.execute('SELECT generation FROM catalog_dirty').fetchone()['generation'], 2)

    def test_two_contests_can_be_prepared_concurrently(self):
        from dataclasses import replace
        self.repo.put_reviewed_opportunity(self.item)
        self.repo.put_reviewed_opportunity(replace(self.item, id='two'))
        jobs = [self.queue.claim(['catalog_project']), self.queue.claim(['catalog_project'])]
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(process_job, self.repo, self.queue, job, self.path) for job in jobs]
            self.assertEqual([future.result(timeout=10) for future in futures], ['succeeded', 'succeeded'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) AS n FROM catalog_records').fetchone()['n'], 2)
            self.assertEqual(db.execute('SELECT revision FROM catalog_state').fetchone()['revision'], 2)

    def test_publication_acknowledges_only_the_generation_it_read(self):
        import psycopg
        from app.catalog_projection import project_catalog
        from app.snapshot import read_snapshot
        self.repo.put_reviewed_opportunity(self.item)
        job = self.queue.claim(['catalog_project'])
        project_catalog(self.repo, job)
        self.queue.finish(job)
        dispatch_catalog(self.repo, self.path, int(time.time()) + 60)
        job = self.queue.claim(['catalog_publish'])
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(self.url) as writer:
                writer.execute('SELECT revision FROM catalog_state WHERE id=1 FOR UPDATE')
                future = pool.submit(process_job, self.repo, self.queue, job, self.path)
                deadline = time.monotonic() + 10
                with psycopg.connect(self.url, autocommit=True) as observer:
                    while not observer.execute("SELECT 1 FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE 'SELECT published_revision FROM catalog_state%FOR UPDATE' LIMIT 1").fetchone():
                        if time.monotonic() >= deadline:
                            self.fail('Publisher did not reach its fenced acknowledgement')
                        time.sleep(.02)
                payload = json.loads(writer.execute('SELECT payload FROM catalog_records').fetchone()[0])
                payload['title'] = 'New prepared title'
                writer.execute('UPDATE catalog_records SET payload=%s,generation=generation+1', (json.dumps(payload),))
                writer.execute('UPDATE catalog_state SET revision=revision+1')
            self.assertEqual(future.result(timeout=10), 'succeeded')
        with self.repo.connection() as db:
            state = db.execute('SELECT revision,published_revision FROM catalog_state').fetchone()
        self.assertEqual((state['revision'], state['published_revision']), (2, 1))
        self.assertEqual(read_snapshot(self.path)['items'][0]['title'], self.item.title)
