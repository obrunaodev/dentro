import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.ingestion_controlled_process import run_controlled_process
from app.ingestion_extraction import reconcile_pdf
from app.job_queue import Acknowledged
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


class GazetteRepairAssertions:
    prepare = GazetteAssertions.prepare
    run_turn = GazetteAssertions.run_turn
    act = GazetteAssertions.act

    def process_page(self, job, text, confidence=0):
        number = job['payload']['gazette_repair']['page']
        with self.repo.connection() as db:
            total = db.execute('SELECT total_pages FROM ingestion_pdf_metadata').fetchone()[0]
        packets = [{'total_pages': total, 'first_page': number}, {'page': number, 'text': text, 'ocr_confidence': confidence}]
        program = ''.join('print(' + repr(json.dumps(packet)) + ', flush=True)\n' for packet in packets)
        def execute(repo, job, turn, command):
            return run_controlled_process(repo, job, turn, [sys.executable, '-c', program])
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute):
            return reconcile_pdf(self.repo, job)

    def test_unreadable_page_is_repaired_layout_then_ocr_without_rewriting_acts(self):
        self.prepare([[]])
        self.assertEqual(self.run_turn()[1], 'partial')
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.assertIsNotNone(job)
        self.assertEqual(self.process_page(job, 'x'), Acknowledged('layout_rejected_try_ocr'))
        job = self.queue.claim(['ingestion_ocr'], lease_seconds=150)
        self.assertIsNotNone(job)
        self.assertEqual(self.process_page(job, 'This official page has enough readable letters to verify.', 90),
                         Acknowledged('repair_ready_for_safe_reindex'))
        with self.repo.connection() as db:
            rows = db.execute('SELECT stage,validation FROM document_page_versions ORDER BY stage').fetchall()
            self.assertEqual({row['stage'] for row in rows}, {'native', 'layout', 'ocr'})
            self.assertTrue(json.loads(next(row['validation'] for row in rows if row['stage'] == 'ocr'))['accepted'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()[0], 'ready')
        self.assertEqual(self.run_turn()[1], 'complete')

    def test_empty_replay_is_dispatched_after_checkpoint_even_if_worker_stops(self):
        from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
        from app.ingestion_gazette import advance_edition
        self.prepare([[]])
        self.assertEqual(self.run_turn()[1], 'partial')
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This official page contains enough readable text for validation.')
        self.assertIsNone(self.queue.claim(['ingestion_gazette']))
        self.assertEqual(len(dispatch_gazette_repairs(self.repo, {self.source})), 1)
        job = self.queue.claim(['ingestion_gazette'])
        self.assertIsNotNone(job)
        self.assertEqual(advance_edition(self.repo, job), Acknowledged('complete'))

    def test_recovery_does_not_replay_when_an_act_was_already_recorded(self):
        self.prepare([self.act(), []])
        self.assertEqual(self.run_turn()[1], 'partial')
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.assertEqual(self.process_page(job, 'This official page contains enough readable text for validation.'),
                         Acknowledged('repair_ready_for_safe_reindex'))
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            self.assertEqual((row['state'], json.loads(row['payload'])['generation']), ('partial', 1))
            self.assertGreater(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0], 0)

    def test_recovery_waits_for_all_rejected_pages_before_empty_replay(self):
        self.prepare([[], []])
        self.assertEqual(self.run_turn()[1], 'partial')
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.process_page(job, 'This official page contains enough readable text for validation.')
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
        self.assertEqual((row['state'], json.loads(row['payload'])['generation']), ('partial', 1))

    def test_old_partial_edition_sweep_is_bounded_and_idempotent(self):
        from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
        self.prepare([[], [], self.act()])
        with patch('app.ingestion_gazette_repair.schedule_page_repair'):
            self.assertEqual(self.run_turn()[1], 'partial')
        self.assertEqual(dispatch_gazette_repairs(self.repo, {'other'}), [])
        self.assertEqual(len(dispatch_gazette_repairs(self.repo, {self.source}, limit=1)), 1)
        self.assertEqual(dispatch_gazette_repairs(self.repo, {self.source}, limit=1), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('gazette_repair:%',)).fetchone()[0], 1)

    def test_sweep_does_not_resume_paused_source(self):
        from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
        from app.ingestion_routes import set_route
        self.prepare([[]])
        with patch('app.ingestion_gazette_repair.schedule_page_repair'):
            self.run_turn()
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'fixture pause'})
        self.assertEqual(dispatch_gazette_repairs(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ?", ('gazette_repair:%',)).fetchone()[0], 0)

    def test_many_rejected_pages_have_bounded_parallel_cpu_and_vision_lanes(self):
        self.prepare([[], [], self.act()])
        self.assertEqual(self.run_turn()[1], 'partial')
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('gazette_repair:%',)).fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_index_acts WHERE state='confirmed'").fetchone()[0], 1)
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        with self.repo.connection() as db:
            cpu = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('gazette_repair:%',)).fetchone()[0]
            gpu = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('gazette_vision:%',)).fetchone()[0]
            self.assertEqual((cpu, gpu), (1, 1))
        second = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.assertEqual(second['payload']['gazette_repair']['page'], 2)

    def test_revoked_source_never_runs_queued_layout(self):
        from app.source_registry import SourceRegistry
        from app.ingestion_routes import RouteChanged
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.source)
        entry['authority_status'] = 'rejected'
        registry.revise(entry, entry['revision'], 'fixture revoked')
        with patch('app.ingestion_gazette_repair.run_controlled_process') as model:
            with self.assertRaises(RouteChanged):
                reconcile_pdf(self.repo, job)
        model.assert_not_called()

    def test_revoked_source_is_rejected_before_disabled_vision_deferral(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        from app.ingestion_routes import RouteChanged
        from app.source_registry import SourceRegistry
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.source)
        entry['authority_status'] = 'rejected'
        registry.revise(entry, entry['revision'], 'fixture revoked')
        with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}):
            with self.assertRaises(RouteChanged):
                vision_gazette_page(self.repo, job)
        with self.repo.connection() as db:
            row = db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
        self.assertEqual(row['state'], 'running')

    def test_disabled_vision_requeues_without_model_call(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}), patch('app.document_stages.vision_stage') as model:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('waiting_vision_dependency'))
        model.assert_not_called()
        with self.repo.connection() as db:
            row = db.execute('SELECT state,last_error FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
        self.assertEqual((row['state'], row['last_error']), ('queued', 'vision_disabled'))

    def test_missing_vision_url_defers_and_resumes_when_configured(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '1'}, clear=False):
            os.environ.pop('DENTRO_VISION_URL', None)
            with patch('app.document_stages.vision_stage') as model:
                self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('waiting_vision_dependency'))
                model.assert_not_called()
        with self.repo.connection() as db:
            row = db.execute('SELECT state,attempts,last_error FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((row['state'], row['attempts'], row['last_error']), ('queued', 0, 'vision_url_missing'))
            db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (job['id'],))
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        page = {'page': 1, 'text': 'This official document includes more than ten readable characters.', 'independent_verification': True}
        with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '1', 'DENTRO_VISION_URL': 'http://fixture'}), \
                patch('app.document_stages.vision_stage', return_value=page) as model:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
            model.assert_called_once()

    def test_native_cursor_progress_does_not_invalidate_running_repair(self):
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        text = 'This official document includes more than ten readable characters.'
        packets = [{'total_pages': 1, 'first_page': 1}, {'page': 1, 'text': text}]
        program = ''.join('print(' + repr(json.dumps(packet)) + ', flush=True)\n' for packet in packets)
        def execute(repo, current_job, turn, command):
            result = run_controlled_process(repo, current_job, turn, [sys.executable, '-c', program])
            with repo.connection() as db:
                row = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
                payload = json.loads(row['payload'])
                payload['gaps'] += 1
                db.execute('UPDATE gazette_indexing SET payload=? WHERE id=?', (json.dumps(payload), self.index))
            return result
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute):
            self.assertEqual(reconcile_pdf(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
        with self.repo.connection() as db:
            result = db.execute("SELECT validation FROM document_page_versions WHERE stage='layout'").fetchone()
        self.assertTrue(json.loads(result[0])['accepted'])

    def test_accepted_cpu_result_unblocks_even_when_vision_disabled(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with self.repo.connection() as db:
            db.execute("UPDATE document_page_versions SET payload=?,validation=? WHERE stage='ocr'",
                       (json.dumps({'page': 1, 'text': 'A now readable official page.'}), json.dumps({'stage': 'ocr', 'accepted': True})))
        with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}), patch('app.document_stages.vision_stage') as model:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
            model.assert_not_called()

    def test_later_accepted_cpu_evidence_skips_a_retried_model(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        text = 'This official document includes more than ten readable characters.'
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://fixture', 'DENTRO_AGENT_ENABLED': '1'}):
            with patch('app.document_stages.vision_stage', return_value={'page': 1, 'text': text, 'independent_verification': False}):
                self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('vision_unverified'))
            with self.repo.connection() as db:
                db.execute("UPDATE document_page_versions SET payload=?,validation=? WHERE stage='ocr'",
                           (json.dumps({'page': 1, 'text': text}), json.dumps({'stage': 'ocr', 'accepted': True})))
            self.assertTrue(self.queue.retry(job['id']))
            job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
            with patch('app.document_stages.vision_stage') as model:
                self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
                model.assert_not_called()

    def test_changed_cpu_evidence_cannot_commit_stale_vision(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        from app.pdf_text import ExtractionError
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        def changed(path, number, parts=1):
            with self.repo.connection() as db:
                db.execute("UPDATE document_page_versions SET validation=? WHERE stage='layout'",
                           (json.dumps({'stage': 'layout', 'accepted': True}),))
            return {'page': 1, 'text': 'A valid transcription with enough readable text for this official page.',
                    'independent_verification': True}
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://fixture', 'DENTRO_AGENT_ENABLED': '1'}), \
                patch('app.document_stages.vision_stage', side_effect=changed):
            with self.assertRaisesRegex(ExtractionError, 'CPU evidence changed'):
                vision_gazette_page(self.repo, job)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM document_page_versions WHERE stage='vision'").fetchone()[0], 0)

    def test_unverified_vision_is_visible_and_explicit_retry_preserves_evidence(self):
        from app.ingestion_gazette_repair import vision_gazette_page
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        text = 'This official document includes more than ten readable characters.'
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://fixture', 'DENTRO_AGENT_ENABLED': '1'}):
            with patch('app.document_stages.vision_stage', return_value={'page': 1, 'text': text, 'independent_verification': False}):
                self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('vision_unverified'))
            with self.repo.connection() as db:
                failed = db.execute('SELECT state,last_error FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
                self.assertEqual((failed['state'], failed['last_error']), ('dead', 'vision_unverified'))
            self.assertTrue(self.queue.retry(job['id']))
            retry = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
            with patch('app.document_stages.vision_stage', return_value={'page': 1, 'text': text, 'independent_verification': True}):
                self.assertEqual(vision_gazette_page(self.repo, retry), Acknowledged('repair_ready_for_safe_reindex'))
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE stage='vision'").fetchone()
        self.assertTrue(json.loads(row['validation'])['accepted'])
        self.assertFalse(json.loads(row['payload'])['repair_history'][0]['validation']['accepted'])

    def test_vision_runs_only_after_rejected_cpu_and_is_independently_verified(self):
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        self.assertIsNotNone(job)
        from app.ingestion_gazette_repair import vision_gazette_page
        page = {'page': 1, 'text': 'This official document includes more than ten readable characters.',
                'independent_verification': True}
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://fixture'}), \
                patch('app.document_stages.vision_stage', return_value=page) as model:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
        model.assert_called_once()
        with self.repo.connection() as db:
            self.assertTrue(json.loads(db.execute("SELECT validation FROM document_page_versions WHERE stage='vision'").fetchone()[0])['accepted'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_index_acts').fetchone()[0], 0)

    def test_exhausted_page_does_not_block_later_pages(self):
        from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
        self.prepare([[], []])
        self.run_turn()
        first = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',lease_token=NULL,lease_until=NULL WHERE id=?", (first['id'],))
        self.assertEqual(len(dispatch_gazette_repairs(self.repo, {self.source})), 1)
        second = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.assertEqual(second['payload']['gazette_repair']['page'], 2)

    def test_ocr_dependency_failure_queues_vision_and_preserves_reason(self):
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_ocr'], lease_seconds=150)
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=self.confirmed_stage_failure):
            self.assertEqual(reconcile_pdf(self.repo, job), Acknowledged('ocr_unavailable_try_vision'))
        self.assertIsNotNone(self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150))
        with self.repo.connection() as db:
            check = json.loads(db.execute("SELECT validation FROM document_page_versions WHERE stage='ocr'").fetchone()[0])
        self.assertEqual((check['accepted'], check['reason']), (False, 'cpu_extraction_failed'))

    def confirmed_stage_failure(self, repo, job, turn, command):
        packet = json.dumps({'error': {'code': 'cpu_dependency_unavailable', 'exception': 'ImportError'}})
        return run_controlled_process(repo, job, turn, [sys.executable, '-c', 'print(' + repr(packet) + ')'])

    def test_concurrent_cached_rejection_controls_next_stage(self):
        from app.document_quality import POLICY_VERSION
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        with self.repo.connection() as db:
            digest = db.execute('SELECT digest FROM ingestion_pdf_metadata').fetchone()[0]
            cached = {'page': 1, 'text': 'x'}
            check = {'stage': 'layout', 'accepted': False, 'reason': 'sparse_or_damaged_text'}
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                       (digest, 1, 'layout', POLICY_VERSION, json.dumps(cached), json.dumps(check), 0))
        self.assertEqual(self.process_page(job, 'This official page contains enough readable text for validation.'),
                         Acknowledged('layout_rejected_try_ocr'))
        self.assertIsNotNone(self.queue.claim(['ingestion_ocr'], lease_seconds=150))

    def test_ocr_cache_before_layout_still_runs_layout_before_vision(self):
        from app.document_quality import POLICY_VERSION
        from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
        self.prepare([[]])
        with patch('app.ingestion_gazette_repair.schedule_page_repair'):
            self.run_turn()
        with self.repo.connection() as db:
            digest = db.execute('SELECT digest FROM ingestion_pdf_metadata').fetchone()[0]
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                       (digest, 1, 'ocr', POLICY_VERSION, json.dumps({'page': 1, 'text': 'x'}),
                        json.dumps({'stage': 'ocr', 'accepted': False, 'reason': 'low_ocr_confidence'}), 0))
        self.assertEqual(len(dispatch_gazette_repairs(self.repo, {self.source})), 1)
        self.assertIsNone(self.queue.claim(['ingestion_gazette_vision']))
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.assertIsNotNone(job)
        self.assertEqual(self.process_page(job, 'x'), Acknowledged('waiting_verified_vision_fallback'))
        self.assertIsNone(self.queue.claim(['ingestion_ocr']))
        self.assertIsNotNone(self.queue.claim(['ingestion_gazette_vision']))

    def test_cached_layout_rejection_resumes_at_ocr(self):
        from app.document_quality import POLICY_VERSION
        from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
        self.prepare([[]])
        with patch('app.ingestion_gazette_repair.schedule_page_repair'):
            self.run_turn()
        with self.repo.connection() as db:
            digest = db.execute('SELECT digest FROM ingestion_pdf_metadata').fetchone()[0]
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                       (digest, 1, 'layout', POLICY_VERSION, json.dumps({'page': 1, 'text': 'x'}),
                        json.dumps({'stage': 'layout', 'accepted': False, 'reason': 'sparse_or_damaged_text'}), 0))
        self.assertEqual(len(dispatch_gazette_repairs(self.repo, {self.source})), 1)
        self.assertIsNotNone(self.queue.claim(['ingestion_ocr'], lease_seconds=150))

    def test_malformed_success_output_retries_same_stage(self):
        from app.worker import process_job
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        def malformed(repo, current_job, turn, command):
            return run_controlled_process(repo, current_job, turn, [sys.executable, '-c', 'print("not-json")'])
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=malformed):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused'), 'retry')
        with self.repo.connection() as db:
            current = db.execute('SELECT kind,state,attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((current['kind'], current['state'], current['attempts']), ('ingestion_layout', 'queued', 1))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM document_page_versions WHERE stage='ocr'").fetchone()[0], 0)

    def test_zero_progress_timeout_spends_retry_without_skipping_stage(self):
        from app.worker import process_job
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        def timeout(repo, current_job, turn, command):
            receipt = {'turn_id': turn['id'], 'lease_token': turn['lease_token'], 'confirmed_exit': True,
                       'reason': 'deadline'}
            with repo.connection() as db:
                db.execute('UPDATE processing_turns SET process_receipt=? WHERE id=?', (json.dumps(receipt), turn['id']))
            return {'receipt': receipt, 'output': json.dumps({'total_pages': 1, 'first_page': 1}) + '\n', 'complete': False}
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=timeout):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused'), 'retry')
        with self.repo.connection() as db:
            current = db.execute('SELECT kind,state,attempts FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((current['kind'], current['state'], current['attempts']), ('ingestion_layout', 'queued', 1))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM document_page_versions WHERE stage='ocr'").fetchone()[0], 0)

    def test_exhausted_layout_and_ocr_advance_after_confirmed_exit(self):
        from app.worker import process_job
        self.prepare([[]])
        self.run_turn()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET attempts=max_attempts-1 WHERE kind='ingestion_layout' AND state='queued'")
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        def malformed(repo, current_job, turn, command):
            return run_controlled_process(repo, current_job, turn, [sys.executable, '-c', 'print("not-json")'])
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=malformed):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused'), 'layout_retry_budget_exhausted_try_ocr')
        with self.repo.connection() as db:
            row = db.execute("SELECT validation FROM document_page_versions WHERE stage='layout'").fetchone()
            check = json.loads(row['validation'])
            self.assertEqual((check['reason'], check['attempts'], check['accepted']),
                             ('cpu_retry_budget_exhausted', job['max_attempts'], False))
            db.execute("UPDATE worker_jobs SET attempts=max_attempts-1 WHERE id=?", (job['id'],))
        ocr = self.queue.claim(['ingestion_ocr'], lease_seconds=150)
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=malformed):
            self.assertEqual(process_job(self.repo, self.queue, ocr, '/unused'), 'cpu_retry_budget_exhausted_try_vision')
        with self.repo.connection() as db:
            check = json.loads(db.execute("SELECT validation FROM document_page_versions WHERE stage='ocr'").fetchone()[0])
            self.assertEqual((check['reason'], check['attempts'], check['accepted']),
                             ('cpu_retry_budget_exhausted', ocr['max_attempts'], False))
        self.assertIsNotNone(self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150))

    def test_exhausted_evidence_checkpoint_failure_does_not_advance(self):
        from app.pdf_text import ExtractionError
        self.prepare([[]])
        self.run_turn()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET attempts=max_attempts-1 WHERE kind='ingestion_layout' AND state='queued'")
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        number = job['payload']['gazette_repair']['page']
        packets = [{'total_pages': 1, 'first_page': number}, {'page': number, 'text': 'sufficient text for the checkpoint'}]
        program = ''.join('print(' + repr(json.dumps(packet)) + ', flush=True)\n' for packet in packets)
        def execute(repo, current_job, turn, command):
            return run_controlled_process(repo, current_job, turn, [sys.executable, '-c', program])
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute), \
                patch('app.ingestion_page_plan.retain_page_batch', side_effect=ExtractionError('physical metadata mismatch')):
            with self.assertRaises(ExtractionError):
                reconcile_pdf(self.repo, job)
        with self.repo.connection() as db:
            current = db.execute('SELECT kind,state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((current['kind'], current['state']), ('ingestion_layout', 'running'))
            self.assertIsNone(db.execute("SELECT 1 FROM document_page_versions WHERE stage IN ('layout','ocr')").fetchone())

    def test_exhausted_timeout_advances_only_after_confirmed_exit(self):
        from app.worker import process_job
        self.prepare([[]])
        self.run_turn()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET attempts=max_attempts-1 WHERE kind='ingestion_layout' AND state='queued'")
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        def timeout(repo, current_job, turn, command):
            receipt = {'turn_id': turn['id'], 'lease_token': turn['lease_token'], 'confirmed_exit': True,
                       'reason': 'deadline'}
            with repo.connection() as db:
                db.execute('UPDATE processing_turns SET process_receipt=? WHERE id=?', (json.dumps(receipt), turn['id']))
            return {'receipt': receipt, 'output': json.dumps({'total_pages': 1, 'first_page': 1}) + '\n', 'complete': False}
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=timeout):
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused'), 'layout_retry_budget_exhausted_try_ocr')
        with self.repo.connection() as db:
            check = json.loads(db.execute("SELECT validation FROM document_page_versions WHERE stage='layout'").fetchone()[0])
            self.assertEqual(check['exit_reason'], 'deadline')
        self.assertIsNotNone(self.queue.claim(['ingestion_ocr'], lease_seconds=150))

    def test_exhausted_unconfirmed_supervisor_never_advances(self):
        from app.pdf_text import ExtractionError
        from app.ingestion_supervisor import _claim_launch
        self.prepare([[]])
        self.run_turn()
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET attempts=max_attempts-1 WHERE kind='ingestion_layout' AND state='queued'")
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        def interrupted(repo, current_job, turn, command):
            _claim_launch(repo, current_job, turn)
            raise ExtractionError('controlled supervisor lost')
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=interrupted):
            with self.assertRaises(ExtractionError):
                reconcile_pdf(self.repo, job)
        with self.repo.connection() as db:
            current = db.execute('SELECT kind,state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((current['kind'], current['state']), ('ingestion_layout', 'running'))
            self.assertIsNone(db.execute("SELECT 1 FROM document_page_versions WHERE stage IN ('layout','ocr')").fetchone())

    def test_unconfirmed_physical_exit_cannot_advance_stage(self):
        from app.pdf_text import ExtractionError
        from app.ingestion_supervisor import _claim_launch
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        def interrupted(repo, current_job, turn, command):
            _claim_launch(repo, current_job, turn)
            raise ExtractionError('controlled supervisor lost')
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=interrupted):
            with self.assertRaises(ExtractionError):
                reconcile_pdf(self.repo, job)
        with self.repo.connection() as db:
            turn = db.execute('SELECT state,process_receipt FROM processing_turns').fetchone()
            current = db.execute('SELECT kind,state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((current['kind'], current['state']), ('ingestion_layout', 'running'))
            self.assertEqual(turn['state'], 'running')
            self.assertIs(json.loads(turn['process_receipt'])['confirmed_exit'], False)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM document_page_versions WHERE stage='ocr'").fetchone()[0], 0)

    def test_unavailable_layout_hands_off_to_ocr(self):
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        with tempfile.TemporaryDirectory() as data, patch.dict(os.environ, {'DENTRO_DATA_DIR': data}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=self.confirmed_stage_failure):
            self.assertEqual(reconcile_pdf(self.repo, job), Acknowledged('layout_unavailable_try_ocr'))
        self.assertIsNotNone(self.queue.claim(['ingestion_ocr'], lease_seconds=150))

    def test_all_rejected_stages_record_wait_for_vision(self):
        self.prepare([[]])
        self.run_turn()
        job = self.queue.claim(['ingestion_layout'], lease_seconds=150)
        self.process_page(job, 'x')
        job = self.queue.claim(['ingestion_ocr'], lease_seconds=150)
        self.assertEqual(self.process_page(job, 'x'), Acknowledged('waiting_verified_vision_fallback'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT last_error FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0],
                             'waiting_verified_vision_fallback')


class GazetteRepairSqliteTest(GazetteRepairAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class GazetteRepairPostgresTest(GazetteRepairSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
