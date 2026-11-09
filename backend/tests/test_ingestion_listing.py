import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_listing import enumerate_listing, request_listing
from app.job_queue import Acknowledged
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class ListingAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record

    def request(self, lane='current', token=None):
        definition = {**self.entry['definition'], 'registry_id': self.entry['id']}
        return request_listing(self.repo, self.source, definition, lane, token)

    def claim(self):
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE state='queued'")
        return self.queue.claim(['ingestion_listing'])

    def test_one_listing_page_atomically_hands_off_all_candidates_without_it_filtering(self):
        self.prepare()
        self.assertEqual(self.request(), 1)
        body = json.dumps({'items': [self.record('one', document_url='https://publisher.example.org/journal/one.pdf'),
            self.record('two', notice='02/2026', excerpt='Cargos de motorista, requisitos no edital.')], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body) as fetch:
            self.assertEqual(enumerate_listing(self.repo, self.claim()), Acknowledged('idle'))
        self.assertEqual(fetch.call_count, 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_record_observations').fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_admission'").fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
            row = db.execute('SELECT * FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['desired_generation'], row['applied_generation'], row['state']), (1, 1, 'idle'))
        self.assertEqual(self.request(), 1)
        self.assertIsNone(self.claim())

    def test_force_during_running_page_does_not_satisfy_the_newer_refresh(self):
        self.prepare()
        self.request(token='2026-11-04T12:00:00+00:00')
        job = self.claim()
        body = json.dumps({'items': [self.record()], 'end': True}).encode()
        def fetch(*args, **kwargs):
            self.assertEqual(self.request(token='2026-11-04T12:00:01+00:00'), 2)
            return body
        with patch('collectors.sources.fetch', side_effect=fetch):
            self.assertEqual(enumerate_listing(self.repo, job), Acknowledged('ready'))
        with self.repo.connection() as db:
            row = db.execute('SELECT * FROM ingestion_listing_requests').fetchone()
            self.assertEqual((row['desired_generation'], row['applied_generation']), (2, 1))
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(enumerate_listing(self.repo, self.claim()), Acknowledged('idle'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT applied_generation FROM ingestion_listing_requests').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs').fetchone()[0], 3)

    def test_current_and_five_year_historical_enumeration_are_independent(self):
        self.prepare()
        self.request(lane='historical')
        self.request(lane='current')
        with self.repo.connection() as db:
            rows = db.execute('SELECT lane,payload FROM ingestion_listing_requests ORDER BY lane').fetchall()
        windows = {row['lane']: json.loads(row['payload'])['window'] for row in rows}
        self.assertLess(windows['historical']['from_date'], windows['current']['from_date'])
        self.assertEqual(windows['historical']['to_date'], windows['current']['to_date'])
        self.assertIsNotNone(self.claim())
        self.assertIsNotNone(self.claim())

    def test_ledger_and_candidate_jobs_roll_back_together_on_handoff_failure(self):
        self.prepare()
        self.request()
        with self.repo.connection() as db:
            if hasattr(db, 'raw'):
                db.execute("ALTER TABLE worker_jobs ADD CONSTRAINT fixture_handoff_failure CHECK(kind<>'ingestion_admission')")
            else:
                db.execute("CREATE TRIGGER fixture_handoff_failure BEFORE INSERT ON worker_jobs WHEN NEW.kind='ingestion_admission' BEGIN SELECT RAISE(ABORT,'fixture_handoff_failure'); END")
        body = json.dumps({'items': [self.record()], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body), self.assertRaises(Exception):
            enumerate_listing(self.repo, self.claim())
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_runs').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT applied_generation FROM ingestion_listing_requests').fetchone()[0], 0)

    def test_worker_chain_admits_candidates_without_manual_queue_steps(self):
        self.prepare()
        self.request()
        body = json.dumps({'items': [self.record(document_url='https://publisher.example.org/journal/edital.pdf')], 'end': True}).encode()
        from app.worker import process_job
        with patch('collectors.sources.fetch', return_value=body):
            self.assertEqual(process_job(self.repo, self.queue, self.claim(), '/unused/catalog.json'), 'idle')
        admission = self.queue.claim(['ingestion_admission'])
        self.assertIsNotNone(admission)
        self.assertEqual(process_job(self.repo, self.queue, admission, '/unused/catalog.json'), 'admitted')
        self.assertIsNotNone(self.queue.claim(['ingestion_fetch']))

    def test_unresolved_candidate_keeps_a_bounded_inspection_handoff(self):
        self.prepare()
        self.request()
        body = json.dumps({'items': [self.record(title='Publicacao com identidade incompleta', excerpt='Detalhes no documento oficial.')], 'end': True}).encode()
        enumerate_listing_job = self.claim()
        with patch('collectors.sources.fetch', return_value=body):
            enumerate_listing(self.repo, enumerate_listing_job)
        from app.worker import process_job
        admission = self.queue.claim(['ingestion_admission'])
        self.assertEqual(process_job(self.repo, self.queue, admission, '/unused/catalog.json'), 'waiting_inspection')
        inspection = self.queue.claim(['ingestion_inspection'])
        self.assertEqual(inspection['job_key'], admission['job_key'])
        self.assertEqual(inspection['attempts'], 1)

    def test_record_refresh_during_admission_preserves_one_latest_continuation(self):
        self.prepare()
        self.request(token='2026-11-04T12:00:00+00:00')
        first = json.dumps({'items': [self.record(document_url='https://publisher.example.org/journal/edital.pdf')], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=first):
            enumerate_listing(self.repo, self.claim())
        old = self.queue.claim(['ingestion_admission'])
        self.request(token='2026-11-04T12:00:01+00:00')
        second = json.dumps({'items': [self.record(notice='02/2026', document_url='https://publisher.example.org/journal/edital.pdf')], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=second):
            enumerate_listing(self.repo, self.claim())
        from app.worker import process_job
        self.assertEqual(process_job(self.repo, self.queue, old, '/unused/catalog.json'), 'superseded')
        current = self.queue.claim(['ingestion_admission'])
        self.assertEqual(current['id'], old['id'])
        self.assertEqual(current['payload']['record_revision'], 2)
        self.assertEqual(process_job(self.repo, self.queue, current, '/unused/catalog.json'), 'admitted')

    def test_pagination_checkpoint_survives_repository_restart(self):
        self.prepare()
        definition = self.registry.get(self.source)
        definition['definition']['config']['pagination'] = {'parameter': 'page', 'page_size': 1}
        self.registry.revise(definition, definition['revision'], 'paginated listing restart fixture')
        self.entry = self.registry.get(self.source)
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_storage import transaction
        from app.job_queue import JobQueue
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        self.request()
        first = json.dumps({'items': [self.record('one')], 'end': False}).encode()
        last = json.dumps({'items': [self.record('two', notice='02/2026')], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=first):
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'ready')
        old_repo = self.repo
        self.repo = type(old_repo)(getattr(old_repo, 'database_url', None) or old_repo.path)
        self.queue = JobQueue(self.repo)
        with patch('collectors.sources.fetch', return_value=last) as fetch:
            self.assertEqual(enumerate_listing(self.repo, self.claim()).outcome, 'idle')
        self.assertIn('page=2', fetch.call_args.args[0])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM discovery_records').fetchone()[0], 2)

    def test_force_keeps_unfinished_pagination_and_runs_a_separate_fresh_cycle(self):
        self.prepare()
        entry = self.registry.get(self.source)
        entry['definition']['config']['pagination'] = {'parameter': 'page', 'page_size': 1}
        self.registry.revise(entry, entry['revision'], 'paginated listing fixture')
        self.entry = self.registry.get(self.source)
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_storage import transaction
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
        self.request(token='2026-11-04T12:00:00+00:00')
        first = json.dumps({'items': [self.record('one')], 'end': False}).encode()
        last = json.dumps({'items': [self.record('two', notice='02/2026')], 'end': True}).encode()
        def force_during_fetch(*args, **kwargs):
            self.request(token='2026-11-04T12:00:01+00:00')
            return first
        with patch('collectors.sources.fetch', side_effect=force_during_fetch):
            self.assertEqual(enumerate_listing(self.repo, self.claim()), Acknowledged('ready'))
        with self.repo.connection() as db:
            row = db.execute('SELECT cursor,payload FROM ingestion_listing_requests').fetchone()
            self.assertEqual(json.loads(row['cursor'])['page'], 2)
            self.assertEqual(json.loads(row['payload'])['active_cycle']['generation'], 1)
        with patch('collectors.sources.fetch', return_value=last):
            self.assertEqual(enumerate_listing(self.repo, self.claim()), Acknowledged('ready'))
        with self.repo.connection() as db:
            row = db.execute('SELECT applied_generation,cursor,payload FROM ingestion_listing_requests').fetchone()
            self.assertEqual(row['applied_generation'], 1)
            self.assertIsNone(row['cursor'])
            self.assertEqual(json.loads(row['payload'])['active_cycle']['generation'], 2)
        with patch('collectors.sources.fetch', side_effect=[first, last]):
            self.assertEqual(enumerate_listing(self.repo, self.claim()), Acknowledged('ready'))
            self.assertEqual(enumerate_listing(self.repo, self.claim()), Acknowledged('idle'))

    def selected_v2_source(self):
        from app.collection import configured_targets
        from app.ingestion_routes import set_route
        from platform_fixtures import configure_owner
        owner = configure_owner(self.repo, {**self.entry['definition'], 'registry_id': self.entry['id']})
        target, = configured_targets(self.repo)
        set_route(self.repo, 'source:' + target['id'], 'v2', 0, {'reason': 'selected source fixture'})
        return owner, target

    def test_v2_scheduler_does_not_reset_legacy_extraction_metadata(self):
        from app.dispatcher import dispatch
        self.prepare()
        self.selected_v2_source()
        with self.repo.connection() as db:
            db.execute('''INSERT INTO extraction_documents(archive_key,job_key,document,status,updated_at)
                VALUES (?,?,'{}','extracted',0)''', ('legacy/' + 'a' * 64, 'legacy-complete'))
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '0', 'DENTRO_PROGRESSIVE_PUBLICATION': '1'}):
            dispatch(self.repo)
        with self.repo.connection() as db:
            row = db.execute('SELECT job_key,status FROM extraction_documents').fetchone()
            self.assertEqual((row['job_key'], row['status']), ('legacy-complete', 'extracted'))

    def test_scheduler_dispatches_selected_source_and_preserves_newer_force_request(self):
        from app.dispatcher import dispatch
        from app.worker import process_job
        self.prepare()
        owner, target = self.selected_v2_source()
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '0'}):
            dispatch(self.repo)
            with self.repo.connection() as db:
                rows = db.execute('SELECT lane,desired_generation FROM ingestion_listing_requests WHERE source_id=? ORDER BY lane',
                                  (target['id'],)).fetchall()
                self.assertEqual([(row['lane'], row['desired_generation']) for row in rows], [('current', 1), ('historical', 1)])
                db.execute("UPDATE worker_jobs SET available_at=? WHERE job_key=?", (9999999999, 'listing:' + target['id'] + ':historical'))
            self.repo.queue_collection_refresh(owner, [target['id']])
            dispatch(self.repo)
            job = self.queue.claim(['ingestion_listing'])
            self.assertEqual(job['payload']['lane'], 'current')
            body = json.dumps({'items': [self.record()], 'end': True}).encode()
            def refresh_during_fetch(*args, **kwargs):
                self.repo.queue_collection_refresh(owner, [target['id']])
                dispatch(self.repo)
                return body
            with patch('collectors.sources.fetch', side_effect=refresh_during_fetch):
                self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'ready')
            self.assertEqual(len(self.repo.pending_collection_refreshes()), 1)
            with patch('collectors.sources.fetch', return_value=body):
                self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_listing']), '/unused/catalog.json'), 'idle')
        self.assertEqual(self.repo.pending_collection_refreshes(), [])
        with self.repo.connection() as db:
            row = db.execute("SELECT desired_generation,applied_generation FROM ingestion_listing_requests WHERE source_id=? AND lane='current'",
                             (target['id'],)).fetchone()
            self.assertEqual((row['desired_generation'], row['applied_generation']), (3, 3))
            self.assertIsNone(db.execute("SELECT id FROM worker_jobs WHERE job_key=?", ('collection:' + target['id'],)).fetchone())

    def test_scheduler_keeps_unready_reader_blocked_without_legacy_fallback(self):
        from app.dispatcher import dispatch
        from app.ingestion_registry import validate_reader_result
        from app.ingestion_storage import transaction
        self.prepare()
        owner, target = self.selected_v2_source()
        with transaction(self.repo) as db:
            validate_reader_result(db, self.entry, {'status': 'navigation_validated'})
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '0'}):
            dispatch(self.repo)
            with self.repo.connection() as db:
                row = db.execute('SELECT reason FROM ingestion_dispatch_blocks WHERE source_id=?', (target['id'],)).fetchone()
                self.assertIn('verified enumeration reader', row['reason'])
                self.assertIsNone(db.execute('SELECT id FROM worker_jobs WHERE job_key=?', ('collection:' + target['id'],)).fetchone())
            from app.research_workflow import research_status
            self.assertEqual(research_status(self.repo, owner)['ingestion_blocks'][0]['category'], 'reader')
            with transaction(self.repo) as db:
                validate_reader_result(db, self.entry, {'status': 'sample_validated', 'enumeration_verified': True})
            dispatch(self.repo)
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT reason FROM ingestion_dispatch_blocks WHERE source_id=?', (target['id'],)).fetchone())
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_listing_requests WHERE source_id=?', (target['id'],)).fetchone()[0], 2)

    def test_account_status_reports_only_its_selected_source_issues(self):
        from app.research_workflow import research_status
        self.prepare()
        owner, target = self.selected_v2_source()
        with self.repo.connection() as db:
            db.execute('''INSERT INTO discovery_records(source_id,record_key,revision,kind,payload,outcome,budget,updated_at)
                VALUES (?, 'unresolved',1,'unresolved',?,'inspection_incomplete','{}',100)''',
                (target['id'], json.dumps({'title': 'Edital não identificado', 'url': 'https://publisher.example.org/journal/one'})))
            db.execute("INSERT INTO ingestion_inspection_evidence VALUES (?, 'unresolved',1,'incomplete',?,101)",
                       (target['id'], json.dumps({'reason': 'inspection_identity_ambiguous'})))
        result = research_status(self.repo, owner)['ingestion_issues']
        self.assertEqual(result['inspections']['total'], 1)
        self.assertEqual(result['inspections']['items'][0]['source_id'], target['id'])
        self.assertEqual(result['file_refreshes']['total'], 0)


class ListingSqliteTest(ListingAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ListingPostgresTest(ListingSqliteTest):
    repository = contracts.IngestionPostgresTest.repository
