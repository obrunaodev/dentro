"""Qualify bounded storage planning against real PostgreSQL without converting observations."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import subprocess
import sys
import unittest

import test_observation_reads as reads
from app import postgres
from app.observation_content import StorageCodecError, storage_policy
from app.observation_migration_schema import SCHEMA
from app.observation_storage import StorageContention
from app.observation_storage_migration import commit_turn, create_plan, migration_status, prepare_turn


class ObservationStorageMigrationTest(unittest.TestCase):
    payload = reads.ObservationReadsTest.payload
    add = reads.ObservationReadsTest.add

    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        self.repo = postgres.PostgresRepository(self.repo.database_url)
        self.policy = storage_policy()[0]

    def start(self, **limits):
        self.plan = create_plan(self.repo, 'isolated-candidate', 'retained-source-receipt', **limits)
        return self.plan

    def prepare(self, cursor=0, **kwargs):
        return prepare_turn(self.repo, self.plan['migration_id'], 'isolated-candidate',
                            'retained-source-receipt', self.policy, cursor, **kwargs)

    def status(self, cursor=0):
        return migration_status(self.repo, self.plan['migration_id'], 'isolated-candidate',
                                'retained-source-receipt', self.policy, cursor)

    def rows(self, table):
        with self.repo.connection() as db:
            return [dict(row) for row in db.execute('SELECT * FROM '+table)]

    def protected(self):
        return {name: self.rows(name) for name in ('source_observations', 'source_runs', 'source_document_references',
            'users', 'sessions', 'documents', 'saved', 'worker_jobs', 'observation_text_blobs',
            'observation_snapshots', 'observation_snapshot_strings', 'observation_listing_keys',
            'observation_write_receipts', 'observation_storage_control')}

    def test_mixed_formats_gaps_fixed_ceiling_and_resumed_keyset(self):
        first, _ = self.add()
        with self.repo.connection() as db:
            db.execute("SELECT setval(pg_get_serial_sequence('source_observations','id'),40)")
        second, _ = self.add(normalized=True, source='independent')
        third, _ = self.add(payload={'url': 'https://publisher.invalid/small'})
        user = self.repo.create_user('retained-user', 'fixture-password')
        from app.job_queue import JobQueue
        queue = JobQueue(self.repo)
        queue.enqueue('fixture', 'retained-job', {'source_id': 'official'})
        queue.claim(['fixture'])
        with self.repo.connection() as db:
            db.execute("INSERT INTO opportunities VALUES('retained','{}','confirmed')")
            db.execute("INSERT INTO saved VALUES(?,'retained')", (user,))
            db.execute("INSERT INTO documents(id,user_id,title,path) VALUES('private',?,'Private','not-read')", (user,))
        self.assertEqual({(r['observation_id'], r['source_id']) for r in self.rows('source_document_references')},
                         {(first, 'official'), (second, 'independent')})
        self.start(row_limit=1)
        later, _ = self.add()
        before = self.protected()
        cursor, outcomes = 0, []
        for _ in range(3):
            report = commit_turn(self.repo, self.prepare(cursor))
            cursor = report['cursor']; outcomes += report['outcomes']
        self.assertEqual([r['id'] for r in outcomes], [first, second, third])
        self.assertEqual([r['outcome'] for r in outcomes], ['would_normalize', 'already_normalized', 'inline_small'])
        self.assertGreater(later, self.plan['ceiling'])
        self.assertEqual(self.status(cursor)['remaining'], 0)
        self.assertFalse(self.status(cursor)['migration_complete'])
        self.assertEqual(self.protected(), before)
        self.assertEqual(len(self.rows('observation_storage_pins')), 1)

    def test_empty_plan_finishes_without_claiming_a_migration(self):
        self.start()
        result = commit_turn(self.repo, self.prepare())
        self.assertEqual((result['scanned'], result['cursor']), (0, 0))
        status = self.status()
        self.assertTrue(status['planning_complete'])
        self.assertFalse(status['migration_complete'])

    def test_changed_row_invalidates_whole_turn_then_reprepares(self):
        identity, _ = self.add()
        self.start(); turn = self.prepare()
        with self.repo.connection() as db:
            db.execute('UPDATE source_observations SET payload=? WHERE id=?',
                       (json.dumps(self.payload(label='changed')), identity))
        with self.assertRaises(StorageCodecError) as caught:
            commit_turn(self.repo, turn)
        self.assertEqual(caught.exception.code, 'storage_changed')
        self.assertEqual(self.rows('observation_storage_migration_items'), [])
        self.assertEqual(self.status()['cursor'], 0)
        result = commit_turn(self.repo, self.prepare())
        self.assertEqual(result['cursor'], identity)

    def test_candidate_source_policy_and_cursor_must_match(self):
        self.add(); self.start()
        cases = [('different', 'retained-source-receipt', self.policy, 0),
                 ('isolated-candidate', 'wrong-source', self.policy, 0),
                 ('isolated-candidate', 'retained-source-receipt', '0'*64, 0),
                 ('isolated-candidate', 'retained-source-receipt', self.policy, 1)]
        for candidate, source, policy, cursor in cases:
            with self.subTest(candidate=candidate, source=source, cursor=cursor), self.assertRaises(ValueError):
                prepare_turn(self.repo, self.plan['migration_id'], candidate, source, policy, cursor)
        self.assertEqual(self.rows('observation_storage_migration_items'), [])

    def test_two_connections_cannot_commit_the_same_checkpoint_twice(self):
        self.add(); self.start(); turns = [self.prepare(), self.prepare()]
        def attempt(turn):
            try:
                return commit_turn(self.repo, turn)
            except (StorageContention, ValueError) as exc:
                return exc
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(attempt, turns))
        self.assertEqual(sum(isinstance(r, dict) for r in results), 1)
        self.assertEqual(len(self.rows('observation_storage_migration_items')), 1)
        self.assertEqual(self.rows('observation_storage_migrations')[0]['revision'], 1)

    def test_input_byte_budget_stops_before_next_row_and_resumes(self):
        first, _ = self.add(); second, _ = self.add()
        with self.repo.connection() as db:
            size = db.execute('SELECT octet_length(payload) FROM source_observations WHERE id=?', (first,)).fetchone()[0]
        self.start(byte_limit=size)
        turn = self.prepare()
        self.assertEqual((turn.cursor, turn.input_bytes, len(turn.items)), (first, size, 1))
        commit_turn(self.repo, turn)
        self.assertEqual(commit_turn(self.repo, self.prepare(first))['cursor'], second)

    def test_unsupported_and_oversized_rows_are_explicit_unchanged_blockers(self):
        unsupported, _ = self.add(raw='{"duplicate":1,"duplicate":2}')
        oversized, run = self.add(payload={'url': 'https://publisher.invalid/large'})
        with self.repo.connection() as db:
            db.execute("UPDATE source_observations SET payload='{"+'"notes":"'+"'||repeat('x',33554433)||'"+'"}'+"' WHERE id=?", (oversized,))
        self.start(); before = self.protected()
        turn = self.prepare()
        self.assertLess(turn.input_bytes, 100)
        report = commit_turn(self.repo, turn)
        self.assertEqual([r['outcome'] for r in report['outcomes']], ['unresolved', 'unresolved'])
        self.assertEqual(report['outcomes'][1]['code'], 'storage_budget_exceeded')
        self.assertEqual([r['id'] for r in self.status(report['cursor'])['unresolved']], [unsupported, oversized])
        self.assertEqual(self.protected(), before)

    def test_failure_before_checkpoint_rolls_back_all_receipts_and_pins(self):
        self.add(normalized=True); self.start(); turn = self.prepare()
        with self.repo.connection() as db:
            db.execute("""CREATE FUNCTION st11_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
                RAISE EXCEPTION 'ST11 checkpoint failure'; END $$""")
            db.execute('CREATE TRIGGER st11_fail BEFORE UPDATE ON observation_storage_migrations FOR EACH ROW EXECUTE FUNCTION st11_fail()')
        with self.assertRaisesRegex(Exception, 'ST11 checkpoint failure'):
            commit_turn(self.repo, turn)
        self.assertEqual(self.rows('observation_storage_migration_items'), [])
        self.assertEqual(self.rows('observation_storage_pins'), [])
        self.assertEqual(self.status()['cursor'], 0)

    def test_schema_replay_keeps_existing_data_and_frozen_plan_identity(self):
        self.add(); self.start(); before = self.protected(), self.rows('observation_storage_migrations')
        with self.repo.connection() as db:
            db.raw.execute(SCHEMA); db.raw.execute(SCHEMA)
        self.assertEqual((self.protected(), self.rows('observation_storage_migrations')), before)
        with self.assertRaisesRegex(Exception, 'identity or checkpoint'):
            with self.repo.connection() as db:
                db.execute('UPDATE observation_storage_migrations SET ceiling=ceiling+1,revision=revision+1')

    def test_cli_dry_run_and_status_do_not_change_any_data_or_checkpoint(self):
        self.add(normalized=True); self.add(); self.start()
        before = self.protected(), self.rows('observation_storage_migrations'), self.rows('observation_storage_pins')
        path = Path(__file__).resolve().parents[2] / 'tools/normalize_observations.py'
        common = [sys.executable, str(path), '--database-url', self.repo.database_url,
                  '--candidate', 'isolated-candidate', '--source', 'retained-source-receipt']
        for command in ('plan', 'status'):
            args = [*common, command, '--migration-id', self.plan['migration_id'], '--policy', self.policy, '--cursor', '0']
            if command == 'plan': args += ['--dry-run']
            result = subprocess.run(args, text=True, capture_output=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = json.loads(result.stdout)
            self.assertEqual(output['remaining'], 2)
            self.assertFalse(output['migration_complete'])
        self.assertEqual((self.protected(), self.rows('observation_storage_migrations'), self.rows('observation_storage_pins')), before)
        self.assertEqual(self.rows('observation_storage_migration_items'), [])

    def test_limits_are_rejected_before_creating_a_ledger(self):
        for limits in ({'row_limit': 101}, {'row_limit': True}, {'byte_limit': 33554433}, {'byte_limit': 0}):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                self.start(**limits)
        self.assertEqual(self.rows('observation_storage_migrations'), [])

    def test_row_and_cli_batch_caps_leave_exact_resumable_remaining_work(self):
        first, run = self.add(payload={'url': 'https://publisher.invalid/small'})
        with self.repo.connection() as db:
            db.execute('''INSERT INTO source_observations(run_id,payload)
                SELECT run_id,payload FROM source_observations CROSS JOIN generate_series(1,100) WHERE id=?''', (first,))
        self.start()
        turn = self.prepare()
        self.assertEqual(len(turn.items), 100)
        commit_turn(self.repo, turn)
        self.assertEqual(self.status(turn.cursor)['remaining'], 1)
        self.start(row_limit=1)
        path = Path(__file__).resolve().parents[2] / 'tools/normalize_observations.py'
        args = [sys.executable, str(path), '--database-url', self.repo.database_url,
            '--candidate', 'isolated-candidate', '--source', 'retained-source-receipt', 'plan',
            '--migration-id', self.plan['migration_id'], '--policy', self.policy, '--cursor', '0', '--batches', '20']
        result = subprocess.run(args, text=True, capture_output=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual((len(report['turns']), report['remaining']), (20, 81))
        bad = subprocess.run([*args[:-1], '21'], text=True, capture_output=True, timeout=10)
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn('between 1 and 20', bad.stderr)

    def test_unsupported_json_shape_is_retained_and_not_called_converted(self):
        identity, _ = self.add(raw='[1,2]')
        self.start(); before = self.protected()
        report = commit_turn(self.repo, self.prepare())
        self.assertEqual(report['outcomes'][0]['id'], identity)
        self.assertEqual(report['outcomes'][0]['outcome'], 'unresolved')
        self.assertEqual(report['outcomes'][0]['code'], 'storage_unsupported_input')
        self.assertEqual(self.protected(), before)

    def test_status_recovers_checkpoint_when_a_committed_cli_response_was_lost(self):
        identity, _ = self.add(); self.start()
        commit_turn(self.repo, self.prepare())
        status = migration_status(self.repo, self.plan['migration_id'], 'isolated-candidate',
                                  'retained-source-receipt', self.policy)
        self.assertEqual((status['cursor'], status['remaining']), (identity, 0))
        path = Path(__file__).resolve().parents[2] / 'tools/normalize_observations.py'
        result = subprocess.run([sys.executable, str(path), '--database-url', self.repo.database_url,
            '--candidate', 'isolated-candidate', '--source', 'retained-source-receipt', 'status',
            '--migration-id', self.plan['migration_id'], '--policy', self.policy],
            text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['cursor'], identity)
        with self.assertRaisesRegex(ValueError, 'cursor mismatch'):
            self.prepare(cursor=0)
