"""Replay current institutional native evidence without repeating unrelated downloads."""
import json
import os
import unittest
from unittest.mock import patch

import test_ingestion_native_requalification as retained
import test_ingestion_contracts as contracts
from app.ingestion_native_refresh import dispatch_native_requalifications
from app.ingestion_storage import encode
from app.ingestion_routes import set_route
from test_ingestion_gazette import edition_pdf


class NativeRefreshAssertions:
    setUp = retained.NativeRequalificationAssertions.setUp
    prepare = retained.NativeRequalificationAssertions.prepare
    record = retained.NativeRequalificationAssertions.record
    run_job = retained.NativeRequalificationAssertions.run_job
    archives = retained.NativeRequalificationAssertions.archives
    fixture = retained.NativeRequalificationAssertions.fixture
    native_pipeline = retained.NativeRequalificationAssertions.native_pipeline
    # Retention cases belong to their own module; this fixture runs only recovery cases.
    def seed(self, cached=True, positive=False):
        pdf = None if positive else edition_pdf([['EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A OUTRA INSTITUICAO, torna publica a realizacao de concurso publico.', 'Cargos efetivos.']])
        _, payload, context = self.native_pipeline(pdf)
        payload['lead_stage'] = 'pdf'
        payload['lead_pdf']['stage'] = 'fetched'
        payload['lead_pdf'].pop('identity', None)
        payload['native_identity_policy'] = 1
        payload.pop('native_identity_input', None)
        if not cached:
            payload['lead_pdf'].pop('native')
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_inspection_evidence SET state='incomplete',payload=? WHERE record_key=?",
                (encode(payload), context['record_key']))
            db.execute("UPDATE worker_jobs SET state='succeeded',lease_token=NULL,lease_until=NULL WHERE kind IN ('ingestion_admission','ingestion_inspection_cpu')")
        return payload, context

    def counts(self):
        with self.repo.connection() as db:
            return (db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0],
                    [json.loads(row[0]) for row in db.execute('SELECT budget FROM discovery_records ORDER BY source_id,record_key').fetchall()])

    def test_cached_policy_replay_is_global_and_does_not_launch_cpu_or_network(self):
        self.seed()
        before = self.counts()
        with patch('app.ingestion_lead_inspection.fetch', side_effect=AssertionError('No network')),\
             patch('subprocess.Popen', side_effect=AssertionError('No new native process')):
            jobs = dispatch_native_requalifications(self.repo)
            self.assertEqual(len(jobs), 1)
            self.assertEqual(dispatch_native_requalifications(self.repo), [])
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
            self.assertEqual(dispatch_native_requalifications(self.repo), [])
        self.assertEqual(self.counts(), before)
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertEqual(payload['native_identity_policy'], 2)
        self.assertEqual(payload['native_requalification']['state'], 'complete')
        self.assertEqual(payload['reason'], 'operative_employing_issuer_unconfirmed')

    def test_cached_supported_identity_advances_to_admission_without_cpu(self):
        self.seed(positive=True)
        before = self.counts()
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)
        with patch('subprocess.Popen', side_effect=AssertionError('No new native process')):
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.counts(), before)
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')

    def test_legacy_missing_output_uses_one_archived_native_turn(self):
        self.seed(cached=False)
        turns, budgets = self.counts()
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)
        with patch('app.ingestion_lead_inspection.fetch', side_effect=AssertionError('No network')):
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        after_turns, after_budgets = self.counts()
        self.assertEqual(after_turns, turns + 1)
        for old, new in zip(budgets, after_budgets):
            self.assertEqual(new['page_fetches'], old['page_fetches'])
            self.assertEqual(new['file_previews'], old['file_previews'])
        self.assertEqual(dispatch_native_requalifications(self.repo), [])

    def test_paused_route_blocks_and_dead_unchanged_input_never_revives(self):
        self.seed()
        route = 'source:' + self.source
        with self.repo.connection() as db:
            epoch = db.execute('SELECT epoch FROM ingestion_routes WHERE id=?', (route,)).fetchone()[0]
        epoch = set_route(self.repo, route, 'paused', epoch, {'test': 'paused'})
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        set_route(self.repo, route, 'v2', epoch, {'test': 'resume'})
        job = dispatch_native_requalifications(self.repo)[0]
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (job,))
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        with self.repo.connection() as db:
            row = db.execute('SELECT state,attempts,max_attempts FROM worker_jobs WHERE id=?', (job,)).fetchone()
        self.assertEqual(row['state'], 'dead')
        self.assertEqual(row['attempts'], row['max_attempts'])

    def test_missing_archive_restored_bytes_resume_once_without_resetting_budget(self):
        from collectors.archive import read_public_archive
        payload, _ = self.seed()
        document = payload['lead_pdf']['document']
        path, _ = read_public_archive(document['archive_key'], document['sha256'], 25 * 1024 * 1024)
        held = path.with_suffix('.held')
        before = self.counts()
        path.rename(held)
        try:
            self.assertEqual(dispatch_native_requalifications(self.repo), [])
            self.assertEqual(dispatch_native_requalifications(self.repo), [])
            with self.repo.connection() as db:
                diagnostic = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            self.assertEqual(diagnostic['reason'], 'native_preview_archive_unavailable')
            self.assertEqual(diagnostic['native_requalification']['availability'], 'missing')
        finally:
            held.rename(path)
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        self.assertEqual(self.counts(), before)

    def test_worker_missing_archive_is_explicit_and_restoration_is_new_episode(self):
        from collectors.archive import read_public_archive
        payload, _ = self.seed()
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)
        document = payload['lead_pdf']['document']
        path, _ = read_public_archive(document['archive_key'], document['sha256'], 25 * 1024 * 1024)
        held = path.with_suffix('.held')
        before = self.counts()
        path.rename(held)
        try:
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        finally:
            held.rename(path)
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        self.assertEqual(self.counts(), before)

    def test_changed_resolved_issuer_supersedes_claim_without_overwriting_evidence(self):
        from app.worker import process_job
        _, context = self.seed()
        dispatch_native_requalifications(self.repo)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        with self.repo.connection() as db:
            institution = context['publisher'].get('institution_id')
            if institution is not None:
                organization = db.execute('SELECT payload FROM ingestion_organizations WHERE id=?', (institution,)).fetchone()
                changed = json.loads(organization['payload'])
                changed['name'] = 'Different legal employer'
                db.execute('UPDATE ingestion_organizations SET payload=? WHERE id=?', (encode(changed), institution))
            else:
                entry = self.registry.get(self.source)
                entry['authority_review']['verified_institution'] = 'Different legal employer'
                db.execute('UPDATE registry_sources SET payload=? WHERE id=?', (encode(entry), self.source))
            previous = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0]
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0], previous)
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)

    def test_legacy_exhausted_cpu_budget_is_visible_and_never_reset(self):
        self.seed(cached=False)
        with self.repo.connection() as db:
            limits = json.loads(db.execute('SELECT payload FROM ingestion_inspection_policy WHERE id=1').fetchone()[0])
            row = db.execute("SELECT source_id,record_key,budget FROM discovery_records WHERE outcome='inspection_incomplete'").fetchone()
            budget = json.loads(row['budget'])
            budget['active_seconds'] = limits['active_seconds']
            db.execute('UPDATE discovery_records SET budget=? WHERE source_id=? AND record_key=?', (encode(budget), row['source_id'], row['record_key']))
        dispatch_native_requalifications(self.repo)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            after = json.loads(db.execute('SELECT budget FROM discovery_records WHERE source_id=? AND record_key=?', (row['source_id'], row['record_key'])).fetchone()[0])
        self.assertEqual(payload['native_requalification']['state'], 'gap')
        self.assertEqual(payload['reason'], 'inspection_budget_exhausted')
        self.assertEqual(after, budget)
        self.assertEqual(dispatch_native_requalifications(self.repo), [])


    def test_expired_worker_cannot_retain_cached_reinterpretation(self):
        from app.worker import process_job
        self.seed()
        dispatch_native_requalifications(self.repo)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        with self.repo.connection() as db:
            previous = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0]
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (job['id'],))
        self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'lease_lost')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0], previous)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)


    def test_actual_dispatcher_requalifies_after_all_collection_selections_removed(self):
        from app.collection import configured_targets
        from app.dispatcher import dispatch
        self.seed()
        self.repo.set_collection_sources(self.owner, [])
        self.assertEqual(configured_targets(self.repo), [])
        dispatch(self.repo)
        with self.repo.connection() as db:
            jobs = db.execute("SELECT id FROM worker_jobs WHERE job_key LIKE ? AND state='queued'", ('native-policy:%',)).fetchall()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')


    def test_postclaim_original_listing_archive_disappearance_is_a_recoverable_gap(self):
        from collectors.archive import read_public_archive
        _, context = self.seed()
        receipt = context['record']['listing_evidence']
        path, _ = read_public_archive(receipt['archive_key'], receipt['sha256'], 25 * 1024 * 1024)
        dispatch_native_requalifications(self.repo)
        held = path.with_suffix('.held')
        before = self.counts()
        path.rename(held)
        try:
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        finally:
            held.rename(path)
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        self.assertEqual(self.counts(), before)


    def test_corrupted_supervisor_receipt_never_becomes_a_replay_job(self):
        payload, _ = self.seed()
        before = self.counts()
        with self.repo.connection() as db:
            turn = payload['lead_pdf']['native']['turn_id']
            receipt = json.loads(db.execute('SELECT process_receipt FROM processing_turns WHERE id=?', (turn,)).fetchone()[0])
            receipt['output_sha256'] = '0' * 64
            db.execute('UPDATE processing_turns SET process_receipt=? WHERE id=?', (encode(receipt), turn))
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
        self.assertEqual(current['reason'], 'native_preview_context_changed')
        self.assertEqual(self.counts(), before)

    def issuer_commit_race(self, positive):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from threading import Event, current_thread
        from app.worker import process_job
        if not hasattr(self.repo, 'database_url'):
            self.skipTest('Concurrent issuer commit requires PostgreSQL read-committed isolation')
        self.seed(positive=positive)
        # The isolated authority already explicitly names this employer. Bind
        # the same approved name to an organization row so its independent update can race.
        entry = self.registry.get(self.source)
        entry['institution_id'] = 'native-race-organization'
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_organizations VALUES (?,?)', (entry['institution_id'], encode({'name': 'CEFET-MG'})))
            db.execute('UPDATE registry_sources SET payload=? WHERE id=?', (encode(entry), self.source))
        dispatch_native_requalifications(self.repo)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        reached, release = Event(), Event()
        original = self.repo.connection
        reads = {'count': 0}

        class IssuerConnection:
            def __init__(self, db):
                self.db = db
            def __getattr__(self, name):
                return getattr(self.db, name)
            def execute(self, query, parameters=()):
                if current_thread().name.startswith('issuer-commit') and query.startswith('SELECT payload FROM ingestion_organizations WHERE id='):
                    reads['count'] += 1
                    # Claim validation and parsing precede the final interpretation write.
                    if reads['count'] == 3:
                        reached.set()
                        if not release.wait(10):
                            raise TimeoutError('Issuer commit was not released')
                return self.db.execute(query, parameters)

        @contextmanager
        def connections():
            with original() as db:
                yield IssuerConnection(db)

        with original() as db:
            previous = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0]
        with patch.object(self.repo, 'connection', connections), ThreadPoolExecutor(thread_name_prefix='issuer-commit') as pool:
            future = pool.submit(process_job, self.repo, self.queue, job, self.snapshot)
            try:
                self.assertTrue(reached.wait(10), 'Final native interpretation did not reach its issuer read')
                with original() as db:
                    db.execute('UPDATE ingestion_organizations SET payload=? WHERE id=?',
                        (encode({'name': 'Changed legal employer'}), entry['institution_id']))
            finally:
                release.set()
            self.assertEqual(future.result(timeout=15), 'superseded')
        with original() as db:
            self.assertEqual(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0], previous)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)

    def test_changed_issuer_before_success_commit_rejects_old_interpretation(self):
        self.issuer_commit_race(True)

    def test_changed_issuer_before_failure_commit_rejects_old_interpretation(self):
        self.issuer_commit_race(False)


    def test_changed_manual_issuer_between_parse_and_commit_is_not_stamped_as_old_input(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from threading import Event, current_thread
        from app.worker import process_job
        if not hasattr(self.repo, 'database_url'):
            self.skipTest('Concurrent manual issuer commit requires PostgreSQL')
        self.seed(positive=True)
        dispatch_native_requalifications(self.repo)
        job = self.queue.claim(['ingestion_inspection_cpu'])
        reached, release = Event(), Event()
        original = self.repo.connection
        reads = {'count': 0}
        class AuthorityConnection:
            def __init__(self, db):
                self.db = db
            def __getattr__(self, name):
                return getattr(self.db, name)
            def execute(self, query, parameters=()):
                if current_thread().name.startswith('manual-issuer') and query.startswith('SELECT payload,authority_status,revision FROM registry_sources WHERE id='):
                    reads['count'] += 1
                    if reads['count'] == 9:
                        reached.set()
                        if not release.wait(10):
                            raise TimeoutError('Manual issuer update was not released')
                return self.db.execute(query, parameters)
        @contextmanager
        def connections():
            with original() as db:
                yield AuthorityConnection(db)
        with original() as db:
            previous = db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0]
        with patch.object(self.repo, 'connection', connections), ThreadPoolExecutor(thread_name_prefix='manual-issuer') as pool:
            future = pool.submit(process_job, self.repo, self.queue, job, self.snapshot)
            try:
                self.assertTrue(reached.wait(10), 'Final commit never reached its first authority read')
                entry = self.registry.get(self.source)
                entry['authority_review']['verified_institution'] = 'Changed approved employer'
                with original() as db:
                    db.execute('UPDATE registry_sources SET payload=? WHERE id=?', (encode(entry), self.source))
            finally:
                release.set()
            self.assertEqual(future.result(timeout=15), 'superseded')
        with original() as db:
            self.assertEqual(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0], previous)


    def test_malformed_retained_candidates_are_gaps_and_do_not_strand_healthy_source(self):
        payload, context = self.seed()
        markers = {'episode_string': {'archive_episode': 'bad'}, 'episode_negative': {'archive_episode': -1},
            'episode_bool': {'archive_episode': True}, 'policy_bool': {'policy': True},
            'input_number': {'input': 123}, 'dispatch_list': {'dispatch_input': []},
            'job_number': {'job_key': 123}, 'job_oversized': {'job_key': 'x' * 241},
            'mode_list': {'mode': []}, 'state_dict': {'state': {}},
            'availability_bool': {'availability': False}, 'reason_list': {'reason': []},
            'dependency_bool': {'dependency_episode': True}, 'head_list': {'head_input': []}}
        variants = ('document', 'encoding', 'selector', 'repair_marker', 'native_null', 'turn_empty') + tuple(markers)
        with self.repo.connection() as db:
            original = dict(db.execute('SELECT * FROM discovery_records WHERE source_id=? AND record_key=?',
                (self.source, context['record_key'])).fetchone())
            for number, broken_field in enumerate(variants):
                key = '000-invalid-native-' + str(number)
                row = {**original, 'record_key': key}
                columns = list(row)
                db.execute('INSERT INTO discovery_records (' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                    tuple(row[name] for name in columns))
                malformed = json.loads(encode(payload))
                if broken_field == 'document':
                    malformed['lead_pdf']['document'] = []
                elif broken_field == 'encoding':
                    malformed['encoding_evidence'] = []
                elif broken_field == 'selector':
                    malformed['selector'] = {'html_tag': 'script'}
                elif broken_field == 'repair_marker':
                    malformed['native_requalification'] = []
                elif broken_field == 'native_null':
                    malformed['lead_pdf']['native'] = None
                elif broken_field == 'turn_empty':
                    malformed['lead_pdf']['native']['turn_id'] = ''
                else:
                    malformed['native_requalification'] = markers[broken_field]
                db.execute("INSERT INTO ingestion_inspection_evidence VALUES (?,?,1,'incomplete',?,0)",
                    (self.source, key, encode(malformed)))
        self.assertEqual(len(dispatch_native_requalifications(self.repo)), 1)
        with self.repo.connection() as db:
            malformed = db.execute('SELECT payload FROM ingestion_inspection_evidence WHERE record_key LIKE ? ORDER BY record_key',
                ('000-invalid-native-%',)).fetchall()
        self.assertEqual([json.loads(row[0])['reason'] for row in malformed], ['native_preview_retained_input_invalid'] * len(variants))
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')


    def test_malformed_archive_episode_cannot_escape_into_claim_arithmetic(self):
        payload, context = self.seed()
        payload['native_requalification'] = {'archive_episode': 'bad'}
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE record_key=?', (encode(payload), context['record_key']))
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertEqual(current['reason'], 'native_preview_retained_input_invalid')


    def test_cancelled_native_job_resumes_after_exact_menu_membership_returns(self):
        self.seed()
        before = self.counts()
        initial = dispatch_native_requalifications(self.repo)[0]
        retained.menus.MenuHeadSqliteTest.refresh(self, b'<main>Publisher observed maintenance</main>')
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'superseded')
        with self.repo.connection() as db:
            cancelled = dict(db.execute('SELECT state,last_error FROM worker_jobs WHERE id=?', (initial,)).fetchone())
        self.assertEqual(cancelled['state'], 'cancelled')
        self.assertEqual(cancelled['last_error'], 'Institutional menu leaf is absent or changed in the current root')
        artifact, pages = self.archives()
        retained.menus.MenuHeadSqliteTest.refresh(self, pages[artifact['requests'][0]['requested_url']])
        repaired = dispatch_native_requalifications(self.repo)
        self.assertEqual(len(repaired), 1)
        self.assertNotEqual(repaired[0], initial)
        with patch('subprocess.Popen', side_effect=AssertionError('No repeated native process')):
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        self.assertEqual(self.counts(), before)


    def test_explicit_user_cancel_is_not_retried_after_source_head_restoration(self):
        self.seed()
        before = self.counts()
        initial = dispatch_native_requalifications(self.repo)[0]
        job = self.queue.claim(['ingestion_inspection_cpu'])
        self.queue.cancel(job, 'user_disabled')
        retained.menus.MenuHeadSqliteTest.refresh(self, b'<main>Publisher observed maintenance</main>')
        artifact, pages = self.archives()
        retained.menus.MenuHeadSqliteTest.refresh(self, pages[artifact['requests'][0]['requested_url']])
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        with self.repo.connection() as db:
            row = db.execute('SELECT state,last_error FROM worker_jobs WHERE id=?', (initial,)).fetchone()
        self.assertEqual((row['state'], row['last_error']), ('cancelled', 'user_disabled'))
        self.assertEqual(self.counts(), before)

    def test_dead_native_job_is_not_retried_after_source_head_restoration(self):
        self.seed()
        before = self.counts()
        initial = dispatch_native_requalifications(self.repo)[0]
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (initial,))
        retained.menus.MenuHeadSqliteTest.refresh(self, b'<main>Publisher observed maintenance</main>')
        artifact, pages = self.archives()
        retained.menus.MenuHeadSqliteTest.refresh(self, pages[artifact['requests'][0]['requested_url']])
        self.assertEqual(dispatch_native_requalifications(self.repo), [])
        with self.repo.connection() as db:
            row = db.execute('SELECT state,attempts,max_attempts FROM worker_jobs WHERE id=?', (initial,)).fetchone()
        self.assertEqual(row['state'], 'dead')
        self.assertEqual(row['attempts'], row['max_attempts'])
        self.assertEqual(self.counts(), before)



class NativeRefreshSqliteTest(NativeRefreshAssertions, unittest.TestCase):
    repository = staticmethod(retained.NativeRequalificationSqliteTest.repository)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class NativeRefreshPostgresTest(NativeRefreshAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
