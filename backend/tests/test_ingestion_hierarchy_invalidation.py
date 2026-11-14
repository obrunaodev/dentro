"""Exercise bounded hierarchy invalidation queues and catalog publication barriers."""
from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.catalog_projection import publish_catalog, request_snapshot
from app.ingestion_account_status import account_ingestion_issues
from app.ingestion_hierarchy_invalidation import dispatch_hierarchy_invalidations, hierarchy_publication_pending
from app.ingestion_listing import request_listing
from app.ingestion_record_context import evidence_context
from app.ingestion_hierarchy_context import retain_hierarchy_dependencies
from app.ingestion_routes import capture_routes
from app.ingestion_storage import encode
from app.snapshot import export_snapshot
from test_ingestion_institution_hierarchy import ROOT, page
import test_ingestion_institution_hierarchy as hierarchy
import test_ingestion_contracts as contracts


class HierarchyInvalidationAssertions:
    setUp = hierarchy.InstitutionHierarchyWorkerSqliteTest.setUp
    prepare = hierarchy.InstitutionHierarchyWorkerSqliteTest.prepare
    record = hierarchy.InstitutionHierarchyWorkerSqliteTest.record
    run_job = hierarchy.InstitutionHierarchyWorkerSqliteTest.run_job
    select = hierarchy.InstitutionHierarchyWorkerSqliteTest.select
    hierarchy_fixture = hierarchy.InstitutionHierarchyWorkerSqliteTest.hierarchy_fixture
    drain_listing = hierarchy.InstitutionHierarchyWorkerSqliteTest.drain_listing

    def publisher_job(self, key):
        with self.repo.connection() as db:
            fence = capture_routes(db, ['catalog-publication'], 'v2')
        self.queue.enqueue('catalog_publish', key, {'_ingestion_fence': fence})
        job = self.queue.claim(['catalog_publish'])
        self.assertIsNotNone(job)
        return job

    def withdrawn_candidates(self, count, withdraw=True):
        pages, fetch, definition, requested = self.hierarchy_fixture()
        self.drain_listing(fetch)
        with self.repo.connection() as db:
            candidate = dict(db.execute("SELECT * FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                                        (definition['id'],)).fetchone())
        context = evidence_context(self.repo, definition['id'], candidate['record_key'], candidate['revision'])
        with self.repo.connection() as db:
            for number in range(count):
                workspace, key = f'invalidation-{number:04}', candidate['record_key'] if number == 0 else f'fanout-{number:04}'
                payload = {'id': workspace, 'source_url': ROOT + 'staff/documents/', 'identity_evidence': {
                    'source_id': definition['id'], 'record_key': key, 'record_revision': candidate['revision']}}
                db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                           (workspace, workspace, encode(payload)))
                if number:
                    # Synthetic current pointers isolate queue fanout; the original candidate
                    # above was produced by the actual acquisition/listing chain.
                    db.execute('''INSERT INTO discovery_records VALUES (?,?,1,'contest_candidate',?,'enumerated','{}',?,0)''',
                               (definition['id'], key, candidate['payload'], workspace))
                else:
                    db.execute('UPDATE discovery_records SET workspace_id=? WHERE source_id=? AND record_key=?',
                               (workspace, definition['id'], key))
                retain_hierarchy_dependencies(db, {**context, 'record_key': key}, payload)
        self.hierarchy_pages, self.hierarchy_fetch = pages, fetch
        self.original_root = pages[ROOT]
        if withdraw:
            self.withdraw_head(definition)
        return definition

    def withdraw_head(self, source):
        self.hierarchy_pages[ROOT] = page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
        request_listing(self.repo, source['id'], source, refresh_token=datetime.now(timezone.utc).isoformat())
        with patch('collectors.sources.fetch', side_effect=self.hierarchy_fetch):
            return self.run_job(['ingestion_listing'])

    def test_pending_head_then_projection_barriers_keep_old_snapshot_pending(self):
        source = self.withdrawn_candidates(1)
        export_snapshot(self.repo, self.snapshot, records=[])
        before = Path(self.snapshot).read_bytes()
        issues = account_ingestion_issues(self.repo, [source])['hierarchy_invalidations']
        self.assertEqual(issues['total'], 1)
        self.assertEqual(issues['items'][0]['reason'], 'hierarchy_parent_changed')
        self.assertEqual(account_ingestion_issues(self.repo, [])['hierarchy_invalidations']['total'], 0)
        self.assertTrue(request_snapshot(self.repo, self.snapshot)['catalog_pending'])
        job = self.publisher_job('isolated-publisher')
        self.assertEqual(publish_catalog(self.repo, job, self.snapshot), {'publication_pending': 'hierarchy_invalidations'})
        self.assertEqual(Path(self.snapshot).read_bytes(), before)
        dispatch_hierarchy_invalidations(self.repo, {source['id']})
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                    ('invalidation-0000',)).fetchone()[0]
        issues = account_ingestion_issues(self.repo, [source])['hierarchy_invalidations']
        self.assertEqual(issues['total'], 1)
        self.assertEqual(issues['items'][0]['reason'], 'hierarchy_projection_pending')
        dispatch_hierarchy_invalidations(self.repo, {source['id']})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                        ('invalidation-0000',)).fetchone()[0], generation)
            # The actual lead-PDF release fixture verifies domain projection retraction;
            # this queue boundary verifies that its durable acknowledgement releases the barrier.
            db.execute('UPDATE ingestion_projection_requests SET applied_generation=desired_generation')
            self.assertFalse(hierarchy_publication_pending(db))

    def test_catalog_api_exposes_pending_without_dispatching_jobs(self):
        self.withdrawn_candidates(1)
        export_snapshot(self.repo, self.snapshot, records=[])
        original = Path(self.snapshot).read_bytes()
        from app import main
        with self.repo.connection() as db:
            db.execute('UPDATE catalog_state SET published_revision=revision WHERE id=1')
            before = [dict(row) for row in db.execute('SELECT * FROM worker_jobs ORDER BY id').fetchall()]
        with patch.object(main, 'REPO', self.repo), patch.object(main, 'SNAPSHOT_PATH', self.snapshot):
            response = main.catalog()
            self.assertIs(response['catalog_pending'], True)
            self.assertEqual(response['items'], [])
            with self.repo.connection() as db:
                db.execute("UPDATE ingestion_hierarchy_invalidations SET state='complete'")
            settled = main.catalog()
        self.assertIs(settled['catalog_pending'], False)
        self.assertNotEqual(response['catalog_revision'], settled['catalog_revision'])
        self.assertEqual(response['last_published_at'], settled['last_published_at'])
        self.assertEqual(Path(self.snapshot).read_bytes(), original)
        with self.repo.connection() as db:
            after = [dict(row) for row in db.execute('SELECT * FROM worker_jobs ORDER BY id').fetchall()]
        self.assertEqual(after, before)

    def test_producer_bounds_101_current_pointers_and_deduplicates_public_examples(self):
        source = self.withdrawn_candidates(101)
        dispatch_hierarchy_invalidations(self.repo, {source['id']})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences').fetchone()[0], 64)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_hierarchy_invalidations WHERE state='pending'").fetchone()[0], 1)
        issues = account_ingestion_issues(self.repo, [source])['hierarchy_invalidations']
        self.assertEqual(issues['total'], 65)
        self.assertEqual(len(issues['items']), 2)
        dispatch_hierarchy_invalidations(self.repo, {source['id']})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences').fetchone()[0], 101)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_hierarchy_invalidations WHERE state='pending'").fetchone()[0], 0)
        self.assertEqual(len(account_ingestion_issues(self.repo, [source])['hierarchy_invalidations']['items']), 1)

    def test_global_retraction_drains_unselected_source_and_rotates_partial_events(self):
        source = self.withdrawn_candidates(3)
        with self.repo.connection() as db:
            db.execute("INSERT INTO ingestion_hierarchy_invalidations VALUES ('zz-fair-event',?,?,'absent-input','','pending',0)",
                       (source['id'], ROOT))
        self.assertEqual(account_ingestion_issues(self.repo, [])['hierarchy_invalidations']['total'], 0)
        dispatch_hierarchy_invalidations(self.repo, limit=1)
        dispatch_hierarchy_invalidations(self.repo, limit=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT state FROM ingestion_hierarchy_invalidations WHERE id='zz-fair-event'").fetchone()[0], 'complete')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences').fetchone()[0], 1)
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences').fetchone()[0], 3)

    def test_64_alias_fences_transfer_with_the_complete_128_workspace_lock_set(self):
        source = self.withdrawn_candidates(64)
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            for number in range(64):
                alias, canonical = f'invalidation-{number:04}', f'canonical-{number:04}'
                db.execute('INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES (?,?,?,0)',
                           (canonical, canonical, encode({'id': canonical, 'source_url': ROOT})))
                db.execute('UPDATE contest_workspaces SET canonical_id=? WHERE id=?', (canonical, alias))
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            ids = [row[0] for row in db.execute('SELECT workspace_id FROM ingestion_hierarchy_projection_fences')]
            self.assertEqual(set(ids), {f'canonical-{number:04}' for number in range(64)})
            self.assertTrue(hierarchy_publication_pending(db))

    def test_new_unadmitted_card_cannot_hide_the_old_workspace_retraction(self):
        source = self.withdrawn_candidates(1, withdraw=False)
        with self.repo.connection() as db:
            before = db.execute("SELECT revision FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                                (source['id'],)).fetchone()[0]
        self.hierarchy_pages[ROOT + 'staff/'] = page('<p>1º CONCURSO PÚBLICO PARA ANALISTA - PUBLICAÇÃO ATUALIZADA</p>'
            '<ul><li><a href="documents/">Editais e demais documentos do concurso</a></li></ul>', 'Concursos Servidores')
        request_listing(self.repo, source['id'], source, refresh_token=datetime.now(timezone.utc).isoformat())
        self.drain_listing(self.hierarchy_fetch)
        with self.repo.connection() as db:
            after = db.execute("SELECT revision FROM discovery_records WHERE source_id=? AND kind='contest_candidate'",
                               (source['id'],)).fetchone()[0]
            self.assertGreater(after, before)
            self.assertEqual(db.execute('SELECT record_revision FROM ingestion_hierarchy_dependencies LIMIT 1').fetchone()[0], before)
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences').fetchone()[0], 1)

    def test_nonhierarchical_identity_rebind_clears_obsolete_current_pointers(self):
        source = self.withdrawn_candidates(1, withdraw=False)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_dependencies').fetchone()[0], 2)
            retain_hierarchy_dependencies(db, {'record': {'listing_evidence': {}}}, {'id': 'invalidation-0000'})
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_dependencies').fetchone()[0], 0)

    def test_restored_original_parent_reprojects_retained_identity_without_readmission(self):
        source = self.withdrawn_candidates(1)
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            original = [tuple(row) for row in db.execute('SELECT page_url,page_fingerprint FROM ingestion_hierarchy_dependencies ORDER BY page_url')]
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0]
            db.execute('UPDATE ingestion_projection_requests SET applied_generation=desired_generation')
        self.hierarchy_pages[ROOT] = self.original_root
        request_listing(self.repo, source['id'], source, refresh_token=datetime.now(timezone.utc).isoformat())
        self.drain_listing(self.hierarchy_fetch)
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))
            self.assertEqual([tuple(row) for row in db.execute('SELECT page_url,page_fingerprint FROM ingestion_hierarchy_dependencies ORDER BY page_url')], original)
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            self.assertGreater(db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0], generation)


class HierarchyInvalidationSqliteTest(HierarchyInvalidationAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class HierarchyInvalidationPostgresTest(HierarchyInvalidationAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository

    def test_selected_old_pointer_cannot_erase_concurrently_rebound_context(self):
        import psycopg
        from app.postgres import Connection, row_factory
        from app.ingestion_storage import lock_workspace_plan, workspace_plan
        source = self.withdrawn_candidates(1, withdraw=False)
        self.hierarchy_pages[ROOT] = self.original_root.replace(b'class="content"', b'class="content" data-version="2"')
        request_listing(self.repo, source['id'], source, refresh_token=datetime.now(timezone.utc).isoformat())
        self.drain_listing(self.hierarchy_fetch)
        with self.repo.connection() as db:
            row = db.execute("SELECT record_key,revision FROM discovery_records WHERE kind='contest_candidate'").fetchone()
        context = evidence_context(self.repo, source['id'], row['record_key'], row['revision'])
        with ThreadPoolExecutor(max_workers=1) as pool:
            with psycopg.connect(self.repo.database_url, row_factory=row_factory) as writer:
                writer.execute('SELECT pg_advisory_xact_lock(74201946)')
                producer = pool.submit(dispatch_hierarchy_invalidations, self.repo)
                self.waiting_query('SELECT pg_advisory_xact_lock(74201946)', producer)
                db = Connection(writer)
                lock_workspace_plan(db, workspace_plan(db, ['invalidation-0000']))
                payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', ('invalidation-0000',)).fetchone()[0])
                payload['identity_evidence']['record_revision'] = row['revision']
                db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (encode(payload), payload['id']))
                # The full lead fixture exercises actual admission. This boundary isolates
                # its storage commit while the invalidation producer waits for the pool.
                retain_hierarchy_dependencies(db, context, payload)
            producer.result(timeout=10)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences').fetchone()[0], 0)
            self.assertEqual([item[0] for item in db.execute('SELECT record_revision FROM ingestion_hierarchy_dependencies')], [row['revision']] * 2)
        self.withdraw_head(source)
        dispatch_hierarchy_invalidations(self.repo)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_hierarchy_projection_fences').fetchone()[0], 1)

    def test_old_prepared_publisher_waits_behind_head_withdrawal_and_cannot_export(self):
        import psycopg
        source = self.withdrawn_candidates(1, withdraw=False)
        export_snapshot(self.repo, self.snapshot, records=[])
        before = Path(self.snapshot).read_bytes()
        job = self.publisher_job('isolated-state-race')
        with ThreadPoolExecutor(max_workers=2) as pool:
            with psycopg.connect(self.repo.database_url) as writer:
                writer.execute('SELECT revision FROM catalog_state WHERE id=1 FOR UPDATE')
                head = pool.submit(self.withdraw_head, source)
                self.waiting_query('SELECT revision FROM catalog_state WHERE id=1 FOR UPDATE')
                publisher = pool.submit(publish_catalog, self.repo, job, self.snapshot)
                self.waiting_query('SELECT published_revision FROM catalog_state WHERE id=1 FOR UPDATE', publisher)
            self.assertEqual(head.result(timeout=10), 'ready')
            self.assertEqual(publisher.result(timeout=10), {'publication_pending': 'hierarchy_invalidations'})
        self.assertEqual(Path(self.snapshot).read_bytes(), before)
        self.assertTrue(request_snapshot(self.repo, self.snapshot)['catalog_pending'])

    def waiting_query(self, query, future=None):
        import psycopg
        deadline = time.monotonic() + 10
        with psycopg.connect(self.repo.database_url, autocommit=True) as observer:
            while not observer.execute("SELECT 1 FROM pg_stat_activity WHERE wait_event_type='Lock' AND query=%s LIMIT 1", (query,)).fetchone():
                if future is not None and future.done():
                    self.fail('Publisher completed before its guarded acknowledgement: ' + repr(future.result()))
                if time.monotonic() >= deadline:
                    self.fail('Expected actual PostgreSQL publication/head lock wait was not observed')
                time.sleep(.02)
