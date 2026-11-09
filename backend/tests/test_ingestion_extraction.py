import hashlib
import importlib.util
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.document_quality import POLICY_VERSION
from app.ingestion_admission_pool import admit_turn, ready_subject
from app.ingestion_extraction import _decode_batch, reconcile_pdf
from app.ingestion_controlled_process import run_controlled_process
from app.ingestion_page_plan import page_plan
from app.ingestion_resources import record_version
from app.ingestion_work import request_association
from app.job_queue import Acknowledged
from collectors.sources import archive_response
import test_ingestion_contracts as contracts
from test_ingestion_gazette import edition_pdf


class ExtractionAssertions:
    def pending_pdf(self, count=9):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder.name + '/archive',
                                      'DENTRO_DATA_DIR': folder.name})
        env.start()
        self.addCleanup(env.stop)
        body = edition_pdf([['Concurso publico para cargos de tecnologia da informacao e desenvolvimento.',
                             'Edital de abertura com remuneracao de 12345 e requisitos especificos.']] * count)
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('extraction_fixture', body, digest)
        record_version(self.repo, self.resource, {'sha256': digest, 'archive_key': archive,
            'media_type': 'application/pdf', 'url': 'https://publisher.example.org/edital.pdf'})
        association = self.associate()
        return association, digest

    def claim_stage(self):
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE state='queued'")
        return self.queue.claim(['ingestion_reconcile', 'ingestion_layout', 'ingestion_ocr'], lease_seconds=150)

    def test_preview_then_eight_pages_checkpoint_and_release_the_physical_slot(self):
        association, digest = self.pending_pdf()
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('checkpointed'))
        row = self.row('contest_resources', 'id', association)
        self.assertEqual((row['state'], row['applied_generation'], row['attempts']), ('ready', 0, 0))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM processing_turns WHERE state IN ('running','stopping')").fetchone()[0], 0)
            self.assertEqual(page_plan(db, digest)['first'], 2)
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('succeeded'))
        row = self.row('contest_resources', 'id', association)
        self.assertEqual(row['applied_generation'], row['desired_generation'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 9)
            turns = db.execute('SELECT payload FROM processing_turns ORDER BY deadline').fetchall()
        self.assertEqual(sorted(json.loads(turn['payload'])['input']['count'] for turn in turns), [1, 8])

    def test_two_selected_accounts_share_one_pdf_extraction(self):
        from app.collection import configured_targets
        from app.ingestion_routes import set_route
        from platform_fixtures import seed_registry, configure_owner
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        definition = seed_registry(self.repo, folder.name)['definition']
        first = configure_owner(self.repo, definition)
        second = self.repo.create_user('other-fixture-owner', 'fixture-password')
        self.repo.set_region_preferences(second, self.repo.get_region_preferences(first))
        self.repo.set_collection_sources(second, [definition])
        first_targets = configured_targets(self.repo, first)
        second_targets = configured_targets(self.repo, second)
        self.assertEqual([target['id'] for target in first_targets], [target['id'] for target in second_targets])
        selected, = first_targets
        set_route(self.repo, 'source:' + selected['id'], 'v2', 0, {'reason': 'account fixture'})
        association, digest = self.pending_pdf(1)
        for owner in (first, second):
            edges = [{'owner_id': owner, 'selected_source': selected['id'], 'path': str(index)}
                     for index in range(5000)]
            result = request_association(self.repo, 'workspace', self.resource, 'whole', self.context,
                                         edges, selected['id'])
            self.assertEqual(result, association)
        from app.ingestion_extraction import run_controlled_process
        with patch('app.ingestion_extraction.run_controlled_process', wraps=run_controlled_process) as execute:
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('succeeded'))
            self.assertEqual(execute.call_count, 1)
        self.assertIsNone(self.claim_stage())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_provenance').fetchone()[0], 10001)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions WHERE digest=?', (digest,)).fetchone()[0], 1)

    def test_second_association_reuses_pages_without_launching_another_process(self):
        self.pending_pdf(1)
        reconcile_pdf(self.repo, self.claim_stage())
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('other','edition:two','{}',0)")
        other = request_association(self.repo, 'other', self.resource, 'whole', self.context,
                                    {'source': 'second proof'}, 'source')
        with patch('app.ingestion_extraction.run_controlled_process', side_effect=AssertionError('Repeated extraction')):
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('succeeded'))
        self.assertEqual(self.row('contest_resources', 'id', other)['state'], 'idle')

    def test_layout_and_ocr_target_only_rejected_pages_then_wait_without_agent(self):
        association, digest = self.pending_pdf(3)
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,3)', (digest, POLICY_VERSION))
            for number in range(1, 4):
                for stage in ('native', 'layout', 'ocr'):
                    accepted = number != 2
                    if number == 2 and stage != 'native':
                        continue
                    db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,0)',
                        (digest, number, stage, POLICY_VERSION, json.dumps({'page': number, 'text': 'Texto independente 12345'}),
                         json.dumps({'accepted': accepted})))
            self.assertEqual(page_plan(db, digest), {'stage': 'layout', 'first': 2, 'count': 1, 'total_pages': 3})
        job = self.claim_stage()
        self.assertEqual(reconcile_pdf(self.repo, job), Acknowledged('deferred'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT kind FROM worker_jobs WHERE id=?', (job['id'],)).fetchone()[0], 'ingestion_layout')
            for stage in ('layout', 'ocr'):
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,0)',
                    (digest, 2, stage, POLICY_VERSION, json.dumps({'page': 2, 'text': ''}), json.dumps({'accepted': False})))
        with patch('app.ingestion_extraction.run_controlled_process', side_effect=AssertionError('Agent must stay paused')):
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('waiting'))
        row = self.row('contest_resources', 'id', association)
        self.assertEqual((row['state'], row['reason'], row['applied_generation']), ('waiting', 'waiting_agent_verification', 0))
        self.assertIsNone(self.claim_stage())

    def test_cpu_pressure_does_not_spend_association_or_job_attempts(self):
        association, _ = self.pending_pdf()
        subjects = [ready_subject(self.repo, 'inspection', 'busy-' + str(index), {'revision': 1}, 'source') for index in range(2)]
        from test_ingestion_admission_pool import AdmissionPoolAssertions
        for index, subject in enumerate(subjects):
            job = AdmissionPoolAssertions.job(self, subject)
            self.assertTrue(admit_turn(self.repo, job, subject, 'native', {'digest': str(index)})['admitted'])
        job = self.claim_stage()
        self.assertEqual(reconcile_pdf(self.repo, job), Acknowledged('deferred'))
        self.assertEqual(self.row('contest_resources', 'id', association)['attempts'], 0)
        self.assertEqual(self.row('worker_jobs', 'id', job['id'])['attempts'], 0)

    def test_checkpoint_survives_repository_reopen_without_repeating_preview(self):
        association, digest = self.pending_pdf(3)
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('checkpointed'))
        from app.job_queue import JobQueue
        locator = self.repo.database_url if hasattr(self.repo, 'database_url') else self.repo.path
        self.repo = type(self.repo)(locator)
        self.queue = JobQueue(self.repo)
        with self.repo.connection() as db:
            self.assertEqual(page_plan(db, digest)['first'], 2)
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('succeeded'))
        self.assertEqual(self.row('contest_resources', 'id', association)['state'], 'idle')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions WHERE digest=?', (digest,)).fetchone()[0], 3)

    def test_first_page_without_it_does_not_skip_later_role(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder.name + '/archive', 'DENTRO_DATA_DIR': folder.name})
        env.start()
        self.addCleanup(env.stop)
        body = edition_pdf([['Concurso publico para cargos administrativos e disposicoes gerais.'],
                            ['Cargo de tecnologia da informacao com remuneracao e requisitos 12345.']])
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('later_role', body, digest)
        record_version(self.repo, self.resource, {'sha256': digest, 'archive_key': archive,
            'media_type': 'application/pdf', 'url': 'https://publisher.example.org/edital.pdf'})
        association = self.associate()
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('checkpointed'))
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 0)
        with self.repo.connection() as db:
            self.assertEqual(page_plan(db, digest)['first'], 2)
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('succeeded'))
        with self.repo.connection() as db:
            page = db.execute("SELECT payload FROM document_page_versions WHERE digest=? AND page=2 AND stage='native'", (digest,)).fetchone()
        self.assertIn('tecnologia da informacao', json.loads(page['payload'])['text'].lower())

    def test_waiting_for_agent_does_not_block_independent_pdf(self):
        waiting, digest = self.pending_pdf(1)
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,1)', (digest, POLICY_VERSION))
            for stage in ('native', 'layout', 'ocr'):
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,0)',
                    (digest, 1, stage, POLICY_VERSION, json.dumps({'page': 1, 'text': ''}), json.dumps({'accepted': False})))
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('waiting'))
        self.assertEqual(self.row('contest_resources', 'id', waiting)['reason'], 'waiting_agent_verification')
        from app.ingestion_resources import register_resource
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('other','edition:two','{}',0)")
        resource = register_resource(self.repo, 'source', 'https://publisher.example.org/other.pdf')
        body = edition_pdf([['Concurso publico tecnologia da informacao, requisitos especificos e remuneracao 4000.']])
        other_digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('other_fixture', body, other_digest)
        record_version(self.repo, resource, {'sha256': other_digest, 'archive_key': archive,
            'media_type': 'application/pdf', 'url': 'https://publisher.example.org/other.pdf'})
        other = request_association(self.repo, 'other', resource, 'whole', self.context, {'proof': 'fixture'}, 'source')
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('succeeded'))
        self.assertEqual(self.row('contest_resources', 'id', other)['state'], 'idle')
        self.assertEqual(self.row('contest_resources', 'id', waiting)['state'], 'waiting')

    def test_parent_does_not_accept_child_claimed_validation_or_dropped_numbers(self):
        _, digest = self.pending_pdf(1)
        with self.repo.connection() as db:
            db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,0)',
                (digest, 1, 'native', POLICY_VERSION, json.dumps({'page': 1, 'text': 'Remuneracao e requisitos para tecnologia da informacao 12345'}), '{}'))
        packets = [{'total_pages': 1, 'first_page': 1}, {'page': 1, 'text': 'Remuneracao e requisitos para tecnologia da informacao',
                                                     'validation': {'accepted': True}, 'ocr_confidence': 99}]
        output = {'output': ''.join(json.dumps(packet) + '\n' for packet in packets), 'complete': True}
        batch = _decode_batch(self.repo, digest, {'stage': 'ocr', 'first': 1, 'count': 1, 'total_pages': 1}, output)
        self.assertFalse(batch['pages'][0]['validation']['accepted'])
        self.assertEqual(batch['pages'][0]['validation']['reason'], 'numeric_evidence_missing')

    def test_deadline_retains_completed_page_and_does_not_spend_failure_allowance(self):
        association, _ = self.pending_pdf()
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_processing_policy WHERE id=1').fetchone()
            policy = {**json.loads(row['payload']), 'preview_seconds': 3}
            db.execute('UPDATE ingestion_processing_policy SET payload=? WHERE id=1', (json.dumps(policy),))
        header = json.dumps({'total_pages': 9, 'first_page': 1})
        page = json.dumps({'page': 1, 'text': 'Texto oficial suficientemente longo sobre concurso de tecnologia e remuneracao 12345'})
        command = [sys.executable, '-c', f'import time; print({header!r},flush=True); print({page!r},flush=True); time.sleep(60)']
        def process(repo, job, turn, ignored):
            return run_controlled_process(repo, job, turn, command)
        with patch('app.ingestion_extraction.run_controlled_process', side_effect=process):
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('checkpointed'))
        row = self.row('contest_resources', 'id', association)
        self.assertEqual((row['state'], row['attempts'], row['applied_generation']), ('ready', 0, 0))
        with self.repo.connection() as db:
            turn = db.execute('SELECT state,process_receipt FROM processing_turns').fetchone()
            self.assertEqual(turn['state'], 'finished')
            self.assertEqual(json.loads(turn['process_receipt'])['reason'], 'deadline')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 1)

    def test_no_progress_exhausts_generation_without_automatic_resurrection(self):
        association, _ = self.pending_pdf()
        with self.repo.connection() as db:
            db.execute('UPDATE contest_resources SET max_attempts=2 WHERE id=?', (association,))
            db.execute('UPDATE worker_jobs SET max_attempts=2')
        def process(repo, job, turn, ignored):
            return run_controlled_process(repo, job, turn, [sys.executable, '-c', 'raise SystemExit(1)'])
        with patch('app.ingestion_extraction.run_controlled_process', side_effect=process):
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('retry'))
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('failed'))
        self.assertEqual(self.row('contest_resources', 'id', association)['state'], 'failed')
        self.associate('another equivalent path')
        self.assertIsNone(self.claim_stage())

    def test_existing_tesseract_runs_inside_supervised_cpu_turn(self):
        self.pending_pdf(1)
        job = self.claim_stage()
        subject = ready_subject(self.repo, 'inspection', 'ocr-smoke', {'revision': 1}, 'source')
        with self.repo.connection() as db:
            target = json.loads(db.execute('SELECT desired_input FROM contest_resources').fetchone()[0])
            from app.ingestion_resources import immutable_input
            target.update(immutable_input(db, self.resource, target['semantic_generation']))
        from app.ingestion_pdf import archived_pdf_path
        turn = admit_turn(self.repo, job, subject, 'ocr', {'first': 1, 'count': 1})
        result = run_controlled_process(self.repo, job, turn, [sys.executable, '-m', 'app.ingestion_cpu',
            archived_pdf_path(target['document']), 'ocr', '1', '1'])
        from app.ingestion_admission_pool import finish_turn
        finish_turn(self.repo, turn, 'finished')
        self.assertTrue(result['complete'])
        packets = [json.loads(line) for line in result['output'].splitlines()]
        self.assertEqual(packets[1]['extraction_method'], 'ocr')
        self.assertIn('12345', packets[1]['text'])

    def test_worker_dispatch_accepts_atomic_checkpoint_without_second_acknowledgement(self):
        self.pending_pdf(1)
        from app.worker import process_job
        with patch('app.worker.JobQueue.finish', side_effect=AssertionError('Duplicate generic acknowledgement')):
            self.assertEqual(process_job(self.repo, self.queue, self.claim_stage(), '/unused/catalog.json'), 'succeeded')

    def test_lower_persisted_native_page_limit_is_respected(self):
        _, digest = self.pending_pdf(4)
        reconcile_pdf(self.repo, self.claim_stage())
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM ingestion_processing_policy WHERE id=1').fetchone()
            policy = {**json.loads(row['payload']), 'native_pages': 2}
            db.execute('UPDATE ingestion_processing_policy SET payload=? WHERE id=1', (json.dumps(policy),))
        self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('checkpointed'))
        with self.repo.connection() as db:
            self.assertEqual(page_plan(db, digest)['first'], 4)

    def test_revoked_completion_does_not_leave_a_phantom_ready_subject_blocking_other_sources(self):
        self.pending_pdf(1)
        from app.ingestion_routes import capture_routes, set_route
        from app.ingestion_storage import transaction
        from app.worker import process_job
        def process(repo, job, turn, command):
            result = run_controlled_process(repo, job, turn, command)
            set_route(repo, 'source:source', 'paused', 1, {'reason': 'revoke between CPU exit and commit'})
            return result
        with patch('app.ingestion_extraction.run_controlled_process', side_effect=process):
            self.assertEqual(process_job(self.repo, self.queue, self.claim_stage(), '/unused/catalog.json'), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects').fetchone()[0], 'waiting')
        set_route(self.repo, 'source:independent', 'v2', 0, {'reason': 'independent official publisher'})
        subject = ready_subject(self.repo, 'inspection', 'independent', {'revision': 1}, 'independent')
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['shared-resources', 'source:independent'], 'v2')
            self.queue.enqueue('ingestion_cpu', 'independent-cpu', {'source_id': 'independent', 'subject_id': subject,
                '_ingestion_fence': fence}, transaction=db)
        job = self.queue.claim(['ingestion_cpu'])
        turn = admit_turn(self.repo, job, subject, 'native', {'digest': 'independent'})
        self.assertTrue(turn['admitted'])
        from app.ingestion_admission_pool import abandon_unlaunched_turn
        self.assertTrue(abandon_unlaunched_turn(self.repo, job, turn, 'finished'))

    def test_failed_renewal_discards_uncommitted_pages_and_waits_outside_ready_queue(self):
        association, _ = self.pending_pdf(3)
        header = json.dumps({'total_pages': 3, 'first_page': 1})
        page = json.dumps({'page': 1, 'text': 'Texto oficial suficientemente longo sobre concurso de tecnologia e remuneracao 12345'})
        command = [sys.executable, '-c', f'import time; print({header!r},flush=True); print({page!r},flush=True); time.sleep(60)']
        def process(repo, job, turn, ignored):
            with patch('app.ingestion_controlled_process.JobQueue.renew', side_effect=OSError('temporary database failure')):
                return run_controlled_process(repo, job, turn, command)
        with patch('app.ingestion_extraction.run_controlled_process', side_effect=process):
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('retry'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT state FROM ingestion_subjects').fetchone()[0], 'waiting')
        self.assertEqual(self.row('contest_resources', 'id', association)['applied_generation'], 0)


class ExtractionSqliteTest(ExtractionAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    associate = contracts.IngestionContractsTest.associate
    row = contracts.IngestionContractsTest.row


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ExtractionPostgresTest(ExtractionSqliteTest):
    repository = contracts.IngestionPostgresTest.repository


@unittest.skipUnless(importlib.util.find_spec('docling') and os.environ.get('DOCLING_ARTIFACTS_PATH'),
                     'Dedicated CPU Docling image and models required')
class CpuLayoutConsumerTest(unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    associate = contracts.IngestionContractsTest.associate
    row = contracts.IngestionContractsTest.row
    pending_pdf = ExtractionAssertions.pending_pdf
    claim_stage = ExtractionAssertions.claim_stage

    def test_real_layout_turns_override_inherited_gpu_config_and_obey_two_page_limit(self):
        association, digest = self.pending_pdf(3)
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_pdf_metadata VALUES (?,?,3)', (digest, POLICY_VERSION))
            for number in range(1, 4):
                page = {'page': number, 'text': 'Concurso publico para cargos de tecnologia da informacao e desenvolvimento.\n'
                    'Edital de abertura com remuneracao de 12345 e requisitos especificos.'}
                db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,0)',
                    (digest, number, 'native', POLICY_VERSION, json.dumps(page), json.dumps({'accepted': False})))
        with patch.dict(os.environ, {'DENTRO_LAYOUT_DEVICE': 'cuda:0', 'CUDA_VISIBLE_DEVICES': '0,1'}):
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('deferred'))
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('checkpointed'))
            self.assertEqual(reconcile_pdf(self.repo, self.claim_stage()), Acknowledged('succeeded'))
        self.assertEqual(self.row('contest_resources', 'id', association)['state'], 'idle')
        with self.repo.connection() as db:
            pages = db.execute("SELECT payload FROM document_page_versions WHERE stage='layout'").fetchall()
            turns = db.execute('SELECT payload FROM processing_turns').fetchall()
        self.assertEqual(len(pages), 3)
        self.assertTrue(all(json.loads(page['payload'])['layout']['device'] == 'cpu' for page in pages))
        self.assertEqual(sorted(json.loads(turn['payload'])['input']['count'] for turn in turns), [1, 2])
