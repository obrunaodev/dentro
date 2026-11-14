"""A queue preview must preserve rows and never guess legacy ownership."""
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from postgres_fixtures import FrozenPostgreSQLFixture

from app.ingestion_queue_manifest import assess_duplicates, capture_batch, create_manifest, manifest_summary
from app.ingestion_routes import set_route
from app.ingestion_work import begin_association, complete_association
import test_ingestion_contracts as contracts


class QueueManifestTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate

    def frozen_source(self):
        """Anchor the populated source once; live-mutation guard tests use self.repo explicitly."""
        if not hasattr(self,'_frozen'):
            self._frozen=FrozenPostgreSQLFixture(self.repo)
            self.addCleanup(self._frozen.close)
        return self._frozen

    def test_resumable_preview_preserves_evidence_and_does_not_write_source(self):
        self.version('A')
        association = self.associate('first')
        self.associate('second')
        with self.repo.connection() as db:
            db.execute('''INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                lease_until,created_at,updated_at) VALUES ('a-legacy','legacy','contest_attach',?,
                'queued',0,5,NULL,0,0)''', (json.dumps({'origin_key': 'origin', 'resource_key': self.resource}),))
            db.execute('''INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                lease_until,created_at,updated_at) VALUES ('b-lease','leased','document_links',?,
                'running',0,5,200,0,0)''', (json.dumps({'source_id': 'source'}),))
            before = [dict(row) for row in db.execute('SELECT * FROM worker_jobs ORDER BY id')]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'frozen-copy', as_of=100)
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
            first = capture_batch(self.frozen_source(), path, 'frozen-copy', limit=1)
            self.assertFalse(first['complete'])
            with self.assertRaisesRegex(ValueError, 'different frozen copy'):
                capture_batch(self.frozen_source(), path, 'another-copy', limit=1)
            while not capture_batch(self.frozen_source(), path, 'frozen-copy', limit=1)['complete']:
                pass
            self.assertEqual(capture_batch(self.frozen_source(), path, 'frozen-copy')['captured'], 0)
            with sqlite3.connect(path) as manifest:
                saved = [(json.loads(row), json.loads(decision)) for row, decision in
                         manifest.execute('SELECT original,decision FROM jobs ORDER BY id')]
            self.assertEqual([row for row, _ in saved], before)
            decisions = {row['id']: decision for row, decision in saved}
            self.assertEqual(decisions['a-legacy']['classification'], 'ambiguous')
            self.assertEqual(decisions['b-lease']['classification'], 'live_lease')
            canonical = next(decision for row, decision in saved if row['kind'] == 'ingestion_reconcile')
            self.assertEqual(canonical['classification'], 'necessary')
            self.assertEqual(canonical['association']['id'], association)
            self.assertEqual(canonical['association']['desired_generation'], 1)
            self.assertTrue(manifest_summary(path)['complete'])
        with self.repo.connection() as db:
            self.assertEqual([dict(row) for row in db.execute('SELECT * FROM worker_jobs ORDER BY id')], before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 1)

    def test_changed_route_cannot_be_declared_necessary(self):
        self.version('A')
        self.associate()
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'fixture fence'})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'copy', as_of=100)
            capture_batch(self.frozen_source(), path, 'copy')
            report = manifest_summary(path)
        self.assertEqual(report['counts'][0]['classification'], 'ambiguous')

    def test_applied_canonical_generation_is_distinct_from_ambiguous_work(self):
        self.version('A')
        self.associate()
        job = self.queue.claim(['ingestion_reconcile'])
        execution = begin_association(self.repo, job)
        complete_association(self.repo, job, execution['id'], {'fixture': 'done'})
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'copy', as_of=100)
            capture_batch(self.frozen_source(), path, 'copy')
            report = manifest_summary(path)
        self.assertEqual(report['counts'][0]['classification'], 'already_applied')

    def test_same_frozen_input_and_time_produce_the_same_manifest(self):
        self.version('A')
        self.associate()
        with tempfile.TemporaryDirectory() as folder:
            paths = [Path(folder) / (name + '.sqlite') for name in ('first', 'second')]
            results = []
            for path in paths:
                create_manifest(self.frozen_source(), path, 'copy', as_of=100)
                while not capture_batch(self.frozen_source(), path, 'copy', limit=1)['complete']:
                    pass
                with sqlite3.connect(path) as manifest:
                    results.append(manifest.execute('SELECT id,original,decision FROM jobs ORDER BY id').fetchall())
            self.assertEqual(results[0], results[1])

    def test_failed_batch_does_not_advance_cursor_or_commit_partial_rows(self):
        self.version('A')
        self.associate()
        with self.repo.connection() as db:
            db.execute('''INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                created_at,updated_at) VALUES ('additional','additional','contest_attach','{}','queued',0,5,0,0)''')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'copy', as_of=100)
            with sqlite3.connect(path) as manifest:
                manifest.executescript('''CREATE TABLE control (enabled INTEGER NOT NULL);
                    INSERT INTO control VALUES (1);
                    CREATE TRIGGER fail_batch BEFORE INSERT ON jobs WHEN (SELECT enabled FROM control)=1
                    BEGIN SELECT RAISE(ABORT, 'injected storage failure'); END;''')
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'injected storage failure'):
                capture_batch(self.frozen_source(), path, 'copy')
            with sqlite3.connect(path) as manifest:
                self.assertEqual(manifest.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)
                self.assertEqual(manifest.execute('SELECT cursor FROM metadata').fetchone()[0], '')
                manifest.execute('UPDATE control SET enabled=0')
            self.assertTrue(capture_batch(self.frozen_source(), path, 'copy')['complete'])

    def test_duplicates_require_identical_payload_and_complete_capture(self):
        records = [
            ('first', {'origin_key': 'origin', 'resource_key': 'resource'}),
            ('duplicate', {'resource_key': 'resource', 'origin_key': 'origin'}),
            ('other_origin', {'origin_key': 'different', 'resource_key': 'resource'}),
            ('other_fence', {'origin_key': 'origin', 'resource_key': 'resource', '_ingestion_fence': {'epoch': 2}}),
        ]
        with self.repo.connection() as db:
            for job_id, payload in records:
                db.execute('''INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                    created_at,updated_at) VALUES (?,?, 'contest_attach',?, 'queued',0,5,0,0)''',
                    (job_id, job_id, json.dumps(payload)))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'copy', as_of=100)
            with self.assertRaisesRegex(ValueError, 'complete queue'):
                assess_duplicates(path, 'copy')
            while not capture_batch(self.frozen_source(), path, 'copy', limit=2)['complete']:
                pass
            while not assess_duplicates(path, 'copy', limit=1)['complete']:
                pass
            self.assertEqual(assess_duplicates(path, 'copy')['assessed'], 0)
            with sqlite3.connect(path) as manifest:
                rows = manifest.execute('SELECT id,retained_id,reason FROM duplicates').fetchall()
            self.assertEqual(rows, [('first', 'duplicate', 'same_queued_attachment_payload')])
            self.assertEqual(manifest_summary(path)['duplicate_candidates'], 1)

    def test_legacy_origin_reports_publisher_and_generation_without_guessing_ownership(self):
        self.version('A')
        with self.repo.connection() as db:
            db.execute("INSERT INTO source_runs(id,source_id,status,checked_at,result) VALUES (99,'publisher','done','2026-01-01','{}')")
            db.execute("INSERT INTO source_observations(rowid,run_id,payload) VALUES (99,99,'{}')")
            db.execute('''INSERT INTO linked_resource_origins(origin_key,resource_key,observation_id,publication_url,parent_url)
                VALUES ('origin',?,99,'https://example.org/publication','https://example.org/')''', (self.resource,))
            db.execute('''INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                created_at,updated_at) VALUES ('legacy','legacy','contest_attach',?,'queued',0,5,0,0)''',
                (json.dumps({'origin_key': 'origin', 'resource_key': self.resource}),))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'copy', as_of=100)
            capture_batch(self.frozen_source(), path, 'copy')
            with sqlite3.connect(path) as manifest:
                decision = json.loads(manifest.execute("SELECT decision FROM jobs WHERE id='legacy'").fetchone()[0])
        self.assertEqual(decision['classification'], 'ambiguous')
        self.assertEqual(decision['source_id'], 'publisher')
        self.assertEqual(decision['origin_evidence']['semantic_generation'], 1)

    def test_invalid_payload_does_not_hide_an_active_lease(self):
        with self.repo.connection() as db:
            db.execute('''INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                lease_until,created_at,updated_at) VALUES ('invalid','invalid','contest_attach','not-json',
                'running',0,5,200,0,0)''')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'copy', as_of=100)
            capture_batch(self.frozen_source(), path, 'copy')
            report = manifest_summary(path)
        self.assertEqual(report['counts'][0]['classification'], 'live_lease')

    def test_failed_duplicate_batch_rolls_back_its_cursor_and_candidates(self):
        with self.repo.connection() as db:
            for job_id in ('first', 'second'):
                db.execute('''INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,
                    created_at,updated_at) VALUES (?,?,'contest_attach',?,'queued',0,5,0,0)''',
                    (job_id, job_id, json.dumps({'origin_key': 'origin', 'resource_key': 'resource'})))
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.frozen_source(), path, 'copy', as_of=100)
            capture_batch(self.frozen_source(), path, 'copy')
            with sqlite3.connect(path) as manifest:
                manifest.executescript('''CREATE TABLE control (enabled INTEGER NOT NULL);
                    INSERT INTO control VALUES (1);
                    CREATE TRIGGER fail_duplicates BEFORE INSERT ON duplicates WHEN (SELECT enabled FROM control)=1
                    BEGIN SELECT RAISE(ABORT, 'injected duplicate failure'); END;''')
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'injected duplicate failure'):
                assess_duplicates(path, 'copy')
            with sqlite3.connect(path) as manifest:
                self.assertEqual(manifest.execute('SELECT count(*) FROM duplicates').fetchone()[0], 0)
                self.assertEqual(manifest.execute('SELECT duplicate_cursor FROM metadata').fetchone()[0], '')
                manifest.execute('UPDATE control SET enabled=0')
            self.assertTrue(assess_duplicates(path, 'copy')['complete'])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class QueueManifestPostgresTest(QueueManifestTest):
    repository = contracts.IngestionPostgresTest.repository

    def test_changed_database_snapshot_refuses_to_resume(self):
        self.version('A')
        self.associate()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'manifest.sqlite'
            create_manifest(self.repo, path, 'copy', as_of=100)
            with self.repo.connection() as db:
                db.execute("UPDATE worker_jobs SET priority=priority+1 WHERE kind='ingestion_reconcile'")
            with self.assertRaisesRegex(ValueError, 'snapshot changed'):
                capture_batch(self.repo, path, 'copy')


if __name__ == '__main__':
    unittest.main()
