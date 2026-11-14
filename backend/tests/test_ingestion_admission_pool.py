import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from app.ingestion_admission_pool import admit_turn, finish_turn, processing_policy, ready_subject
from app.ingestion_controlled_process import run_controlled_process
from app.ingestion_merge import merge_workspaces
from app.ingestion_routes import capture_routes
from app.ingestion_storage import transaction
from app.ingestion_supervisor import execution_locator, recover_exit_receipts
import test_ingestion_contracts as contracts


class AdmissionPoolAssertions:
    def subject(self, reference, kind='inspection', payload=None):
        return ready_subject(self.repo, kind, reference, {'revision': 1} if payload is None else payload, 'source')

    def job(self, subject):
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['shared-resources', 'source:source'], 'v2')
            self.queue.enqueue('ingestion_cpu', 'cpu:' + subject, {'source_id': 'source', 'subject_id': subject,
                                                                  '_ingestion_fence': fence}, transaction=db)
        return self.queue.claim(['ingestion_cpu'])

    def run_child(self, job, turn, command=None):
        with tempfile.TemporaryDirectory() as directory:
            return run_controlled_process(self.repo, job, turn,
                [sys.executable, '-c', 'print("completed")'] if command is None else command, directory)

    def test_capacity_remains_occupied_after_lease_expiry_until_physical_exit(self):
        subjects = [self.subject(str(index)) for index in range(3)]
        turns = [admit_turn(self.repo, self.job(subject), subject, 'native', {'digest': str(index)})
                 for index, subject in enumerate(subjects[:2])]
        with self.repo.connection() as db:
            db.execute('UPDATE processing_turns SET lease_until=0,deadline=0')
        job = self.job(subjects[2])
        self.assertEqual(admit_turn(self.repo, job, subjects[2], 'native', {'digest': 'third'})['reason'], 'cpu_capacity')
        with self.assertRaisesRegex(ValueError, 'Physical exit is unconfirmed'):
            finish_turn(self.repo, turns[0])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM processing_turns WHERE state='running'").fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 0)

    def test_all_continuously_ready_subjects_receive_a_turn_within_n_admissions(self):
        subjects = [self.subject(str(index), kind=kind) for index, kind in enumerate(('inspection', 'gazette', 'inspection'))]
        served = []
        for _ in range(9):
            with self.repo.connection() as db:
                subject = db.execute("SELECT id FROM ingestion_subjects WHERE state='ready' ORDER BY ready_order,id LIMIT 1").fetchone()[0]
            job = self.job(subject)
            turn = admit_turn(self.repo, job, subject, 'native', {'page_batch': len(served)})
            self.assertTrue(turn['admitted'])
            self.run_child(job, turn)
            finish_turn(self.repo, turn)
            self.queue.finish(job)
            served.append(subject)
        for offset in range(7):
            self.assertEqual(set(served[offset:offset + 3]), set(subjects))

    def test_new_input_during_a_turn_does_not_expand_its_pinned_batch(self):
        subject = self.subject('large', payload={'files': list(range(1800))})
        other = self.subject('small')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'first': 1, 'count': 8})
        self.subject('large', payload={'files': list(range(1900))})
        self.run_child(job, turn)
        finish_turn(self.repo, turn, 'finished')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM ingestion_subjects WHERE id=?', (subject,)).fetchone()
            self.assertEqual(row['state'], 'ready')
            self.assertEqual(len(json.loads(row['payload'])['files']), 1900)
            self.assertEqual(db.execute("SELECT id FROM ingestion_subjects WHERE state='ready' ORDER BY ready_order LIMIT 1").fetchone()[0], other)
        self.assertEqual(turn['payload']['input'], {'first': 1, 'count': 8})

    def test_shared_input_has_one_sponsor_and_waiters_release_admission(self):
        first, second, third = [self.subject(str(index)) for index in range(3)]
        first_job = self.job(first)
        turn = admit_turn(self.repo, first_job, first, 'native', {'digest': 'shared', 'first': 1, 'count': 8})
        waiter = self.job(second)
        self.assertEqual(admit_turn(self.repo, waiter, second, 'native', turn['payload']['input'])['reason'], 'waiting_shared_input')
        third_job = self.job(third)
        third_turn = admit_turn(self.repo, third_job, third, 'native', {'digest': 'different'})
        self.assertTrue(third_turn['admitted'])
        self.run_child(first_job, turn)
        finish_turn(self.repo, turn, 'finished')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects WHERE id=?', (second,)).fetchone()[0], 'ready')
            self.assertEqual(db.execute('SELECT attempts FROM worker_jobs WHERE id=?', (waiter['id'],)).fetchone()[0], 0)

    def test_unchanged_failed_subject_does_not_revive_on_a_scheduler_tick(self):
        subject = self.subject('one')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'digest': 'one'})
        self.run_child(job, turn)
        finish_turn(self.repo, turn, 'failed', 'retry_budget_exhausted')
        self.subject('one')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects WHERE id=?', (subject,)).fetchone()[0], 'failed')
        self.subject('one', payload={'revision': 2})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects WHERE id=?', (subject,)).fetchone()[0], 'ready')

    def test_requested_deadline_is_bounded_by_policy(self):
        subject = self.subject('bounded-deadline')
        job = self.job(subject)
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_processing_policy WHERE id=1').fetchone()
            policy = json.loads(row['payload'])
            policy['preview_seconds'] = 3
            db.execute('UPDATE ingestion_processing_policy SET payload=? WHERE id=1', (json.dumps(policy),))
        turn = admit_turn(self.repo, job, subject, 'inspection', {'digest': 'deadline'}, max_seconds=10)
        self.assertEqual(turn['seconds'], 3)
        self.run_child(job, turn)
        finish_turn(self.repo, turn, 'finished')

    def test_invalid_persisted_policy_cannot_raise_physical_capacity(self):
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_processing_policy WHERE id=1').fetchone()
            policy = json.loads(row['payload'])
            policy['slots'] = 3
            db.execute('UPDATE ingestion_processing_policy SET payload=? WHERE id=1', (json.dumps(policy),))
            with self.assertRaisesRegex(ValueError, 'validated CPU admission limits'):
                processing_policy(db)

    def test_hard_deadline_kills_and_reaps_an_escaped_helper_session(self):
        subject = self.subject('deadline')
        with self.repo.connection() as db:
            policy = json.loads(db.execute('SELECT payload FROM ingestion_processing_policy WHERE id=1').fetchone()[0])
            policy.update(batch_seconds=2)
            db.execute('UPDATE ingestion_processing_policy SET payload=? WHERE id=1', (json.dumps(policy),))
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'hung': True})
        command = [sys.executable, '-c', 'import subprocess,sys,time; p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(30)"], start_new_session=True); print(p.pid,flush=True); time.sleep(30)']
        started = time.monotonic()
        result = self.run_child(job, turn, command)
        self.assertFalse(result['complete'])
        self.assertEqual(result['receipt']['reason'], 'deadline')
        self.assertLess(time.monotonic() - started, 12)
        helper = int(result['output'].strip())
        with self.assertRaises(ProcessLookupError):
            os.kill(helper, 0)
        finish_turn(self.repo, turn, 'failed', 'deadline')

    def test_lease_reassignment_stops_the_child_before_releasing_its_slot(self):
        subject = self.subject('lease')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'hung': True})
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'pid'
            command = [sys.executable, '-c', 'import os,pathlib,time,sys; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)', str(marker)]
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(run_controlled_process, self.repo, job, turn, command, directory)
                self.wait_marker(marker)
                with self.repo.connection() as db:
                    db.execute("UPDATE worker_jobs SET lease_token='replacement-owner' WHERE id=?", (job['id'],))
                result = future.result(timeout=10)
            self.assertTrue(result['receipt']['confirmed_exit'])
            self.assertFalse(result['complete'])
            with self.assertRaises(ProcessLookupError):
                os.kill(int(marker.read_text()), 0)
        finish_turn(self.repo, turn, 'ready')

    def test_worker_sigkill_does_not_leave_the_cpu_child_running(self):
        subject = self.subject('death')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'hung': True})
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'pid'
            command = [sys.executable, '-c', 'import os,pathlib,time,sys; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)', str(marker)]
            worker_code = ('import json,sys; from app.ingestion_supervisor import ExecutionRepository; '
                'from app.ingestion_controlled_process import run_controlled_process; r=json.load(sys.stdin); '
                'run_controlled_process(ExecutionRepository(r["database"]),r["job"],r["turn"],r["command"],r["directory"])')
            worker = subprocess.Popen([sys.executable, '-c', worker_code], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
            worker.stdin.write(json.dumps({'database': execution_locator(self.repo), 'job': job, 'turn': turn, 'command': command, 'directory': directory}).encode())
            worker.stdin.close()
            self.wait_marker(marker)
            os.kill(worker.pid, signal.SIGKILL)
            worker.wait(timeout=5)
            receipt = Path(directory) / (turn['id'] + '.exit.json')
            self.wait_marker(receipt)
            evidence = json.loads(receipt.read_text())
            self.assertTrue(evidence['confirmed_exit'])
            with self.assertRaises(ProcessLookupError):
                os.kill(int(marker.read_text()), 0)
            try:
                os.waitpid(evidence['supervisor_pid'], 0)
            except ChildProcessError:
                pass
        finish_turn(self.repo, turn, 'ready')

    def test_an_unstartable_command_records_no_process_and_releases_safely(self):
        subject = self.subject('launch')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'launch': True})
        result = self.run_child(job, turn, ['/nonexistent-controlled-test-executable'])
        self.assertEqual(result['receipt']['reason'], 'launch_failed')
        self.assertFalse(result['receipt']['process_started'])
        finish_turn(self.repo, turn, 'failed', 'launch_failed')

    def test_simultaneous_admissions_never_exceed_capacity_or_duplicate_a_subject(self):
        subjects = [self.subject(str(index)) for index in range(4)]
        jobs = [self.job(subject) for subject in subjects]
        barrier = Barrier(4)

        def admit(index):
            barrier.wait(timeout=5)
            return admit_turn(self.repo, jobs[index], subjects[index], 'native', {'distinct': index})

        with ThreadPoolExecutor(max_workers=4) as executor:
            results = list(executor.map(admit, range(4)))
        admitted = [result for result in results if result['admitted']]
        self.assertGreaterEqual(len(admitted), 1)
        self.assertLessEqual(len(admitted), 2)
        self.assertEqual(len({result['slot'] for result in admitted}), len(admitted))
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM processing_turns WHERE state='running'").fetchone()[0], len(admitted))

    def test_duplicate_supervisors_cannot_launch_two_children_in_one_slot(self):
        subject = self.subject('duplicate')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'duplicate': True})
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'launches'
            command = [sys.executable, '-c', 'import pathlib,sys,time; p=pathlib.Path(sys.argv[1]); p.open("a").write("launch\\n"); time.sleep(.5)', str(marker)]
            barrier = Barrier(2)

            def launch(_):
                barrier.wait(timeout=5)
                try:
                    return run_controlled_process(self.repo, job, turn, command, directory)
                except Exception as error:
                    return error

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(launch, range(2)))
            self.assertEqual(sum(isinstance(result, dict) and result['complete'] for result in results), 1)
            self.assertEqual(marker.read_text(), 'launch\n')
        finish_turn(self.repo, turn, 'finished')

    def test_actual_nine_page_pdf_native_turn_reads_only_eight_pages(self):
        from test_ingestion_gazette import edition_pdf
        subject = self.subject('nine-pages')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'digest': 'nine-page-fixture', 'first': 1, 'count': 8})
        with tempfile.TemporaryDirectory() as directory:
            pdf = Path(directory) / 'fixture.pdf'
            pdf.write_bytes(edition_pdf([['Concurso publico. Documento oficial com conteudo suficiente para extracao nativa.'] for _ in range(9)]))
            result = self.run_child(job, turn, [sys.executable, '-m', 'app.ingestion_pdf', str(pdf), '1', '8'])
        self.assertTrue(result['complete'])
        packets = [json.loads(line) for line in result['output'].splitlines()]
        self.assertEqual(packets[0]['total_pages'], 9)
        self.assertEqual([page['page'] for page in packets[1:]], list(range(1, 9)))
        finish_turn(self.repo, turn)

    def test_batches_cannot_exceed_native_layout_or_preview_policy(self):
        subject = self.subject('bad-bounds')
        job = self.job(subject)
        for stage, pinned in (('native', {'first': 1, 'count': 9}), ('layout', {'first': 1, 'count': 3}),
                              ('ocr', {'first': 1, 'count': 3}), ('preview', {'first': 2, 'count': 1})):
            with self.assertRaises(ValueError):
                admit_turn(self.repo, job, subject, stage, pinned)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], 0)

    def test_worker_death_before_launch_is_recovered_without_inventing_a_process_exit(self):
        subject = self.subject('before-launch')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'before_launch': True})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET lease_token='replacement' WHERE id=?", (job['id'],))
            db.execute('UPDATE processing_turns SET deadline=0 WHERE id=?', (turn['id'],))
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(recover_exit_receipts(self.repo, directory)['recovered'], [turn['id']])
            with self.assertRaises(Exception):
                run_controlled_process(self.repo, job, turn, [sys.executable, '-c', 'print("must not start")'], directory)
        with self.repo.connection() as db:
            receipt = json.loads(db.execute('SELECT process_receipt FROM processing_turns WHERE id=?', (turn['id'],)).fetchone()[0])
            self.assertEqual(receipt['reason'], 'launch_never_claimed')
            self.assertFalse(receipt['process_started'])

    def test_recovery_does_not_interrupt_live_worker_after_its_child_exits(self):
        subject = self.subject('live-result-commit')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'batch': 'live'})
        self.run_child(job, turn)
        with self.repo.connection() as db:
            db.execute('UPDATE processing_turns SET deadline=0 WHERE id=?', (turn['id'],))
        with tempfile.TemporaryDirectory() as directory:
            result = recover_exit_receipts(self.repo, directory)
        self.assertEqual(result['recovered'], [])
        self.assertEqual(result['awaiting_worker'], [turn['id']])
        finish_turn(self.repo, turn, 'finished')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects WHERE id=?', (subject,)).fetchone()[0], 'finished')

    def test_recovery_waits_for_deadline_after_business_acknowledgement(self):
        subject = self.subject('ack-before-slot-release')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'batch': 'ack'})
        self.run_child(job, turn)
        self.queue.finish(job)
        with tempfile.TemporaryDirectory() as directory:
            result = recover_exit_receipts(self.repo, directory)
        self.assertEqual(result['recovered'], [])
        finish_turn(self.repo, turn, 'finished')

    def test_late_physical_cleanup_does_not_revive_a_merged_workspace_subject(self):
        with self.repo.connection() as db:
            payload = {'kind': 'edition', 'identity_state': 'confirmed', 'institution_id': 'institution', 'notice_id': '1/2026'}
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps({**payload, 'id': 'workspace'}), 'workspace'))
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                       ('alias', 'provisional:alias', json.dumps({**payload, 'id': 'alias'})))
        subject = self.subject('alias', kind='workspace')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'merge': True})
        self.run_child(job, turn)
        merge_workspaces(self.repo, 'alias', 'workspace', {'method': 'fixture_identity', 'citations': [{'notice_id': '1/2026'}]})
        finish_turn(self.repo, turn)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,reason FROM ingestion_subjects WHERE id=?', (subject,)).fetchone()
            self.assertEqual(row['state'], 'waiting')
            self.assertEqual(row['reason'], 'identity_merged_into:workspace')

    def wait_marker(self, marker):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if marker.exists():
                return
            time.sleep(.025)
        self.fail('Controlled process marker was not produced')


class IngestionAdmissionPoolTest(AdmissionPoolAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository

    def test_database_outage_stops_cpu_and_recovers_exit_receipt_before_reusing_slot(self):
        subject = self.subject('database')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'hung': True})
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / 'pid'
            command = [sys.executable, '-c', 'import os,pathlib,time,sys; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)', str(marker)]
            import psycopg
            from psycopg import sql
            from psycopg.conninfo import conninfo_to_dict, make_conninfo
            values = conninfo_to_dict(self.repo.database_url)
            schema = values['options'].split('search_path=')[-1].split()[0]
            offline = schema + '_offline'
            control_url = make_conninfo(self.repo.database_url, options='-csearch_path=public')
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(run_controlled_process, self.repo, job, turn, command, directory)
                self.wait_marker(marker)
                with psycopg.connect(control_url, autocommit=True) as control:
                    control.execute(sql.SQL('ALTER SCHEMA {} RENAME TO {}').format(sql.Identifier(schema), sql.Identifier(offline)))
                try:
                    with self.assertRaises(Exception):
                        future.result(timeout=10)
                    receipt = Path(directory) / (turn['id'] + '.exit.json')
                    self.wait_marker(receipt)
                    with self.assertRaises(ProcessLookupError):
                        os.kill(int(marker.read_text()), 0)
                finally:
                    with psycopg.connect(control_url, autocommit=True) as control:
                        control.execute(sql.SQL('ALTER SCHEMA {} RENAME TO {}').format(sql.Identifier(offline), sql.Identifier(schema)))
            with self.assertRaisesRegex(ValueError, 'Physical exit is unconfirmed'):
                finish_turn(self.repo, turn)
            with self.repo.connection() as db:
                db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
                db.execute('UPDATE processing_turns SET deadline=0 WHERE id=?', (turn['id'],))
            recovered = recover_exit_receipts(self.repo, directory)
            self.assertEqual(recovered['recovered'], [turn['id']])
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT state FROM processing_turns WHERE id=?', (turn['id'],)).fetchone()[0], 'finished')
                subject_row = db.execute('SELECT state,reason FROM ingestion_subjects WHERE id=?', (subject,)).fetchone()
                self.assertEqual(subject_row['state'], 'waiting')
                self.assertEqual(subject_row['reason'], 'recovery_requires_revalidation')

    def test_cpu_worker_recovers_abandoned_turn_at_startup(self):
        subject = self.subject('worker-startup')
        job = self.job(subject)
        turn = admit_turn(self.repo, job, subject, 'native', {'batch': 'startup'})
        self.run_child(job, turn)
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
            db.execute('UPDATE processing_turns SET deadline=0 WHERE id=?', (turn['id'],))
        with tempfile.TemporaryDirectory() as directory:
            environment = {**os.environ, 'DENTRO_DATA_DIR': directory, 'DATABASE_URL': self.repo.database_url}
            result = subprocess.run([sys.executable, '-m', 'app.worker', '--kind', 'ingestion-cpu', '--once'],
                                    env=environment, capture_output=True, text=True, timeout=30, check=True)
        self.assertIn('"cpu_turns_recovered": 1', result.stdout)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM processing_turns WHERE id=?', (turn['id'],)).fetchone()[0], 'finished')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IngestionAdmissionPoolPostgresTest(AdmissionPoolAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
