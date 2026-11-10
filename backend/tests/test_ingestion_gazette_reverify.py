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
