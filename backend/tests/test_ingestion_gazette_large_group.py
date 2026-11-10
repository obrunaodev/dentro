import json
import os
import unittest
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_gazette import register_edition
from app.ingestion_gazette_replay import advance_replay, start_eligible_replay
from app.ingestion_record_context import evidence_context
from app.ingestion_routes import RouteChanged, set_route
from test_ingestion_gazette_replay import GazetteReplayAssertions
import test_ingestion_contracts as contracts


class LargeGroupAssertions:
    prepare = GazetteReplayAssertions.prepare
    run_turn = GazetteReplayAssertions.run_turn
    act = GazetteReplayAssertions.act
    process_page = GazetteReplayAssertions.process_page

    def test_reindex_preserves_unresolved_non_candidate_act_versions(self):
        from app.ingestion_gazette import _retain_act
        from app.ingestion_storage import transaction
        self.prepare([self.act()])
        self.run_turn()
        with transaction(self.repo) as db:
            index = dict(db.execute('SELECT * FROM gazette_indexing WHERE id=?', (self.index,)).fetchone())
            row = db.execute('SELECT unit_key,payload FROM gazette_index_acts WHERE index_id=?', (self.index,)).fetchone()
            old = json.loads(row['payload'])
            old.update(boundary_confirmed=False, has_concurso=False, candidate_evidence=None,
                       reason='unresolved_before_replay')
            db.execute("UPDATE gazette_index_acts SET state='unresolved',payload=? WHERE index_id=? AND unit_key=?",
                       (json.dumps(old), self.index, row['unit_key']))
            edition = json.loads(index['payload'])
            edition['generation'] = old['index_generation'] + 1
            changed = {**old, 'reason': 'unresolved_after_replay'}
            self.assertIsNone(_retain_act(db, index, edition, changed, None))
            versions = [json.loads(item['payload']) for item in db.execute(
                'SELECT payload FROM gazette_index_act_versions WHERE index_id=? AND unit_key=?',
                (self.index, row['unit_key'])).fetchall()]
            self.assertIn('unresolved_before_replay', [item.get('reason') for item in versions])
            self.assertIn('unresolved_after_replay', [item.get('reason') for item in versions])

    def prepare_large_group(self):
        self.prepare([self.act(), []])
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publisher'})
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            record = dict(db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone())
        self.peers = []
        for number in range(32):
            peer = register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1,
                                    'fixture:large:' + str(number))
            self.peers.append(peer)
            with self.repo.connection() as db:
                row = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (peer,)).fetchone()
                payload = json.loads(row['payload'])
                payload['cursor'] = None
                db.execute("UPDATE gazette_indexing SET state='complete',payload=? WHERE id=?", (json.dumps(payload), peer))
                if number == 0:
                    # An unadvanced partition has an independently matching
                    # old act; the scope fence must prevent it authorizing the
                    # record until that partition is staged.
                    db.execute('''INSERT INTO gazette_index_acts(index_id,unit_key,state,payload)
                        SELECT ?,unit_key,state,payload FROM gazette_index_acts WHERE index_id=?''', (peer, self.index))
        self.process_page(self.queue.claim(['ingestion_layout'], lease_seconds=150),
                          'This recovered official page has enough readable text for validation.')
        return record

    def test_large_group_fences_before_staging_and_resumes_in_bounded_turns(self):
        record = self.prepare_large_group()
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        with self.assertRaises(RouteChanged):
            evidence_context(self.repo, self.source, record['record_key'], record['revision'])
        with self.repo.connection() as db:
            rows = db.execute('''SELECT peer.payload FROM gazette_index_acts act JOIN gazette_indexing peer ON peer.id=act.index_id
                WHERE act.index_id<>?''', (self.index,)).fetchall()
            self.assertTrue(any(json.loads(row['payload'])['generation'] == 1 for row in rows))
            before = db.execute("SELECT COUNT(*) FROM gazette_replay_group_members WHERE index_id=?", (self.index,)).fetchone()[0]
        advance_replay(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            after = db.execute("SELECT COUNT(*) FROM gazette_replay_group_members WHERE index_id=?", (self.index,)).fetchone()[0]
            self.assertGreater(after, before)
            self.assertLessEqual(after - before, 4)
        for _ in range(12):
            advance_replay(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_replay_group_members WHERE index_id=?", (self.index,)).fetchone()[0], 32)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_indexing').fetchone()[0], 33)
            self.assertTrue(all(json.loads(row['payload'])['generation'] == 2
                                for row in db.execute('SELECT payload FROM gazette_indexing').fetchall()))
        from app.ingestion_projection import dispatch_workspace_projections, project_workspace
        from app.ingestion_gazette_group import release_group
        dispatch_workspace_projections(self.repo, {self.source})
        job = self.queue.claim(['ingestion_project'])
        self.assertIsNotNone(job)
        project_workspace(self.repo, job)
        self.assertTrue(advance_replay(self.repo, self.index, limit=4))
        for _ in range(10):
            release_group(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT phase FROM gazette_replay_groups WHERE index_id=?', (self.index,)).fetchone()[0], 'complete')
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_indexing WHERE state='ready'").fetchone()[0], 33)

    def test_unfinished_compatible_peer_restarts_from_validated_shared_pages(self):
        self.prepare_large_group()
        with self.repo.connection() as db:
            db.execute("UPDATE gazette_indexing SET state='ready' WHERE id=?", (self.peers[0],))
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        for _ in range(12):
            advance_replay(self.repo, self.index, limit=4)
        from app.ingestion_projection import dispatch_workspace_projections, project_workspace
        from app.ingestion_gazette_group import release_group
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']))
        self.assertTrue(advance_replay(self.repo, self.index, limit=4))
        for _ in range(10):
            release_group(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()
            self.assertEqual((row['state'], json.loads(row['payload'])['generation']), ('ready', 2))
            self.assertEqual(json.loads(row['payload'])['cursor'], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_indexing WHERE state='ready'").fetchone()[0], 33)

    def test_failed_peer_batch_rolls_back_cursor_and_prior_peers(self):
        self.prepare_large_group()
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        with self.repo.connection() as db:
            peers = db.execute('SELECT id,payload FROM gazette_indexing WHERE id<>? ORDER BY id LIMIT 2', (self.index,)).fetchall()
            broken = json.loads(peers[1]['payload'])
            del broken['generation']
            db.execute('UPDATE gazette_indexing SET payload=? WHERE id=?', (json.dumps(broken), peers[1]['id']))
        with self.assertRaises(KeyError):
            advance_replay(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_group_members WHERE index_id=?', (self.index,)).fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT cursor FROM gazette_replay_groups WHERE index_id=?', (self.index,)).fetchone()[0], '')
            self.assertEqual(json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (peers[0]['id'],)).fetchone()[0])['generation'], 1)
            db.execute('UPDATE gazette_indexing SET payload=? WHERE id=?', (peers[1]['payload'], peers[1]['id']))
        advance_replay(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_group_members WHERE index_id=?', (self.index,)).fetchone()[0], 4)

    def test_incompatible_peer_retains_cursor_until_its_own_requalification(self):
        self.prepare_large_group()
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()
            payload = json.loads(row['payload'])
            payload.update(cursor=2, edition_date='2026-11-02')
            db.execute("UPDATE gazette_indexing SET state='ready',payload=? WHERE id=?", (json.dumps(payload), self.peers[0]))
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        for _ in range(12):
            advance_replay(self.repo, self.index, limit=4)
        from app.ingestion_projection import dispatch_workspace_projections, project_workspace
        from app.ingestion_gazette_group import release_group
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']))
        self.assertTrue(advance_replay(self.repo, self.index, limit=4))
        for _ in range(10):
            release_group(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()
            saved = json.loads(row['payload'])
            self.assertEqual((row['state'], saved['generation'], saved['cursor']), ('partial', 2, 2))
            self.assertEqual(saved['waiting_reason'], 'gazette_replay_peer_not_ready')
        self.assertEqual(self.run_turn()[1], 'complete')
        from app.ingestion_gazette_repair_dispatch import dispatch_gazette_repairs
        with self.repo.connection() as db:
            channel = db.execute('SELECT channel_id FROM ingestion_channel_aliases WHERE source_id=?', (self.source,)).fetchone()[0]
            db.execute("UPDATE ingestion_reader_states SET state='broken' WHERE channel_id=?", (channel,))
        # An unready reader is a visible wait, not a scheduler crash.
        dispatch_gazette_repairs(self.repo, {self.source}, limit=100)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()[0], 'partial')
            db.execute("UPDATE ingestion_reader_states SET state='enumeration_ready' WHERE channel_id=?", (channel,))
        from pathlib import Path
        archive = Path(os.environ['DENTRO_SOURCE_ARCHIVE']) / self.record['listing_evidence']['archive_key']
        hidden = archive.with_name(archive.name + '.fixture-missing')
        archive.rename(hidden)
        try:
            dispatch_gazette_repairs(self.repo, {self.source}, limit=100)
            with self.repo.connection() as db:
                payload = json.loads(db.execute('SELECT payload FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()[0])
                self.assertEqual(payload['requalification_error'], 'source_archive_unavailable')
        finally:
            hidden.rename(archive)
        # Invalid retained evidence must leave the peer waiting.
        import hashlib
        from collectors.sources import archive_response
        with self.repo.connection() as db:
            original = db.execute('SELECT payload FROM discovery_records WHERE source_id=? AND record_key=?',
                                  (self.source, self.record['record_key'])).fetchone()[0]
        for corruption in ('changed_record', 'malformed_locator', 'changed_listing', 'malformed_listing'):
            broken = json.loads(original)
            if corruption == 'changed_record':
                broken['title'] = 'Changed after archival'
            elif corruption == 'malformed_locator':
                broken['listing_evidence']['archive_key'] = '../invalid'
            else:
                body = b'{"items": [], "end": true}' if corruption == 'changed_listing' else b'{invalid json'
                digest = hashlib.sha256(body).hexdigest()
                broken['listing_evidence'].update(sha256=digest, archive_key=archive_response('gazette_listing', body, digest))
            with self.repo.connection() as db:
                db.execute('UPDATE discovery_records SET payload=? WHERE source_id=? AND record_key=?',
                           (json.dumps(broken), self.source, self.record['record_key']))
            dispatch_gazette_repairs(self.repo, {self.source}, limit=100)
            with self.repo.connection() as db:
                row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()
                saved = json.loads(row['payload'])
                self.assertEqual((row['state'], saved['generation'], saved['cursor']), ('partial', 2, 2))
                self.assertEqual(saved['requalification_error'], 'reader_or_listing_unavailable')
                db.execute('UPDATE discovery_records SET payload=? WHERE source_id=? AND record_key=?',
                           (original, self.source, self.record['record_key']))
        with self.repo.connection() as db:
            db.execute("UPDATE gazette_indexing SET partition_key='' WHERE id=?", (self.peers[0],))
        from app.ingestion_gazette_repair_dispatch import _requalify_group_peer
        with self.assertRaisesRegex(ValueError, 'Invalid ingestion identifier'):
            _requalify_group_peer(self.repo, self.peers[0])
        with self.repo.connection() as db:
            db.execute('UPDATE gazette_indexing SET partition_key=? WHERE id=?', ('fixture:large:0', self.peers[0]))
            db.execute('CREATE TABLE fixture_requalification_gate (blocked INTEGER NOT NULL)')
            db.execute('INSERT INTO fixture_requalification_gate VALUES (1)')
            if hasattr(db, 'raw'):
                db.execute('''CREATE FUNCTION fixture_requalification_failure() RETURNS trigger LANGUAGE plpgsql AS $$
                    BEGIN IF EXISTS (SELECT 1 FROM fixture_requalification_gate WHERE blocked=1) THEN
                        RAISE EXCEPTION 'fixture requalification job failure'; END IF; RETURN NEW; END $$''')
                db.execute('''CREATE TRIGGER fixture_requalification_failure BEFORE INSERT ON worker_jobs
                    FOR EACH ROW EXECUTE FUNCTION fixture_requalification_failure()''')
            else:
                db.execute('''CREATE TRIGGER fixture_requalification_failure BEFORE INSERT ON worker_jobs
                    WHEN EXISTS (SELECT 1 FROM fixture_requalification_gate WHERE blocked=1)
                    BEGIN SELECT RAISE(ABORT,'fixture requalification job failure'); END''')
        with self.assertRaises(Exception):
            _requalify_group_peer(self.repo, self.peers[0])
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()
            self.assertEqual((row['state'], json.loads(row['payload'])['generation']), ('partial', 2))
            db.execute('UPDATE fixture_requalification_gate SET blocked=0')
        # The normal scheduler rechecks this peer; no operator supplies its URL.
        for _ in range(3):
            dispatch_gazette_repairs(self.repo, {self.source}, limit=100)
        with self.repo.connection() as db:
            row = db.execute('SELECT state,payload FROM gazette_indexing WHERE id=?', (self.peers[0],)).fetchone()
            current = json.loads(row['payload'])
            self.assertEqual((row['state'], current['generation'], current['cursor']), ('ready', 3, 1))
            self.assertIsNotNone(db.execute('SELECT 1 FROM gazette_index_contexts WHERE index_id=? AND generation=1',
                                            (self.peers[0],)).fetchone())

    def test_revocation_between_retraction_and_peer_release_never_starts_stale_work(self):
        from app.ingestion_gazette_group import release_group
        from app.ingestion_projection import dispatch_workspace_projections, project_workspace
        from app.source_registry import SourceRegistry
        self.prepare_large_group()
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        for _ in range(12):
            advance_replay(self.repo, self.index, limit=4)
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']))
        self.assertTrue(advance_replay(self.repo, self.index, limit=4))
        entry = SourceRegistry(self.repo).get(self.source)
        entry['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'fixture authority revocation')
        with self.assertRaises(RouteChanged):
            release_group(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_indexing WHERE id<>? AND state='ready'", (self.index,)).fetchone()[0], 0)
        entry = SourceRegistry(self.repo).get(self.source)
        entry['authority_status'] = 'approved'
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'fixture authority reapproval')
        release_group(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_indexing WHERE id<>? AND state='ready'", (self.index,)).fetchone()[0], 4)

    def test_owner_refresh_waits_until_all_fenced_peers_are_released(self):
        from app.ingestion_gazette_group import release_group
        from app.ingestion_projection import dispatch_workspace_projections, project_workspace
        from app.ingestion_storage import IngestionContention
        self.prepare_large_group()
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        for _ in range(12):
            advance_replay(self.repo, self.index, limit=4)
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']))
        self.assertTrue(advance_replay(self.repo, self.index, limit=4))
        with self.assertRaises(IngestionContention):
            register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1, 'history:fixture')
        for _ in range(10):
            release_group(self.repo, self.index, limit=4)
        self.assertEqual(register_edition(self.repo, self.source, self.record['record_key'], self.resource, 1,
                                          'history:fixture'), self.index)

    def test_paused_group_cannot_starve_other_group_releases(self):
        from app.ingestion_gazette_replay import advance_pending_replays
        from app.ingestion_projection import dispatch_workspace_projections, project_workspace
        self.prepare_large_group()
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        for _ in range(12):
            advance_replay(self.repo, self.index, limit=4)
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']))
        self.assertTrue(advance_replay(self.repo, self.index, limit=4))
        set_route(self.repo, 'source:paused-fixture', 'paused', 0, {'reason': 'fixture paused'})
        with self.repo.connection() as db:
            db.execute('''INSERT INTO gazette_indexing(id,resource_key,raw_revision,policy_version,partition_key,payload,state)
                SELECT ?,resource_key,raw_revision,policy_version,?,payload,'partial' FROM gazette_indexing WHERE id=?''',
                ('!paused', 'paused:fixture', self.index))
            db.execute("INSERT INTO gazette_replay_events VALUES (?,?,1,1,'{}',1,1,'','complete',1,0)",
                       ('!paused', 'paused-fixture'))
            db.execute("INSERT INTO gazette_replay_groups VALUES (?,'releasing','',0)", ('!paused',))
        advance_pending_replays(self.repo, limit=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_indexing WHERE id<>? AND id<>? AND state='ready'",
                                        (self.index, '!paused')).fetchone()[0], 0)
        advance_pending_replays(self.repo, limit=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM gazette_indexing WHERE id<>? AND id<>? AND state='ready'",
                                        (self.index, '!paused')).fetchone()[0], 32)

    def test_edition_handoffs_wait_for_group_and_resume_without_losing_work(self):
        from app.ingestion_gazette_group import release_group
        from app.ingestion_projection import dispatch_workspace_projections, project_workspace
        from app.ingestion_resource_handoffs import request_handoff
        from app.ingestion_storage import transaction
        from app.ingestion_routes import capture_routes
        from app.worker import process_job
        from test_ingestion_admission import AdmissionAssertions
        self.prepare_large_group()
        admission = AdmissionAssertions.job(self, self.record)
        self.assertEqual(process_job(self.repo, self.queue, admission, '/unused/catalog.json'), 'edition_inventoried')
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['shared-resources', 'source:' + self.source], 'v2')
            request_handoff(db, self.repo, self.resource, 1, {'source_id': self.source, '_ingestion_fence': fence})
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        jobs = []
        for kind in ('ingestion_materialize', 'ingestion_edition_ready'):
            job = self.queue.claim([kind])
            self.assertIsNotNone(job)
            self.assertEqual(process_job(self.repo, self.queue, job, '/unused/catalog.json'), 'deferred')
            jobs.append(job['id'])
        with self.repo.connection() as db:
            for key in jobs:
                row = db.execute('SELECT state,attempts FROM worker_jobs WHERE id=?', (key,)).fetchone()
                self.assertEqual((row['state'], row['attempts']), ('queued', 0))
            self.assertEqual(db.execute('SELECT applied_raw FROM ingestion_edition_requests').fetchone()[0], 0)
        for _ in range(12):
            advance_replay(self.repo, self.index, limit=4)
        dispatch_workspace_projections(self.repo, {self.source})
        project_workspace(self.repo, self.queue.claim(['ingestion_project']))
        self.assertTrue(advance_replay(self.repo, self.index, limit=4))
        for _ in range(10):
            release_group(self.repo, self.index, limit=4)
        self.assertEqual(self.run_turn()[1], 'complete')
        with self.repo.connection() as db:
            for key in jobs:
                db.execute('UPDATE worker_jobs SET available_at=0 WHERE id=?', (key,))
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_materialize']), '/unused/catalog.json'), 'materialized')
        self.assertEqual(process_job(self.repo, self.queue, self.queue.claim(['ingestion_edition_ready']), '/unused/catalog.json'), 'edition_ready')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT applied_raw FROM ingestion_edition_requests').fetchone()[0], 1)

class LargeGroupSQLite(LargeGroupAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def setUp(self):
        contracts.IngestionContractsTest.setUp(self)
        setting = patch.dict(os.environ, {'DENTRO_INCREMENTAL_CATALOG': '1'})
        setting.start()
        self.addCleanup(setting.stop)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class LargeGroupPostgres(LargeGroupSQLite):
    repository = contracts.IngestionPostgresTest.repository

    def test_start_scope_contention_defers_without_invalidating_old_evidence(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.ingestion_gazette_proof_scope import lock_replay_scope
        from app.ingestion_storage import IngestionContention, transaction
        record = self.prepare_large_group()
        held, release = Event(), Event()

        def hold_proof():
            with transaction(self.repo) as db:
                lock_replay_scope(db, self.source, self.resource, 1, shared=True)
                db.execute('SELECT id FROM gazette_indexing WHERE id=? FOR SHARE', (self.peers[0],)).fetchone()
                held.set()
                if not release.wait(8):
                    raise AssertionError('Proof lock holder did not receive release')

        with ThreadPoolExecutor(max_workers=1) as pool:
            holder = pool.submit(hold_proof)
            self.assertTrue(held.wait(8))
            try:
                with self.assertRaises(IngestionContention):
                    start_eligible_replay(self.repo, self.index)
                with self.repo.connection() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_events').fetchone()[0], 0)
                self.assertIsNotNone(evidence_context(self.repo, self.source, record['record_key'], record['revision']))
            finally:
                release.set()
            holder.result(timeout=8)
        self.assertTrue(start_eligible_replay(self.repo, self.index))

    def test_replay_defers_pool_contention_and_resumes_without_losing_event(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app.ingestion_gazette_replay import advance_pending_replays
        from app.ingestion_storage import IngestionContention, lock_admission_pool, transaction
        self.prepare_large_group()
        self.assertTrue(start_eligible_replay(self.repo, self.index))
        held, release = Event(), Event()

        def hold_pool():
            with transaction(self.repo) as db:
                lock_admission_pool(db)
                held.set()
                if not release.wait(8):
                    raise AssertionError('Pool lock holder did not receive release')

        with ThreadPoolExecutor(max_workers=1) as pool:
            holder = pool.submit(hold_pool)
            self.assertTrue(held.wait(8))
            try:
                with self.assertRaises(IngestionContention):
                    advance_replay(self.repo, self.index, limit=4)
                self.assertEqual(advance_pending_replays(self.repo, limit=4), [])
                with self.repo.connection() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_group_members WHERE index_id=?', (self.index,)).fetchone()[0], 0)
            finally:
                release.set()
            holder.result(timeout=8)
        advance_replay(self.repo, self.index, limit=4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM gazette_replay_group_members WHERE index_id=?', (self.index,)).fetchone()[0], 4)
