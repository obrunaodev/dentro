"""Exercise cached model-output re-verification without calling a model."""
import json
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

from app.ingestion_controlled_process import run_controlled_process
from app.ingestion_gazette_repair import schedule_vision_repair, vision_gazette_page
from app.ingestion_storage import transaction
from app.job_queue import Acknowledged
from test_ingestion_gazette_repair import GazetteRepairAssertions
import test_ingestion_contracts as contracts


class CachedReverificationAssertions(GazetteRepairAssertions):
    def test_queued_url_recheck_reuses_peer_result(self):
        from app.positional_url_evidence import PROOF_VERSION
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        page = {'page': 1, 'text': 'Retained independently verified transcription.', 'model': 'fixture',
                'uncertain': False, 'verification_version': VERIFICATION_VERSION, 'independent_verification': True}
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(page),
                 json.dumps({'accepted': False, 'reason': 'numeric_evidence_missing'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
            db.execute("UPDATE document_page_versions SET payload=? WHERE stage='vision'",
                       (json.dumps({**page, 'cached_url_reverified': PROOF_VERSION}),))
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with patch('app.ingestion_gazette_repair.run_controlled_process') as process:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('cached_vision_unverified'))
            process.assert_not_called()

    def test_url_recheck_cannot_persist_accepted_proof(self):
        from app.pdf_text import ExtractionError
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        page = {'page': 1, 'text': 'Retained independently verified transcription.', 'model': 'fixture',
                'uncertain': False, 'verification_version': VERIFICATION_VERSION, 'independent_verification': True}
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(page),
                 json.dumps({'accepted': False, 'reason': 'numeric_evidence_missing'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        result = {'page': {**page, 'url_continuation_proof': {'version': 1}},
                  'validation': {'accepted': True, 'reason': 'url_continuation_verified'}}
        program = 'print(' + repr(json.dumps(result)) + ', flush=True)'
        def execute(repo, claimed, turn, command):
            return run_controlled_process(repo, claimed, turn, [sys.executable, '-c', program])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_DATA_DIR': folder}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute), \
                self.assertRaises(ExtractionError):
            vision_gazette_page(self.repo, job)
        with self.repo.connection() as db:
            row = db.execute("SELECT validation FROM document_page_versions WHERE stage='vision'").fetchone()
            self.assertFalse(json.loads(row['validation'])['accepted'])

    def test_current_numeric_recheck_is_not_repeated_for_peer(self):
        from app.vision_evidence import VERIFICATION_VERSION
        from app.positional_url_evidence import PROOF_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        page = {'page': 1, 'text': 'Retained independently verified transcription.', 'model': 'fixture',
                'uncertain': False, 'verification_version': VERIFICATION_VERSION,
                'independent_verification': True, 'cached_reverified': True, 'cached_url_reverified': PROOF_VERSION}
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(page),
                 json.dumps({'accepted': False, 'reason': 'numeric_evidence_missing'}), 1))
            self.assertIsNone(schedule_vision_repair(db, self.repo, index, edition))
            db.execute("UPDATE document_page_versions SET payload=? WHERE stage='vision'",
                       (json.dumps({**page, 'cached_url_reverified': PROOF_VERSION + 1}),))
            self.assertIsNone(schedule_vision_repair(db, self.repo, index, edition))
        self.assertIsNone(self.queue.claim(['ingestion_gazette_vision']))

    def test_numeric_rejection_gets_one_cpu_recheck_without_acceptance(self):
        from app.vision_evidence import VERIFICATION_VERSION
        from app.positional_url_evidence import PROOF_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        previous = {'page': 1, 'text': 'Retained independently verified transcription.', 'model': 'fixture',
                    'uncertain': False, 'verification_version': VERIFICATION_VERSION,
                    'independent_verification': True, 'cached_reverified': True}
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(previous),
                 json.dumps({'accepted': False, 'reason': 'numeric_evidence_missing'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        self.assertEqual(job['payload']['cached_url_reverify'], PROOF_VERSION)
        page = {**previous, 'verification_version': VERIFICATION_VERSION, 'url_continuation_proof': {'version': 1}}
        result = {'page': page, 'validation': {'accepted': False, 'reason': 'numeric_evidence_missing', 'stage': 'vision'}}
        program = 'print(' + repr(json.dumps(result)) + ', flush=True)'
        def execute(repo, claimed, turn, command):
            with open(command[-1], encoding='utf-8') as source:
                self.assertEqual(json.load(source)['digest'], edition['document']['sha256'])
            return run_controlled_process(repo, claimed, turn, [sys.executable, '-c', program])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_DATA_DIR': folder}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute), \
                patch('app.document_stages.vision_stage', side_effect=AssertionError('model was invoked')):
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('cached_vision_unverified'))
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE stage='vision'").fetchone()
            saved, check = json.loads(row['payload']), json.loads(row['validation'])
            self.assertFalse(check['accepted'])
            self.assertEqual(saved['url_continuation_proof'], {'version': 1})
            self.assertEqual(saved['cached_url_reverified'], PROOF_VERSION)
            self.assertEqual(saved['repair_history'][0]['payload'], previous)

    def test_shared_unverified_cache_does_not_start_a_new_model_call(self):
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        old = {'page': 1, 'text': 'A retained transcription', 'model': 'fixture',
               'uncertain': False, 'verification_version': VERIFICATION_VERSION - 1}
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            # Model evidence came from a peer index rather than this generation.
            db.execute("UPDATE worker_jobs SET state='dead',job_key=? WHERE kind='ingestion_gazette_vision'",
                       ('gazette_vision:peer:1:1',))
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(old),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
            db.execute('INSERT INTO gazette_index_pages VALUES (?,2,0)', (self.index,))
            for stage in ('layout', 'ocr'):
                db.execute('''INSERT INTO document_page_versions
                    SELECT digest,2,stage,policy_version,payload,validation,created_at FROM document_page_versions
                    WHERE digest=? AND page=1 AND stage=? AND policy_version=?''',
                    (edition['document']['sha256'], stage, edition['native_policy_version']))
            schedule_vision_repair(db, self.repo, index, edition)
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        page = {**old, 'verification_version': VERIFICATION_VERSION, 'independent_verification': False}
        output = {'page': page, 'validation': {'accepted': False, 'reason': 'vision_not_independently_verified'}}
        program = 'print(' + repr(json.dumps(output)) + ', flush=True)'
        def execute(repo, claimed, turn, command):
            return run_controlled_process(repo, claimed, turn, [sys.executable, '-c', program])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_DATA_DIR': folder}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute):
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('cached_vision_unverified'))
        next_job = self.queue.claim(['ingestion_gazette_vision'])
        self.assertEqual(next_job['payload']['gazette_repair']['page'], 2)
        with self.repo.connection() as db:
            key = 'gazette_vision:' + self.index + ':' + str(edition['generation']) + ':1'
            self.assertIsNone(db.execute('SELECT id FROM worker_jobs WHERE job_key=?', (key,)).fetchone())
        with transaction(self.repo) as db:
            db.execute('''INSERT INTO gazette_indexing
                SELECT 'peer-index',resource_key,raw_revision,policy_version,'peer-partition',payload,state
                FROM gazette_indexing WHERE id=?''', (self.index,))
            db.execute("INSERT INTO gazette_index_pages VALUES ('peer-index',1,0)")
            peer = dict(db.execute("SELECT * FROM gazette_indexing WHERE id='peer-index'").fetchone())
            self.assertIsNone(schedule_vision_repair(db, self.repo, peer, edition))

    def test_queued_model_job_reuses_shared_recheck_but_explicit_retry_runs(self):
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        with transaction(self.repo) as db:
            index = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            edition = json.loads(index['payload'])
            page = {'page': 1, 'text': 'A retained transcription', 'model': 'fixture', 'uncertain': False,
                    'verification_version': VERIFICATION_VERSION, 'cached_reverified': True}
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(page),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with patch('app.document_stages.vision_stage') as model:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('cached_vision_unverified'))
            model.assert_not_called()
        self.assertTrue(self.queue.retry(job['id']))
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        text = 'This official document includes more than ten readable characters.'
        with patch.dict(os.environ, {'DENTRO_VISION_URL': 'http://fixture', 'DENTRO_AGENT_ENABLED': '1'}), \
                patch('app.document_stages.vision_stage', return_value={
                    'page': 1, 'text': text, 'independent_verification': True}) as model:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
            model.assert_called_once()

    def test_explicit_retry_skips_already_accepted_shared_recheck(self):
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with transaction(self.repo) as db:
            index = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE id=?", (job['id'],))
            page = {'page': 1, 'text': 'A retained transcription', 'model': 'fixture', 'uncertain': False,
                    'verification_version': VERIFICATION_VERSION, 'cached_reverified': True}
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(page),
                 json.dumps({'accepted': True}), 1))
        self.assertTrue(self.queue.retry(job['id']))
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with patch('app.document_stages.vision_stage') as model:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
            model.assert_not_called()

    def test_duplicate_cached_job_reuses_rejected_peer_result(self):
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        old = {'page': 1, 'text': 'A retained transcription', 'model': 'fixture', 'uncertain': False,
               'verification_version': VERIFICATION_VERSION - 1}
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'], json.dumps(old),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
            db.execute("UPDATE document_page_versions SET payload=? WHERE stage='vision'",
                       (json.dumps({**old, 'verification_version': VERIFICATION_VERSION, 'cached_reverified': True}),))
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with patch('app.ingestion_gazette_repair.run_controlled_process') as process:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('cached_vision_unverified'))
            process.assert_not_called()
        with self.repo.connection() as db:
            row = db.execute('SELECT state,last_error FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()
            self.assertEqual((row['state'], row['last_error']), ('dead', 'cached_vision_unverified'))

    def test_new_verifier_reuses_rejected_text_without_model(self):
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.assertEqual(self.run_turn()[1], 'partial')
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        old = {'page': 1, 'text': 'An independently corroborated official passage.', 'uncertain': False,
               'model': 'fixture-model', 'verification_version': VERIFICATION_VERSION - 1,
               'independent_verification': False}
        with transaction(self.repo) as db:
            digest = db.execute('SELECT resource_key,raw_revision,payload FROM gazette_indexing WHERE id=?', (self.index,)).fetchone()
            edition = json.loads(digest['payload'])
            digest_value = edition['document']['sha256']
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (digest_value, 1, 'vision', edition['native_policy_version'], json.dumps(old),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            schedule_vision_repair(db, self.repo, index, edition)
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        self.assertIsNotNone(job)
        self.assertEqual(job['payload']['cached_reverify'], VERIFICATION_VERSION)
        page = {**old, 'verification_version': VERIFICATION_VERSION, 'independent_verification': True}
        output = {'page': page, 'validation': {'accepted': True, 'reason': 'automatic_quality_checks_passed'}}
        program = 'print(' + repr(json.dumps(output)) + ', flush=True)'
        def execute(repo, claimed, turn, command):
            return run_controlled_process(repo, claimed, turn, [sys.executable, '-c', program])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_DATA_DIR': folder, 'DENTRO_AGENT_ENABLED': '0', 'DENTRO_VISION_URL': ''}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute), \
                patch('app.document_stages.vision_stage', side_effect=AssertionError('model was invoked')):
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE digest=? AND page=1 AND stage='vision'", (digest_value,)).fetchone()
            saved, validation = json.loads(row['payload']), json.loads(row['validation'])
            self.assertTrue(validation['accepted'])
            self.assertEqual(saved['text'], old['text'])
            self.assertEqual(saved['repair_history'][0]['payload'], old)
            self.assertFalse(saved['repair_history'][0]['validation']['accepted'])
            self.assertEqual(db.execute('SELECT state FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()['state'], 'succeeded')


    def test_incomplete_legacy_cache_is_not_scheduled(self):
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'],
                 json.dumps({'page': 1, 'text': 'Incomplete legacy transcription'}),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
        self.assertIsNone(self.queue.claim(['ingestion_gazette_vision']))
        with transaction(self.repo) as db:
            db.execute("UPDATE document_page_versions SET payload=?,validation=? WHERE stage='vision'",
                (json.dumps({'page': 1, 'text': 'Transcription', 'model': 'fixture', 'uncertain': False,
                             'verification_version': '1'}),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'})))
            schedule_vision_repair(db, self.repo, index, edition)
        self.assertIsNone(self.queue.claim(['ingestion_gazette_vision']))
        with transaction(self.repo) as db:
            db.execute("UPDATE document_page_versions SET payload=?,validation=? WHERE stage='vision'",
                (json.dumps({'page': 1, 'text': 'Transcription', 'model': 'fixture', 'uncertain': False}),
                 json.dumps({'accepted': 'false', 'reason': 'vision_not_independently_verified'})))
            schedule_vision_repair(db, self.repo, index, edition)
        self.assertIsNone(self.queue.claim(['ingestion_gazette_vision']))

    def test_explicit_retry_precedes_cached_recheck(self):
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        original = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE id=?", (original['id'],))
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'],
                 json.dumps({'page': 1, 'text': 'A retained transcription', 'model': 'fixture',
                             'uncertain': False, 'verification_version': VERIFICATION_VERSION - 1}),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
        self.assertTrue(self.queue.retry(original['id']))
        self.assertEqual(self.queue.claim(['ingestion_gazette_vision'])['id'], original['id'])

    def test_cached_recheck_skips_when_cpu_evidence_becomes_accepted(self):
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (edition['document']['sha256'], 1, 'vision', edition['native_policy_version'],
                 json.dumps({'page': 1, 'text': 'A retained transcription', 'model': 'fixture',
                             'uncertain': False, 'verification_version': VERIFICATION_VERSION - 1}),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
            db.execute("UPDATE document_page_versions SET validation=? WHERE stage='ocr'",
                       (json.dumps({'accepted': True}),))
        job = self.queue.claim(['ingestion_gazette_vision'])
        with patch('app.ingestion_gazette_repair.run_controlled_process') as process:
            self.assertEqual(vision_gazette_page(self.repo, job), Acknowledged('repair_ready_for_safe_reindex'))
            process.assert_not_called()

    def test_changed_cached_output_is_not_overwritten(self):
        from app.pdf_text import ExtractionError
        from app.vision_evidence import VERIFICATION_VERSION
        self.prepare([[]])
        self.run_turn()
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150), 'x')
        self.process_page(self.queue.claim(['ingestion_ocr'], lease_seconds=150), 'x')
        old = {'page': 1, 'text': 'A retained independently corroborated document passage.', 'uncertain': False,
               'model': 'fixture-model', 'verification_version': VERIFICATION_VERSION - 1, 'independent_verification': False}
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            edition = json.loads(index['payload'])
            digest = edition['document']['sha256']
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='ingestion_gazette_vision'")
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                (digest, 1, 'vision', edition['native_policy_version'], json.dumps(old),
                 json.dumps({'accepted': False, 'reason': 'vision_not_independently_verified'}), 1))
            schedule_vision_repair(db, self.repo, index, edition)
        job = self.queue.claim(['ingestion_gazette_vision'], lease_seconds=150)
        page = {**old, 'verification_version': VERIFICATION_VERSION, 'independent_verification': True}
        output = {'page': page, 'validation': {'accepted': True, 'reason': 'automatic_quality_checks_passed'}}
        program = 'print(' + repr(json.dumps(output)) + ', flush=True)'
        def execute(repo, claimed, turn, command):
            result = run_controlled_process(repo, claimed, turn, [sys.executable, '-c', program])
            with repo.connection() as db:
                db.execute("UPDATE document_page_versions SET payload=? WHERE digest=? AND page=1 AND stage='vision'",
                           (json.dumps({**old, 'text': 'concurrent replacement'}), digest))
            return result
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {'DENTRO_DATA_DIR': folder}), \
                patch('app.ingestion_gazette_repair.run_controlled_process', side_effect=execute), \
                self.assertRaisesRegex(ExtractionError, 'changed during verification'):
            vision_gazette_page(self.repo, job)
        with self.repo.connection() as db:
            row = db.execute("SELECT payload,validation FROM document_page_versions WHERE digest=? AND page=1 AND stage='vision'", (digest,)).fetchone()
            self.assertEqual(json.loads(row['payload'])['text'], 'concurrent replacement')
            self.assertFalse(json.loads(row['validation'])['accepted'])


class CachedReverificationSQLite(CachedReverificationAssertions, contracts.IngestionContractsTest):
    pass


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class CachedReverificationPostgres(CachedReverificationAssertions, contracts.IngestionPostgresTest):
    pass
