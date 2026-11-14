from postgres_fixtures import PostgreSQLFixture as LocalRepository
import fcntl
import io
import json
import os
from contextlib import redirect_stdout
from dataclasses import asdict, replace
from pathlib import Path
import re
import tempfile
import time
import unittest
from unittest.mock import patch

from app.catalog_projection import (bootstrap_catalog, catalog_items, dispatch_catalog,
    invalidate_catalog, project_catalog, publish_catalog, request_snapshot)
from app.domain import Opportunity
from app.job_queue import JobQueue, LeaseLost
from app.snapshot import export_snapshot, read_snapshot
from app.worker import process_job


class CatalogProjectionTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.root = Path(self.folder.name)
        self.environment = patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1', 'DENTRO_DATA_DIR': self.folder.name})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.repo = LocalRepository(str(self.root / 'catalog.sqlite'))
        self.queue = JobQueue(self.repo)
        self.path = str(self.root / 'public/catalog.json')
        self.item = Opportunity('one', 'Analista de TI', 'Órgão', 'federal', 'published', 'confirmed_it',
            'MG', 'statutory', 'concurso', 'https://publisher.org.br/notice', details={'notice_id': '1/2026'})

    def project(self):
        dispatch_catalog(self.repo, self.path, int(time.time()))
        while (job := self.queue.claim(['catalog_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.path), 'succeeded')

    def publish(self):
        dispatch_catalog(self.repo, self.path, int(time.time()) + 60)
        job = self.queue.claim(['catalog_publish'])
        self.assertIsNotNone(job)
        self.assertEqual(process_job(self.repo, self.queue, job, self.path), 'succeeded')
        return read_snapshot(self.path)

    def test_changes_commit_with_coalesced_jobs_and_only_publish_after_projection(self):
        self.assertTrue(self.repo.put_reviewed_opportunity(self.item))
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT count(*) AS n FROM worker_jobs WHERE kind='catalog_project'").fetchone()['n'], 1)
        self.assertFalse(Path(self.path).exists())
        self.project()
        self.assertFalse(Path(self.path).exists())
        snapshot = self.publish()
        self.assertEqual([item['id'] for item in snapshot['items']], ['one'])
        self.assertEqual(catalog_items(self.repo, 'one')[0]['title'], self.item.title)

    def test_queue_handoff_rolls_back_with_the_opportunity(self):
        with self.assertRaisesRegex(RuntimeError, 'abort'):
            with self.repo.connection() as db:
                db.execute('INSERT INTO opportunities VALUES (?,?,?)', ('one', json.dumps(asdict(self.item)), 'confirmed'))
                invalidate_catalog(db, 'one')
                raise RuntimeError('abort transaction')
        with self.repo.connection() as db:
            for table in ('opportunities', 'catalog_dirty', 'worker_jobs'):
                self.assertEqual(db.execute('SELECT count(*) AS n FROM ' + table).fetchone()['n'], 0)

    def test_publisher_coalesces_changes_until_the_interval_expires(self):
        self.repo.put_reviewed_opportunity(self.item)
        self.project()
        first = self.publish()
        self.repo.put_reviewed_opportunity(replace(self.item, title='Updated'), first['items'][0]['revision'])
        self.project()
        with self.repo.connection() as db:
            published_at = db.execute('SELECT last_published_at FROM catalog_state').fetchone()['last_published_at']
        dispatch_catalog(self.repo, self.path, published_at + 5)
        self.assertEqual(self.queue.get('catalog_publish')['state'], 'succeeded')
        dispatch_catalog(self.repo, self.path, published_at + 30)
        dispatch_catalog(self.repo, self.path, published_at + 31)
        self.assertEqual(self.queue.get('catalog_publish')['state'], 'queued')

    def test_daily_refresh_is_queued_once_without_scanning_document_history(self):
        self.repo.put_reviewed_opportunity(self.item)
        self.project()
        with self.repo.connection() as db:
            generation = db.execute('SELECT generation FROM catalog_dirty').fetchone()['generation']
            db.execute("UPDATE catalog_state SET calendar_day='2000-01-01'")
        dispatch_catalog(self.repo, self.path, int(time.time()))
        dispatch_catalog(self.repo, self.path, int(time.time()))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT generation FROM catalog_dirty').fetchone()['generation'], generation + 1)

    def test_new_publication_evidence_invalidates_only_its_linked_contest(self):
        source = 'configured-publisher'
        observation = {'url': 'https://publisher.org.br/notice', 'title': 'Publicação original'}
        run = self.repo.record_source_run(source, {'status': 'partial', 'checked_at': '2026-11-01T10:00:00Z',
            'observations': [observation]})
        origin = self.repo.source_observations(run)[0]
        self.repo.put_reviewed_opportunity(replace(self.item, observation_id=origin['id']))
        self.repo.put_reviewed_opportunity(replace(self.item, id='unrelated'))
        self.project()
        with self.repo.connection() as db:
            before = {row['opportunity_id']: row['generation'] for row in db.execute('SELECT * FROM catalog_dirty')}
        self.repo.record_source_run(source, {'status': 'partial', 'checked_at': '2026-11-01T11:00:00Z',
            'observations': [{**observation, 'title': 'Nova publicação no mesmo concurso'}]})
        with self.repo.connection() as db:
            after = {row['opportunity_id']: row['generation'] for row in db.execute('SELECT * FROM catalog_dirty')}
        self.assertGreater(after['one'], before['one'])
        self.assertEqual(after['unrelated'], before['unrelated'])

    def test_change_during_running_job_is_recovered_after_completion(self):
        self.repo.put_reviewed_opportunity(self.item)
        self.project()
        revision = catalog_items(self.repo, 'one')[0]['revision']
        self.repo.put_reviewed_opportunity(replace(self.item, title='Novo título'), revision)
        job = self.queue.claim(['catalog_project'])
        project_catalog(self.repo, job)
        with self.repo.connection() as db:
            invalidate_catalog(db, 'one')
        self.queue.finish(job)
        self.project()
        with self.repo.connection() as db:
            row = db.execute('''SELECT dirty.generation AS requested,record.generation AS prepared
                FROM catalog_dirty dirty JOIN catalog_records record ON record.opportunity_id=dirty.opportunity_id''').fetchone()
        self.assertEqual(row['requested'], row['prepared'])
        self.assertEqual(catalog_items(self.repo, 'one')[0]['title'], 'Novo título')

    def test_excluded_contest_is_removed_without_touching_other_records(self):
        self.repo.put_reviewed_opportunity(self.item)
        self.repo.put_reviewed_opportunity(replace(self.item, id='two'))
        self.project()
        original = self.publish()
        other = catalog_items(self.repo, 'two')[0]
        revision = next(item for item in original['items'] if item['id'] == 'one')['revision']
        self.repo.put_reviewed_opportunity(replace(self.item, role_status='other'), revision)
        self.project()
        snapshot = self.publish()
        self.assertEqual([item['id'] for item in snapshot['items']], ['two'])
        self.assertEqual(catalog_items(self.repo, 'two')[0], other)

    def test_publisher_cannot_read_historical_tables(self):
        self.repo.put_reviewed_opportunity(self.item)
        self.project()
        dispatch_catalog(self.repo, self.path, int(time.time()) + 60)
        job = self.queue.claim(['catalog_publish'])
        from app.postgres import Connection
        execute = Connection.execute
        def restricted_execute(db, statement, *args, **kwargs):
            if re.search(r'\b(source_observations|opportunity_versions|document_page_versions)\b', statement, re.I):
                raise AssertionError('Publisher accessed historical tables')
            return execute(db, statement, *args, **kwargs)
        with patch.object(Connection, 'execute', restricted_execute):
            result = publish_catalog(self.repo, job, self.path)
        self.assertEqual(result['item_count'], 1)
        self.queue.finish(job)

    def test_failed_publication_preserves_snapshot_and_unacknowledged_revision(self):
        self.repo.put_reviewed_opportunity(self.item)
        self.project()
        before = self.publish()
        self.repo.put_reviewed_opportunity(replace(self.item, title='Changed title'), before['items'][0]['revision'])
        self.project()
        dispatch_catalog(self.repo, self.path, int(time.time()) + 60)
        job = self.queue.claim(['catalog_publish'])
        with patch('app.snapshot.os.replace', side_effect=OSError('disk unavailable')):
            with self.assertRaises(OSError):
                publish_catalog(self.repo, job, self.path)
        self.assertEqual(read_snapshot(self.path), before)
        with self.repo.connection() as db:
            state = db.execute('SELECT * FROM catalog_state').fetchone()
        self.assertGreater(state['revision'], state['published_revision'])

    def test_bootstrap_preserves_existing_publication_until_records_are_prepared(self):
        self.repo.put_reviewed_opportunity(self.item)
        previous = export_snapshot(self.repo, self.path)
        bootstrap_catalog(self.repo, self.path)
        self.assertEqual(catalog_items(self.repo), previous['items'])
        requested = request_snapshot(self.repo, self.path)
        self.assertTrue(requested['catalog_pending'])
        self.assertEqual(read_snapshot(self.path), previous)

    def test_expired_projection_lease_cannot_write_a_record(self):
        self.repo.put_reviewed_opportunity(self.item)
        job = self.queue.claim(['catalog_project'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        with self.assertRaises(LeaseLost):
            project_catalog(self.repo, job)
        self.assertEqual(catalog_items(self.repo), [])

    def test_classification_does_not_wait_for_the_publication_file_lock(self):
        from app.document_facts import request_document_facts
        from app.document_quality import POLICY_VERSION
        archive = 'source/' + 'a' * 64
        with self.repo.connection() as db:
            db.execute('''INSERT INTO document_processing VALUES (?,?,'validated',1,1,'{}',?)''',
                ('a' * 64, POLICY_VERSION, int(time.time())))
        Path(self.path).parent.mkdir(parents=True)
        for mode in ('0', '1'):
            with self.subTest(progressive=mode), patch.dict(os.environ, {'DENTRO_PROGRESSIVE_PUBLICATION': mode}):
                if mode == '1':
                    self.queue.enqueue('document_facts_seed', 'seed', {'archive_key': archive})
                    seed = self.queue.claim(['document_facts_seed'])
                    request_document_facts(self.repo, seed, archive,
                        {'pages': [{'page': 1, 'text': 'Checked evidence', 'validation': {'accepted': True}}]})
                    self.queue.finish(seed)
                else:
                    self.queue.enqueue('document_classification', 'classify', {'archive_key': archive})
                job = self.queue.claim(['document_classification'])
                self.assertIsNotNone(job)
                with Path(self.path + '.lock').open('a') as lock, redirect_stdout(io.StringIO()) as output:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    self.assertEqual(process_job(self.repo, self.queue, job, self.path), 'succeeded')
                timing = json.loads(output.getvalue().strip())
                self.assertEqual(timing['job_kind'], 'document_classification')
                self.assertIn('ready_wait_seconds', timing)
        self.assertFalse(Path(self.path).exists())

    def test_progressive_classification_without_a_fact_request_is_cancelled(self):
        with patch.dict(os.environ, {'DENTRO_PROGRESSIVE_PUBLICATION': '1'}):
            self.queue.enqueue('document_classification', 'obsolete', {'archive_key': 'source/' + 'b' * 64})
            job = self.queue.claim(['document_classification'])
            self.assertEqual(process_job(self.repo, self.queue, job, self.path), 'cancelled')
        self.assertEqual(self.queue.get('obsolete')['state'], 'cancelled')
        self.assertFalse(Path(self.path).exists())
