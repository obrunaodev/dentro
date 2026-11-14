"""Exercise actual owner CLI processes against isolated PostgreSQL schemas."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from app.ingestion_continuity import stage_continuity
from app.ingestion_retirement_selection import assess_selection
from test_proof_retirement import RetirementFixture


class RetirementCLITest(RetirementFixture, unittest.TestCase):
    def cli(self, command, *extra, success=True, registration=True, proofs=True, url=None):
        arguments = [sys.executable, '-m', 'app.ingestion_migrate', command, '--migration-id', 'cli']
        if registration:
            arguments += ['--registration-id', self.registration]
        if command == 'retire-jobs':
            arguments += ['--reason', 'Verified supersession']
        if proofs:
            for candidate, obligation in self.proofs.items():
                arguments += ['--continuity', candidate + '=' + obligation]
        arguments += extra
        result = subprocess.run(arguments, cwd=Path(__file__).resolve().parents[2],
            env={**os.environ, 'DATABASE_URL': self.repo.database_url if url is None else url},
            capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, 0 if success else 2, result.stderr)
        self.assertEqual(result.stderr if success else result.stdout, '')
        return json.loads(result.stdout if success else result.stderr)

    def protected(self):
        tables = ('worker_jobs', 'ingestion_routes', 'ingestion_registered_manifests',
                  'ingestion_retirement_selections', 'ingestion_destination_continuity',
                  'ingestion_migrations', 'ingestion_retirement_bindings', 'ingestion_retirement_members',
                  'ingestion_retired_jobs', 'application_schema_state', 'ingestion_schema_versions')
        return {table: sorted(self.rows(table), key=lambda row: json.dumps(row, sort_keys=True)) for table in tables}

    def test_preview_is_readonly_and_reports_no_proof_authority(self):
        self.ready(); before = self.protected()
        result = self.cli('retirement-preview', '--batch-size', '1')
        self.assertEqual(result['writes'], 0)
        self.assertFalse(result['proofs_revalidated'])
        self.assertEqual(result['next_candidate_ids'], [self.candidate])
        self.assertEqual(result['totals']['examined'], 0)
        self.assertEqual(result['totals']['pending'], 1)
        self.assertFalse(result['complete'])
        self.assertEqual(self.protected(), before)

    def test_apply_resume_and_status_are_idempotent_without_resetting_budgets(self):
        self.ready(budgets=True); destination = self.snapshot()
        result = self.cli('retire-jobs', '--batch-size', '1')
        self.assertTrue(result['complete'])
        self.assertTrue(result['proof_checks_enforced'])
        self.assertEqual(result['batch_examined'], 1)
        self.assertEqual(result['totals']['retired'], 1)
        self.assertEqual(result['totals']['replaced'], 1)
        self.assertIsNone(result['totals']['excluded'])
        before = self.protected()
        status = self.cli('retirement-status')
        self.assertEqual(status['totals'], result['totals'])
        self.assertEqual(self.protected(), before)
        resumed = self.cli('retire-jobs', '--resume')
        self.assertEqual(resumed['totals'], result['totals'])
        self.assertEqual(resumed['batch_examined'], 0)
        self.assertEqual(self.snapshot(), destination)
        self.assertEqual(len(self.rows('ingestion_retired_jobs')), 1)

    def test_reason_only_refuses_before_even_connecting(self):
        self.ready(); before = self.protected()
        result = self.cli('retire-jobs', registration=False, proofs=False, success=False,
                          url='postgresql://secret:password@not-a-real-host/no_database')
        self.assertIn('--registration-id', result['error'])
        self.assertIn('P07', result['error'])
        self.assertNotIn('secret', json.dumps(result))
        self.assertEqual(self.protected(), before)

    def test_missing_obligation_defers_and_resume_retries_behind_cursor(self):
        self.ready(); original = self.jobs()
        result = self.cli('retire-jobs', proofs=False)
        self.assertEqual(result['totals']['deferred'], 1)
        self.assertTrue(result['scan_complete']); self.assertFalse(result['complete'])
        self.assertEqual(self.jobs(), original)
        self.assertTrue(self.cli('retire-jobs', '--resume')['complete'])

    def test_stale_permission_defers_instead_of_cancelling(self):
        self.ready()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=0')
        before = self.jobs()
        result = self.cli('retire-jobs')
        self.assertEqual(result['totals']['deferred'], 1)
        self.assertEqual(result['totals']['retired'], 0)
        self.assertEqual(self.jobs(), before)

    def test_resume_cannot_create_a_new_plan(self):
        self.ready(); before = self.protected()
        result = self.cli('retire-jobs', '--resume', success=False)
        self.assertIn('No proof-bound plan', result['error'])
        self.assertEqual(self.protected(), before)

    def test_fingerprint_mismatch_stops_before_schema_or_queue_mutation(self):
        self.ready()
        with self.repo.connection() as db:
            db.execute("UPDATE application_schema_state SET fingerprint='older-release'")
        before = self.protected()
        for command in ('retirement-preview', 'retire-jobs'):
            with self.subTest(command=command):
                self.assertIn('Schema mismatch', self.cli(command, success=False)['error'])
                self.assertEqual(self.protected(), before)

    def test_forward_and_missing_schema_markers_stop_before_mutation(self):
        self.ready()
        with self.repo.connection() as db:
            db.execute("INSERT INTO ingestion_schema_versions VALUES (999,'future')")
        before = self.protected()
        self.assertIn('Schema mismatch', self.cli('retire-jobs', success=False)['error'])
        self.assertEqual(self.protected(), before)
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_schema_versions SET version=-1 WHERE version=60")
        before = self.protected()
        self.assertIn('Schema mismatch', self.cli('retire-jobs', success=False)['error'])
        self.assertEqual(self.protected(), before)

    def test_unknown_kinds_remain_visible_and_unmodified(self):
        self.fixture(kind='unfamiliar_attach'); self.registration = self.register(); self.proofs = {}
        self.pause(); before = self.jobs()
        preview = self.cli('retirement-preview')
        self.assertEqual(preview['unknown_kinds'], ['unfamiliar_attach'])
        result = self.cli('retire-jobs')
        self.assertEqual(result['unknown_kinds'], ['unfamiliar_attach'])
        self.assertEqual(result['totals']['deferred'], 1)
        self.assertEqual(result['totals']['failed'], 0)
        self.assertEqual(self.jobs(), before)

    def test_missing_nonlatest_version_marker_stops_even_when_latest_matches(self):
        self.ready()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_schema_versions SET version=-1 WHERE version=59')
        before = self.protected()
        self.assertIn('Schema mismatch', self.cli('retire-jobs', success=False)['error'])
        self.assertEqual(self.protected(), before)

    def test_empty_database_namespace_is_not_initialized_by_cli(self):
        import psycopg
        from postgres_fixtures import new_test_url
        self.ready(); empty = new_test_url()
        self.assertIn('Schema mismatch', self.cli('retire-jobs', url=empty, success=False)['error'])
        with psycopg.connect(empty) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM pg_tables WHERE schemaname=current_schema()').fetchone()[0], 0)

    def test_concurrent_schema_maintenance_stops_with_a_bounded_lock_wait(self):
        import psycopg
        self.ready(); before = self.protected()
        with psycopg.connect(self.repo.database_url) as db:
            db.execute('SELECT pg_advisory_xact_lock(693582911)')
            self.assertEqual(self.cli('retire-jobs', success=False)['status'], 'failed')
        self.assertEqual(self.protected(), before)

    def test_unregistered_selection_and_unknown_obligation_cannot_cancel(self):
        self.ready(); before = self.protected()
        result = self.cli('retire-jobs', '--registration-id', 'unregistered', success=False)
        self.assertIn('Unknown registered manifest', result['error'])
        self.proofs = {self.candidate: 'unknown'}
        self.assertIn('Unknown continuity obligation', self.cli('retire-jobs', success=False)['error'])
        self.assertEqual(self.protected(), before)

    def test_existing_legacy_plan_cannot_resume_through_cli(self):
        self.ready()
        with self.repo.connection() as db:
            db.execute("INSERT INTO ingestion_migrations VALUES ('jobs:cli','','{}',0,0)")
        before = self.protected()
        self.assertIn('Historical broad plan', self.cli('retire-jobs', '--resume', success=False)['error'])
        self.assertEqual(self.protected(), before)

    def test_two_cli_batches_and_restart_preserve_later_user_and_unrelated_jobs(self):
        self.pending()
        with self.repo.connection() as db:
            payload = db.execute('SELECT payload FROM worker_jobs WHERE id=?', (self.kept,)).fetchone()[0]
            db.execute("""INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at)
                VALUES ('zz-second','second','contest_attach',?,'queued',0,5,0,0)""", (payload,))
        self.registration = self.register_current([self.candidate, 'zz-second'], 'cli-batches')
        inspections = [assess_selection(self.repo, self.registration, key) for key in (self.candidate, 'zz-second')]
        self.pause()
        self.proofs = {row['candidate_id']: stage_continuity(self.repo, row['selection_id'])['obligation_id'] for row in inspections}
        first = self.cli('retire-jobs', '--batch-size', '1')
        self.assertFalse(first['complete']); self.assertEqual(first['totals']['retired'], 1)
        with self.repo.connection() as db:
            db.execute("INSERT INTO users(username,password_hash,profile_text) VALUES ('late-user','private','retained profile')")
            db.execute("""INSERT INTO worker_jobs(id,job_key,kind,payload,state,available_at,max_attempts,created_at,updated_at)
                VALUES ('later-job','later-job','unrelated_task','{}','queued',0,5,0,0)""")
        later = next(row for row in self.jobs() if row['id'] == 'later-job')
        second = self.cli('retire-jobs', '--resume', '--batch-size', '1')
        self.assertTrue(second['complete']); self.assertEqual(second['totals']['retired'], 2)
        self.assertEqual(self.cli('retire-jobs', '--resume')['batch_examined'], 0)
        self.assertEqual(next(row for row in self.jobs() if row['id'] == 'later-job'), later)
        self.assertEqual(next(row for row in self.jobs() if row['id'] == self.kept)['state'], 'queued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT profile_text FROM users WHERE username='late-user'").fetchone()[0], 'retained profile')

    def test_manifest_corruption_and_foreign_proofs_fail_without_writes(self):
        self.ready(); before = self.protected()
        result = self.cli('retire-jobs', '--continuity', 'foreign=unknown', success=False)
        self.assertIn('absent from registered selection', result['error'])
        self.assertEqual(self.protected(), before)
        with self.repo.connection() as db:
            path = Path(db.execute('SELECT artifact_path FROM ingestion_registered_manifests WHERE id=?', (self.registration,)).fetchone()[0])
        os.chmod(path, 0o600)
        with path.open('ab') as stream:
            stream.write(b'corrupted')
        self.assertIn('manifest changed', self.cli('retire-jobs', success=False)['error'])
        self.assertEqual(self.protected(), before)

    def test_database_exception_is_redacted_and_rolls_back_batch(self):
        self.ready()
        with self.repo.connection() as db:
            db.execute("""CREATE FUNCTION cli_fault() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN RAISE EXCEPTION 'secret password DOCUMENT BODY'; END $$""")
            db.execute('CREATE TRIGGER cli_fault BEFORE UPDATE ON worker_jobs FOR EACH ROW EXECUTE FUNCTION cli_fault()')
        before = self.protected()
        result = self.cli('retire-jobs', success=False)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(result['failed'], 1)
        self.assertNotIn('secret', json.dumps(result)); self.assertNotIn('DOCUMENT BODY', json.dumps(result))
        self.assertEqual(self.protected(), before)

    def test_bad_bounds_duplicates_and_prefixed_name_fail_safely(self):
        self.ready(); before = self.protected()
        for extra in (['--batch-size', '0'], ['--batch-size', '1001'],
                      ['--continuity', self.candidate + '=duplicate'],
                      ['--migration-id', 'jobs:cli'], ['--continuity', 'broken']):
            with self.subTest(extra=extra):
                self.cli('retire-jobs', *extra, success=False)
                self.assertEqual(self.protected(), before)
