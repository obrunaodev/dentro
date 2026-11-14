"""Cached hierarchy retractions must finish even after account selections change."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.collection import configured_targets
from app.dispatcher import dispatch
from app.ingestion_hierarchy_invalidation import dispatch_hierarchy_invalidations, hierarchy_publication_pending
from app.ingestion_listing import request_listing
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_routes import set_route
from app.ingestion_storage import encode
from app.worker import process_job
from app.ingestion_permissions import _current_grant
import test_ingestion_lead_inspection as lead
import test_ingestion_contracts as contracts
from test_ingestion_institution_hierarchy import ROOT, page


class HierarchyGlobalProjectionTest(unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))
    setUp = lead.LeadInspectionAssertions.setUp
    prepare = lead.LeadInspectionAssertions.prepare
    record = lead.LeadInspectionAssertions.record
    run_job = lead.LeadInspectionAssertions.run_job
    select = lead.LeadInspectionAssertions.select
    hierarchy_fixture = lead.LeadInspectionAssertions.hierarchy_fixture
    drain_listing = lead.LeadInspectionAssertions.drain_listing
    pending_lead = lead.LeadInspectionAssertions.pending_lead

    def active_workspace(self):
        target, _ = self.pending_lead()
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        for kind in ('ingestion_reconcile', 'ingestion_facts'):
            for _ in range(8):
                job = self.queue.claim([kind])
                if job is None:
                    break
                self.assertIn(process_job(self.repo, self.queue, job, self.snapshot),
                              ('succeeded', 'checkpointed', 'facts_complete', 'facts_continued'))
            else:
                self.fail('Native fact processing exceeded fixture bound')
        dispatch_hierarchy_invalidations(self.repo)
        dispatch_workspace_projections(self.repo, {target['id']})
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
        self.assertEqual(workspace['catalog_decision']['inclusion'], 'active')
        return target

    def test_actual_dispatcher_finishes_required_projection_after_selection_is_removed(self):
        target = self.active_workspace()
        with self.repo.connection() as db:
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0]
        self.repo.set_collection_sources(self.owner, [])
        self.assertEqual(configured_targets(self.repo), [])
        self.lead_pages[ROOT] = page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
        request_listing(self.repo, target['id'], target,
                        refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        with patch('collectors.sources.fetch', side_effect=self.lead_listing_fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        dispatch(self.repo)
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0], generation + 1)
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        with self.repo.connection() as db:
            self.assertFalse(hierarchy_publication_pending(db))
            current = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
        self.assertNotEqual(current['catalog_decision']['inclusion'], 'active')

    def test_global_required_lane_is_bounded_rotating_and_respects_paused_owner(self):
        target = self.active_workspace()
        with self.repo.connection() as db:
            original = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            epoch = db.execute('SELECT epoch FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone()[0]
            # Queue-only fanout uses copies of a genuinely admitted identity; it
            # does not claim that 101 distinct concursos were independently found.
            for number in range(101):
                key = 'required-' + str(number).zfill(3)
                db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                           (key, key, encode({**original, 'id': key})))
                db.execute('INSERT INTO ingestion_projection_requests(workspace_id,desired_generation) VALUES (?,1)', (key,))
                db.execute('INSERT INTO ingestion_hierarchy_projection_fences VALUES (?,?,1,0)', (key, target['id']))
        epoch = set_route(self.repo, 'source:' + target['id'], 'paused', epoch, {'reason': 'bounded lane route test'})
        self.assertEqual(dispatch_workspace_projections(self.repo, set()), [])
        set_route(self.repo, 'source:' + target['id'], 'v2', epoch, {'reason': 'resume bounded lane test'})
        self.assertEqual(len(dispatch_workspace_projections(self.repo, set())), 100)
        self.assertEqual(len(dispatch_workspace_projections(self.repo, set())), 1)
        self.assertEqual(dispatch_workspace_projections(self.repo, set()), [])

    def test_withdrawn_independent_owned_proof_retracts_facts_after_identity_rebind(self):
        self.independent_proof_withdrawal()

    def test_old_unindexed_grant_is_backfilled_and_retracted_before_publication(self):
        self.independent_proof_withdrawal(backfill=True)

    def test_old_grant_backfill_is_bounded_idempotent_and_holds_publication(self):
        from app.ingestion_hierarchy_grants import backfill_grant_dependencies, grant_backfill_pending
        self.active_workspace()
        with self.repo.connection() as db:
            grant = db.execute('SELECT id FROM ingestion_resource_grants LIMIT 1').fetchone()[0]
            for number in range(101):
                # Copies isolate migration batching; permission still derives from
                # the original immutable source proof, not these index entries.
                db.execute('''INSERT INTO ingestion_resource_grants SELECT ?,workspace_id,resource_key,unit_key,
                    source_id,record_key,record_revision,method,payload,active,updated_at
                    FROM ingestion_resource_grants WHERE id=?''', ('old-grant-' + str(number).zfill(3), grant))
            self.assertTrue(grant_backfill_pending(db))
        self.assertEqual(backfill_grant_dependencies(self.repo), 100)
        with self.repo.connection() as db:
            self.assertTrue(grant_backfill_pending(db))
        self.assertEqual(backfill_grant_dependencies(self.repo), 1)
        with self.repo.connection() as db:
            self.assertFalse(grant_backfill_pending(db))
        self.assertEqual(backfill_grant_dependencies(self.repo), 0)

    def independent_proof_withdrawal(self, backfill=False, merge_barrier=False):
        target = self.active_workspace()
        second = ROOT + 'trainees/documents/'
        second_pdf = 'https://official.example.org/files/second.pdf'
        self.lead_pages[ROOT + 'trainees/'] = page('<p>1º CONCURSO PÚBLICO PARA ANALISTA</p><ul><li>'
            '<a href="documents/">Editais e demais documentos do concurso</a></li></ul>', 'Concursos Servidores')
        self.lead_pages[second] = page('<ul><li>11/10/2026: ' + lead.HEADER + '<ul><li><a href="'
            + second_pdf + '">Formato PDF</a></li></ul></li></ul>', 'Concursos Servidores')
        request_listing(self.repo, target['id'], target,
                        refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        self.drain_listing(self.lead_listing_fetch)
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('listing', 'waiting_inspection'))
        from test_ingestion_gazette import edition_pdf
        body = edition_pdf([[lead.HEADER, 'A INSTITUICAO FEDERAL, torna publica a realizacao de concurso publico.',
                             'Regime estatutario. Local de trabalho: AA.']])
        def fetch(url, **options):
            return body if url == second_pdf else self.lead_pages[url]
        with patch('app.ingestion_lead_inspection.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'awaiting_lead_pdf')
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        dispatch(self.repo)
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['source_url'], second)
            self.assertEqual(workspace['catalog_decision']['inclusion'], 'active')
            grants = [dict(row) for row in db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1')]
            if backfill:
                original = next(grant for grant in grants if json.loads(grant['payload'])['url'] == lead.PDF)
                db.execute('DELETE FROM ingestion_hierarchy_grant_dependencies WHERE grant_id=?', (original['id'],))
                db.execute('DELETE FROM ingestion_hierarchy_grant_checks WHERE grant_id=?', (original['id'],))
        if backfill:
            self.repo.set_collection_sources(self.owner, [])
            self.assertEqual(configured_targets(self.repo), [])
        self.lead_pages[ROOT + 'staff/'] = page('<p>Publicações removidas</p>', 'Concursos Servidores')
        request_listing(self.repo, target['id'], target,
                        refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat())
        self.drain_listing(self.lead_listing_fetch)
        with self.repo.connection() as db:
            self.assertEqual(sum(_current_grant(db, grant, {'ownership': 'container'}) for grant in grants), 1)
            self.assertTrue(hierarchy_publication_pending(db))
        if merge_barrier:
            self.merge_during_invalidation(workspace)
        dispatch(self.repo)
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE canonical_id IS NULL').fetchone()[0])
            self.assertFalse(hierarchy_publication_pending(db))
            self.assertLessEqual(db.execute('SELECT MAX(total) FROM (SELECT COUNT(*) total FROM ingestion_hierarchy_grant_dependencies GROUP BY grant_id) counts').fetchone()[0], 4)
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0]
        self.assertNotEqual(current['catalog_decision']['inclusion'], 'active')
        dispatch(self.repo)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0], generation)


@unittest.skipUnless(os.environ.get("DENTRO_TEST_DATABASE_URL"), "PostgreSQL test database not configured")
class HierarchyGlobalProjectionPostgresTest(HierarchyGlobalProjectionTest):
    repository = contracts.IngestionPostgresTest.repository

    def test_actual_merge_while_invalidator_waits_transfers_required_fence_to_canonical(self):
        self.independent_proof_withdrawal(merge_barrier=True)

    def merge_during_invalidation(self, original):
        import psycopg
        from app.ingestion_merge import merge_workspaces
        alias, canonical = original['id'], 'canonical-after-wait'
        with self.repo.connection() as db:
            db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                       (canonical, canonical, encode({**original, 'id': canonical})))
            association = db.execute('SELECT id FROM contest_resources ORDER BY id LIMIT 1').fetchone()[0]
        proof = {'method': 'same explicit issuer and opening edital', 'citations': [{'source_url': lead.PDF, 'page': 1}]}
        with ThreadPoolExecutor(max_workers=2) as pool:
            with psycopg.connect(self.repo.database_url) as writer:
                writer.execute('SELECT id FROM contest_resources WHERE id=%s FOR UPDATE', (association,))
                merger = pool.submit(merge_workspaces, self.repo, alias, canonical, proof)
                self.waiting_database_lock('%FROM contest_resources%FOR UPDATE', merger)
                invalidator = pool.submit(dispatch_hierarchy_invalidations, self.repo)
                self.waiting_database_lock('SELECT pg_advisory_xact_lock(74201946)', invalidator)
            self.assertTrue(merger.result(timeout=10)['merged'])
            invalidator.result(timeout=10)
        with self.repo.connection() as db:
            self.assertEqual([row[0] for row in db.execute('SELECT workspace_id FROM ingestion_hierarchy_projection_fences')], [canonical])
            self.assertEqual({row[0] for row in db.execute('SELECT workspace_id FROM ingestion_resource_grants WHERE active=1')}, {canonical})

    def test_backfill_waits_for_actual_head_writer_before_accepting_old_grant_lineage(self):
        import psycopg
        from app.ingestion_hierarchy_grants import backfill_grant_dependencies
        target = self.active_workspace()
        with self.repo.connection() as db:
            grant = db.execute('SELECT id FROM ingestion_resource_grants LIMIT 1').fetchone()[0]
            db.execute('DELETE FROM ingestion_hierarchy_grant_dependencies WHERE grant_id=?', (grant,))
            db.execute('DELETE FROM ingestion_hierarchy_grant_checks WHERE grant_id=?', (grant,))
        self.lead_pages[ROOT] = page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
        request_listing(self.repo, target['id'], target,
                        refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        with ThreadPoolExecutor(max_workers=2) as pool:
            with psycopg.connect(self.repo.database_url) as writer:
                writer.execute('SELECT generation FROM ingestion_hierarchy_pages WHERE source_id=%s AND page_url=%s FOR UPDATE',
                               (target['id'], ROOT))
                with patch('collectors.sources.fetch', side_effect=self.lead_listing_fetch):
                    head = pool.submit(self.run_job, ['ingestion_listing'])
                    self.waiting_head_lock('UPDATE', head)
                    backfill = pool.submit(backfill_grant_dependencies, self.repo)
                    self.waiting_head_lock('SHARE', backfill)
            self.assertEqual(head.result(timeout=10), 'ready')
            self.assertEqual(backfill.result(timeout=10), 1)
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_grant_dependencies WHERE grant_id=?', (grant,)).fetchone()[0], 2)

    def waiting_head_lock(self, mode, future):
        self.waiting_database_lock('%ingestion_hierarchy_pages%FOR ' + mode, future)

    def waiting_database_lock(self, pattern, future):
        import psycopg
        deadline = time.monotonic() + 10
        with psycopg.connect(self.repo.database_url, autocommit=True) as observer:
            while not observer.execute("SELECT 1 FROM pg_stat_activity WHERE wait_event_type='Lock' AND query LIKE %s LIMIT 1",
                                       (pattern,)).fetchone():
                if future.done():
                    self.fail('Worker finished before its actual page-head lock: ' + repr(future.result()))
                if time.monotonic() >= deadline:
                    self.fail('Expected actual PostgreSQL page-head lock wait')
                time.sleep(.02)
