"""Shared proof lookup must not strand valid relationships beyond its first batch."""
import os
import json
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
import unittest

from app.ingestion_admission import admit_record
from app.worker import process_job
from app.ingestion_downloads import download_owned_resource
from app.ingestion_storage import transaction
from app.ingestion_proof_search import proof_generation
from test_ingestion_gazette import edition_pdf
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_resource_refresh import ResourceRefreshAssertions
import test_ingestion_contracts as contracts


class ProofPaginationAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record
    retain = AdmissionAssertions.retain
    job = AdmissionAssertions.job
    request_scan = ResourceRefreshAssertions.request_scan

    def proof_cohort(self, all_invalid=False):
        self.prepare()
        rows = self.retain(*(self.record(str(index), notice=str(index + 1) + '/2026',
            document_url='https://cdn.example.net/shared.pdf') for index in range(33)))
        for row in rows:
            admit_record(self.repo, self.job(row))
        with self.repo.connection() as db:
            proofs = db.execute('SELECT id FROM ingestion_resource_grants ORDER BY id').fetchall()
            self.assertEqual(len(proofs), 33)
            for proof in proofs if all_invalid else proofs[:32]:
                db.execute('UPDATE ingestion_resource_grants SET record_revision=record_revision+1 WHERE id=?', (proof['id'],))
        return proofs[-1]['id']

    def test_download_yields_before_network_then_uses_the_thirty_third_proof(self):
        self.proof_cohort()
        first = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch') as network:
            self.assertEqual(process_job(self.repo, self.queue, first, '/unused/catalog.json'), 'continued')
            network.assert_not_called()
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_fetch_executions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT attempts FROM worker_jobs WHERE id=?', (first['id'],)).fetchone()[0], 0)
        second = self.queue.claim(['ingestion_fetch'])
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Concurso publico. Edital 01/2026.']])) as network:
            self.assertEqual(process_job(self.repo, self.queue, second, '/unused/catalog.json'), 'succeeded')
            self.assertEqual(network.call_count, 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_fetch_executions').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT count(*) FROM resource_versions').fetchone()[0], 1)

    def test_fenced_fetch_continues_retargeting_before_a_current_proof(self):
        from app.ingestion_registry import bind_observed_channel
        from app.ingestion_routes import set_route
        self.prepare()
        original, = self.retain(self.record('original', notice='999/2026', document_url='https://cdn.example.net/shared.pdf'))
        admit_record(self.repo, self.job(original))
        old = self.queue.claim(['ingestion_fetch'])
        old_source = self.source
        self.source = 'independent-current-source'
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'independent official proof'})
        with transaction(self.repo) as db:
            bind_observed_channel(db, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        rows = self.retain(*(self.record('other-' + str(index), notice=str(index + 1) + '/2026',
            document_url='https://cdn.example.net/shared.pdf') for index in range(33)))
        for row in rows:
            admit_record(self.repo, self.job(row))
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE source_id=?', (old_source,))
            proofs = db.execute('SELECT id FROM ingestion_resource_grants WHERE active=1 ORDER BY id').fetchall()
            for proof in proofs[:32]:
                db.execute('UPDATE ingestion_resource_grants SET record_revision=record_revision+1 WHERE id=?', (proof['id'],))
        set_route(self.repo, 'source:' + old_source, 'paused', 1, {'reason': 'old source paused'})
        with patch('app.ingestion_downloads.fetch') as network:
            for expected in ('retargeted', 'retargeted', 'continued'):
                self.assertEqual(process_job(self.repo, self.queue, old, '/unused/catalog.json'), expected)
                old = self.queue.claim(['ingestion_fetch'])
                self.assertIsNotNone(old)
            network.assert_not_called()
        self.assertEqual(old['payload']['source_id'], self.source)
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Official public edition.']])) as network:
            self.assertEqual(process_job(self.repo, self.queue, old, '/unused/catalog.json'), 'succeeded')
            self.assertEqual(network.call_count, 1)

    def test_current_producer_adopts_revoked_fetch_owner_without_replacing_running_lease(self):
        from app.ingestion_fetch import begin_fetch, complete_fetch, request_fetch
        from app.ingestion_registry import bind_observed_channel
        from app.ingestion_routes import RouteChanged, set_route
        self.prepare()
        record, = self.retain(self.record(document_url='https://cdn.example.net/shared.pdf'))
        admit_record(self.repo, self.job(record))
        old = self.queue.claim(['ingestion_fetch'])
        execution = begin_fetch(self.repo, old)
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'old owner paused'})
        self.source = 'independent-current-source'
        set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'independent official proof'})
        with transaction(self.repo) as db:
            bind_observed_channel(db, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
        record, = self.retain(self.record('new-owner', notice='800/2026', document_url='https://cdn.example.net/shared.pdf'))
        admit_record(self.repo, self.job(record))
        resource = old['payload']['resource_key']
        for _ in range(10):
            self.assertEqual(request_fetch(self.repo, resource, self.source, 1), 2)
        current = self.queue.get(old['job_key'])
        self.assertEqual((current['lease_token'], current['attempts']), (old['lease_token'], 1))
        with self.assertRaises(RouteChanged):
            complete_fetch(self.repo, old, execution['id'], {'url': 'https://cdn.example.net/shared.pdf'})
        with patch('app.ingestion_downloads.fetch') as network:
            self.assertEqual(process_job(self.repo, self.queue, old, '/unused/catalog.json'), 'retargeted')
            network.assert_not_called()
        fresh = self.queue.claim(['ingestion_fetch'])
        self.assertEqual(fresh['payload']['source_id'], self.source)
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Official public edition.']])):
            self.assertEqual(process_job(self.repo, self.queue, fresh, '/unused/catalog.json'), 'succeeded')

    def test_schema_upgrade_is_idempotent_and_preserves_permission_counters(self):
        self.proof_cohort()
        with self.repo.connection() as db:
            rows = [tuple(row) for row in db.execute('SELECT * FROM ingestion_proof_sets ORDER BY resource_key').fetchall()]
        from app.ingestion_schema import SCHEMA
        with self.repo.connection() as db:
            for _ in range(2):
                if hasattr(db, 'raw'):
                    db.raw.execute(SCHEMA)
                else:
                    db.executescript(SCHEMA)
            self.assertEqual([tuple(row) for row in db.execute('SELECT * FROM ingestion_proof_sets ORDER BY resource_key').fetchall()], rows)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_schema_versions WHERE version=37').fetchone()[0], 1)

    def test_new_lower_id_proof_is_revisited_after_the_finite_old_pass(self):
        self.proof_cohort(all_invalid=True)
        self.request_scan()
        first = self.queue.claim(['ingestion_resource_refresh'])
        self.assertEqual(process_job(self.repo, self.queue, first, '/unused/catalog.json'), 'continued')
        stored = self.queue.get(first['job_key'])
        cursor = stored['payload']['_proof_search']['cursor']
        found = False
        for index in range(16):
            record, = self.retain(self.record('later-' + str(index), notice=str(100 + index) + '/2026',
                document_url='https://cdn.example.net/shared.pdf'))
            admit_record(self.repo, self.job(record))
            with self.repo.connection() as db:
                key = db.execute('SELECT id FROM ingestion_resource_grants WHERE record_key=?', (record['record_key'],)).fetchone()[0]
            if key < cursor:
                found = True
                break
        self.assertTrue(found, 'The actual newly admitted proof must precede the completed keyset cursor')
        second = self.queue.claim(['ingestion_resource_refresh'])
        self.assertEqual(process_job(self.repo, self.queue, second, '/unused/catalog.json'), 'continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_resource_refresh_seen').fetchone()[0], 0)
        third = self.queue.claim(['ingestion_resource_refresh'])
        self.assertEqual(process_job(self.repo, self.queue, third, '/unused/catalog.json'), 'resource_refresh_scheduled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_resource_refresh_gaps').fetchone()[0], 0)

    def test_unchanged_proof_retention_does_not_reset_search_input(self):
        self.prepare()
        record, = self.retain(self.record(document_url='https://cdn.example.net/shared.pdf'))
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            resource = db.execute('SELECT resource_key FROM ingestion_resource_grants').fetchone()[0]
            before = proof_generation(db, resource)
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            self.assertEqual(proof_generation(db, resource), before)

    def test_exhausted_unchanged_permission_search_does_not_alternate_cursors_forever(self):
        self.proof_cohort(all_invalid=True)
        with patch('app.ingestion_downloads.fetch') as network:
            first = self.queue.claim(['ingestion_fetch'])
            self.assertEqual(process_job(self.repo, self.queue, first, '/unused/catalog.json'), 'continued')
            second = self.queue.claim(['ingestion_fetch'])
            self.assertEqual(process_job(self.repo, self.queue, second, '/unused/catalog.json'), 'superseded')
            network.assert_not_called()
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_fetch_executions').fetchone()[0], 0)

    def test_gazette_download_reaches_the_thirty_third_exact_edition_request(self):
        from test_ingestion_gazette import GazetteAssertions
        from test_ingestion_edition_acquisition import EditionAcquisitionAssertions
        GazetteAssertions.prepare(self, [GazetteAssertions.act(self)])
        record = EditionAcquisitionAssertions.edition_record(self)
        self.assertEqual(process_job(self.repo, self.queue, self.job(record), '/unused/catalog.json'), 'edition_inventoried')
        with self.repo.connection() as db:
            original = dict(db.execute('SELECT * FROM ingestion_edition_requests').fetchone())
            for index in range(32):
                stale = {**original, 'id': '!stale-' + str(index).zfill(3), 'record_revision': original['record_revision'] + 1}
                db.execute('INSERT INTO ingestion_edition_requests VALUES (?,?,?,?,?,?,?,?,?)', tuple(stale.values()))
        with patch('app.ingestion_downloads.fetch') as network:
            first = self.queue.claim(['ingestion_fetch'])
            self.assertEqual(process_job(self.repo, self.queue, first, '/unused/catalog.json'), 'continued')
            network.assert_not_called()
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Official gazette content.']])) as network:
            second = self.queue.claim(['ingestion_fetch'])
            self.assertEqual(process_job(self.repo, self.queue, second, '/unused/catalog.json'), 'succeeded')
            self.assertEqual(network.call_count, 1)

    def test_stale_lease_cannot_checkpoint_permission_search(self):
        from app.ingestion_proof_search import proof_page, continue_proof_search
        from app.job_queue import LeaseLost
        self.proof_cohort()
        old = self.queue.claim(['ingestion_fetch'])
        resource = old['payload']['resource_key']
        with self.repo.connection() as db:
            page = proof_page(db, old, resource, 'download', {'test': 'lease barrier'})
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (old['id'],))
        fresh = self.queue.claim(['ingestion_fetch'])
        self.assertNotEqual(old['lease_token'], fresh['lease_token'])
        with self.assertRaises(LeaseLost), transaction(self.repo) as db:
            continue_proof_search(db, old, page)
        self.assertNotIn('_proof_search', self.queue.get(fresh['job_key'])['payload'])

    def test_malformed_persisted_search_cursor_fails_before_proof_reading(self):
        from app.ingestion_proof_search import proof_page
        self.proof_cohort()
        job = self.queue.claim(['ingestion_fetch'])
        job['payload']['_proof_search'] = {'cursor': ['invalid persisted value']}
        with self.repo.connection() as db, self.assertRaisesRegex(ValueError, 'Invalid persisted permission'):
            proof_page(db, job, job['payload']['resource_key'], 'download', {'test': 'invalid cursor'})

    def test_new_proof_after_final_search_check_keeps_a_runnable_fetch(self):
        self.assert_terminal_proof_arrival(False)

    def test_fenced_terminal_search_does_not_lose_a_new_current_source_proof(self):
        self.assert_terminal_proof_arrival(True)

    def assert_terminal_proof_arrival(self, fenced):
        from contextlib import contextmanager
        self.proof_cohort(all_invalid=True)
        first = self.queue.claim(['ingestion_fetch'])
        self.assertEqual(process_job(self.repo, self.queue, first, '/unused/catalog.json'), 'continued')
        second = self.queue.claim(['ingestion_fetch'])
        if fenced:
            from app.ingestion_registry import bind_observed_channel
            from app.ingestion_routes import set_route
            set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'old source paused'})
            self.source = 'independent-current-source'
            set_route(self.repo, 'source:' + self.source, 'v2', 0, {'reason': 'independent official proof'})
            with transaction(self.repo) as db:
                bind_observed_channel(db, self.source, {**self.entry['definition'], 'registry_id': self.entry['id']})
            self.assertEqual(process_job(self.repo, self.queue, second, '/unused/catalog.json'), 'retargeted')
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT attempts FROM worker_jobs WHERE id=?', (second['id'],)).fetchone()[0], 0)
            second = self.queue.claim(['ingestion_fetch'])
        original_connection = self.repo.connection
        fired = False
        owner = self
        class Probe:
            def __init__(self, db):
                self.db, self.final_check = db, False
            def __getattr__(self, name):
                return getattr(self.db, name)
            def execute(self, sql, *args):
                result = self.db.execute(sql, *args)
                if sql.startswith('SELECT generation FROM ingestion_proof_sets WHERE resource_key=? AND source_id=?'):
                    self.final_check = True
                return result
        @contextmanager
        def boundary():
            nonlocal fired
            with original_connection() as db:
                probe = Probe(db)
                yield probe
            if probe.final_check and not fired:
                fired = True
                record, = owner.retain(owner.record('arrived-after-final-check', notice='800/2026',
                    document_url='https://cdn.example.net/shared.pdf'))
                admit_record(owner.repo, owner.job(record))
        with patch.object(self.repo, 'connection', boundary), patch('app.ingestion_downloads.fetch') as network:
            process_job(self.repo, self.queue, second, '/unused/catalog.json')
            network.assert_not_called()
        self.assertTrue(fired)
        resumed = self.queue.claim(['ingestion_fetch'])
        self.assertIsNotNone(resumed, 'The newly admitted current proof must not lose its pending fetch')
        self.assertEqual(resumed['attempts'], 1, 'The first new-input claim must retain its full failure allowance')

    def test_reactivated_identical_proof_advances_the_set_generation(self):
        self.prepare()
        record, = self.retain(self.record(document_url='https://cdn.example.net/shared.pdf'))
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            resource = db.execute('SELECT resource_key FROM ingestion_resource_grants').fetchone()[0]
            before = proof_generation(db, resource)
            db.execute('UPDATE ingestion_resource_grants SET active=0')
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            self.assertEqual(proof_generation(db, resource), before + 1)

    def test_source_refresh_continues_to_the_thirty_third_valid_proof(self):
        self.proof_cohort()
        self.request_scan()
        first = self.queue.claim(['ingestion_resource_refresh'])
        self.assertEqual(process_job(self.repo, self.queue, first, '/unused/catalog.json'), 'continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_resource_refresh_seen').fetchone()[0], 0)
        second = self.queue.claim(['ingestion_resource_refresh'])
        self.assertIsNotNone(second)
        self.assertEqual(process_job(self.repo, self.queue, second, '/unused/catalog.json'), 'resource_refresh_scheduled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_fetch FROM ingestion_resource_state WHERE resource_key IN (SELECT resource_key FROM ingestion_resource_grants)').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_resource_refresh_gaps').fetchone()[0], 0)


class ProofPaginationSqliteTest(ProofPaginationAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ProofPaginationPostgresTest(ProofPaginationAssertions, unittest.TestCase):
    def wait_for_database_lock(self, pid):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            with self.repo.connection() as db:
                row = db.execute('SELECT wait_event_type FROM pg_stat_activity WHERE pid=?', (pid,)).fetchone()
            if row is not None and row['wait_event_type'] == 'Lock':
                return
            time.sleep(0.01)
        self.fail('Independent PostgreSQL writer did not reach the expected lock barrier')

    def test_actual_container_state_waits_before_locking_workspace(self):
        from test_ingestion_container import ContainerAssertions
        from test_ingestion_inspection import InspectionAssertions
        from app.ingestion_container import _scan_state, scan_container
        from app.ingestion_record_context import record_context
        from app.ingestion_storage import lock_admission_pool
        # Bind only setup helpers; execute the real native inspection and scan.
        self.candidate = lambda: InspectionAssertions.candidate(self)
        self.run_inspection_fetch = lambda body: InspectionAssertions.run_inspection_fetch(self, body)
        ContainerAssertions.inspected(self, '<a href="https://storage.example.org/one.pdf">Edital</a>')
        job = self.queue.claim(['ingestion_container'])
        context = record_context(self.repo, job)
        with self.repo.connection() as db:
            workspace = db.execute('SELECT workspace_id FROM ingestion_container_scans WHERE id=?', (job['payload']['scan_id'],)).fetchone()[0]
        attempted = Event()
        pids = {}
        def state_writer():
            with transaction(self.repo) as db:
                pids['writer'] = db.raw.info.backend_pid
                attempted.set()
                _scan_state(db, self.repo, job, context)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction(self.repo) as holder:
                lock_admission_pool(holder)
                future = pool.submit(state_writer)
                self.assertTrue(attempted.wait(5))
                self.wait_for_database_lock(pids['writer'])
                with self.repo.connection() as observer:
                    observer.execute("SET LOCAL lock_timeout='1000ms'")
                    self.assertIsNotNone(observer.execute('SELECT id FROM contest_workspaces WHERE id=? FOR UPDATE', (workspace,)).fetchone())
            future.result(timeout=10)
        self.assertEqual(scan_container(self.repo, job).outcome, 'container_complete')

    def test_actual_edition_request_waits_before_registering_proof(self):
        from test_ingestion_gazette import GazetteAssertions
        from test_ingestion_edition_acquisition import EditionAcquisitionAssertions
        from app.ingestion_edition_acquisition import request_edition_acquisition
        from app.ingestion_record_context import record_context
        from app.ingestion_storage import lock_admission_pool
        GazetteAssertions.prepare(self, [GazetteAssertions.act(self)])
        record = EditionAcquisitionAssertions.edition_record(self)
        job = self.job(record)
        context = record_context(self.repo, job)
        attempted = Event()
        pids = {}
        def edition_writer():
            attempted.set()
            return request_edition_acquisition(self.repo, job, context)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with transaction(self.repo) as holder:
                lock_admission_pool(holder)
                future = pool.submit(edition_writer)
                self.assertTrue(attempted.wait(5))
                deadline = time.monotonic() + 5
                found = False
                while time.monotonic() < deadline:
                    with self.repo.connection() as observer:
                        rows = observer.execute("SELECT pid FROM pg_stat_activity WHERE datname=current_database() AND wait_event_type='Lock' AND query LIKE ?", ('SELECT pg_advisory_xact_lock(74201946)%',)).fetchall()
                        found = any(row['pid'] != holder.raw.info.backend_pid for row in rows)
                    if found:
                        break
                    time.sleep(0.01)
                self.assertTrue(found, 'Actual edition acquisition did not wait at the admission pool')
                with self.repo.connection() as observer:
                    self.assertEqual(observer.execute('SELECT count(*) FROM ingestion_edition_requests').fetchone()[0], 0)
            self.assertEqual(future.result(timeout=10).outcome, 'edition_inventoried')

    def test_concurrent_identical_proof_input_advances_generation_once(self):
        from app.ingestion_proof_search import retain_proof_input
        self.prepare()
        record, = self.retain(self.record(document_url='https://cdn.example.net/shared.pdf'))
        admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
            before = proof_generation(db, grant['resource_key'])
        value = {'workspace': grant['workspace_id'], 'unit': grant['unit_key'], 'method': grant['method'],
                 'proof': json.loads(grant['payload']), 'interpretation_policy': 2}
        held, attempted, release = Event(), Event(), Event()
        pids = {}
        def writer(first):
            with transaction(self.repo) as db:
                pids[first] = db.raw.info.backend_pid
                if not first:
                    attempted.set()
                retain_proof_input(db, 'grant', grant['id'], grant['resource_key'], value)
                if first:
                    held.set()
                    if not release.wait(10):
                        raise AssertionError('Identical-writer barrier was not released')
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(writer, True)
            self.assertTrue(held.wait(5))
            second = pool.submit(writer, False)
            try:
                self.assertTrue(attempted.wait(5))
                self.assertNotEqual(pids[True], pids[False])
                self.wait_for_database_lock(pids[False])
            finally:
                release.set()
            first.result(timeout=10)
            second.result(timeout=10)
        with self.repo.connection() as db:
            self.assertEqual(proof_generation(db, grant['resource_key']), before + 1)

    def test_admission_pool_fences_reverse_resource_counter_order(self):
        from app.ingestion_proof_search import retain_proof_input
        from app.ingestion_storage import lock_admission_pool
        self.prepare()
        records = self.retain(self.record('one', notice='1/2026', document_url='https://cdn.example.net/one.pdf'),
                              self.record('two', notice='2/2026', document_url='https://cdn.example.net/two.pdf'))
        for record in records:
            admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            grants = [dict(row) for row in db.execute('SELECT * FROM ingestion_resource_grants ORDER BY resource_key').fetchall()]
        held, attempted, release = Event(), Event(), Event()
        pids = {}
        def writer(first):
            with transaction(self.repo) as db:
                pids[first] = db.raw.info.backend_pid
                if not first:
                    attempted.set()
                lock_admission_pool(db)
                for index, grant in enumerate(grants if first else list(reversed(grants))):
                    value = {'workspace': grant['workspace_id'], 'unit': grant['unit_key'], 'method': grant['method'],
                             'proof': json.loads(grant['payload']), 'interpretation_policy': 2 if first else 3}
                    retain_proof_input(db, 'grant', grant['id'], grant['resource_key'], value)
                    if first and index == 0:
                        held.set()
                        if not release.wait(10):
                            raise AssertionError('Reverse-resource barrier was not released')
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(writer, True)
            self.assertTrue(held.wait(5))
            second = pool.submit(writer, False)
            try:
                self.assertTrue(attempted.wait(5))
                self.assertNotEqual(pids[True], pids[False])
                self.wait_for_database_lock(pids[False])
            finally:
                release.set()
            first.result(timeout=10)
            second.result(timeout=10)
        with self.repo.connection() as db:
            self.assertEqual([proof_generation(db, grant['resource_key']) for grant in grants], [3, 3])

    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
