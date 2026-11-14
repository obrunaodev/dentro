from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import json
import os
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time
import tempfile
from unittest.mock import patch

from app.ingestion_admission import admit_record
from app.ingestion_replay_guard import pending_replay_workspaces
from test_ingestion_gazette import GazetteAssertions
import test_ingestion_contracts as contracts


class ReplayGuardAssertions:
    prepare = GazetteAssertions.prepare
    run_turn = GazetteAssertions.run_turn
    act = GazetteAssertions.act

    def setup_event(self):
        self.prepare([self.act()])
        self.run_turn()
        admit_record(self.repo, self.queue.claim(['ingestion_admission']))
        with self.repo.connection() as db:
            row = db.execute("SELECT workspace_id FROM discovery_records WHERE kind='contest_candidate'").fetchone()
            self.workspace = row['workspace_id']
            db.execute("INSERT INTO gazette_replay_events VALUES (?,?,1,1,'{}',1,1,'','scanning',NULL,0)", (self.index, self.source))

    def test_manual_review_rejects_pending_replay_before_reading_observation(self):
        self.setup_event()
        from app import main
        from fastapi import Response
        request = main.ReviewRequest(observation_id=999999, title='Analista de TI', institution='Instituto',
            jurisdiction='federal', status='authorized', role_status='unconfirmed', regime='unknown',
            selection_kind='concurso')
        with patch.object(main, 'REPO', self.repo), patch.object(main, 'admin_user', return_value={'id': 1}):
            with self.assertRaises(main.HTTPException) as caught:
                main.review(request, None, Response())
        self.assertEqual(caught.exception.status_code, 409)

    def test_manual_review_write_rejects_changed_replay_revision(self):
        from app.domain import Opportunity
        self.setup_event()
        with self.repo.connection() as db:
            db.execute("UPDATE gazette_replay_events SET state='complete',required_published_revision=0")
            before = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
            db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
        item = Opportunity('unrelated-review', 'Analista TI', 'Instituto', 'federal', 'authorized',
                           'unconfirmed', 'MG', 'statutory', 'concurso', 'https://publisher.example.org/edital')
        self.assertFalse(self.repo.put_reviewed_opportunity(item, review_replay_revision=before))
        self.assertIsNone(self.repo.opportunity(item.id))

    def test_manual_review_write_rejects_current_pending_event(self):
        from app.domain import Opportunity
        self.setup_event()
        with self.repo.connection() as db:
            revision = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
        item = Opportunity('unrelated-review', 'Analista TI', 'Instituto', 'federal', 'authorized',
                           'unconfirmed', 'MG', 'statutory', 'concurso', 'https://publisher.example.org/edital')
        self.assertFalse(self.repo.put_reviewed_opportunity(item, review_replay_revision=revision))
        self.assertIsNone(self.repo.opportunity(item.id))

    def test_paused_source_publishes_only_unaffected_raw_snapshot(self):
        from app.domain import Opportunity
        from app.ingestion_hierarchy_invalidation import hierarchy_publication_pending
        from app.ingestion_routes import capture_routes, set_route
        from app.ingestion_storage import transaction
        from app.catalog_projection import publish_catalog
        from app.snapshot import read_snapshot
        self.setup_event()
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publication'})
        for identity in (self.workspace, 'unrelated'):
            self.repo.put_reviewed_opportunity(Opportunity(identity, 'Concurso TI', 'Instituto Um', 'federal',
                'authorized', 'unconfirmed', 'MG', 'statutory', 'concurso',
                'https://publisher.example.org/' + identity, details={'notice_id': '1/2026'}))
        records = self.repo.public_records()
        with self.repo.connection() as db:
            for item in records:
                db.execute('INSERT INTO catalog_records VALUES (?,1,?,0) ON CONFLICT(opportunity_id) DO UPDATE SET payload=excluded.payload',
                           (item['id'], json.dumps(item)))
            before = db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0]
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'fixture pause'})
        with transaction(self.repo) as db:
            self.assertTrue(hierarchy_publication_pending(db))
            self.assertFalse(hierarchy_publication_pending(db, include_paused=False))
            self.assertGreater(db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0], before)
            fence = capture_routes(db, ['catalog-publication'], 'v2')
        self.queue.enqueue('catalog_publish', 'paused-fixture-publisher', {'_ingestion_fence': fence})
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'catalog.json')
            result = publish_catalog(self.repo, self.queue.claim(['catalog_publish']), path)
            self.assertEqual(result['item_count'], 1)
            self.assertEqual([item['id'] for item in read_snapshot(path)['items']], ['unrelated'])
        # The unresolved workspace remains masked, even after unrelated publication.
        self.assertEqual(pending_replay_workspaces(self.repo, [self.workspace, 'unrelated']), {self.workspace})
        set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'fixture resume'})
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))

    def test_unfiltered_export_is_blocked_until_replay_snapshot_published(self):
        from app.ingestion_routes import RouteChanged
        from app.snapshot import export_snapshot
        self.setup_event()
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'catalog.json')
            with self.assertRaisesRegex(RouteChanged, 'Unfiltered snapshot export'):
                export_snapshot(self.repo, path)
            self.assertFalse(Path(path).exists())
            with self.repo.connection() as db:
                db.execute("UPDATE gazette_replay_events SET state='complete',required_published_revision=2")
                db.execute('UPDATE catalog_state SET published_revision=1 WHERE id=1')
            with self.assertRaisesRegex(RouteChanged, 'Unfiltered snapshot export'):
                export_snapshot(self.repo, path)
            with self.repo.connection() as db:
                db.execute('UPDATE catalog_state SET published_revision=2 WHERE id=1')
            self.assertEqual(export_snapshot(self.repo, path)['items'], [])

    def test_alias_merge_dirties_snapshot_when_paused_mask_expands(self):
        from app.ingestion_merge import merge_workspaces
        from app.ingestion_routes import set_route
        self.setup_event()
        with self.repo.connection() as db:
            row = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.workspace,)).fetchone()
            payload = json.loads(row['payload'])
            payload.update(identity_state='confirmed', institution_id='institution-one', notice_id='01/2026', kind='edition')
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), self.workspace))
            canonical = {**payload, 'id': 'canonical'}
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('canonical','fixture-independent',?,0)",
                       (json.dumps(canonical),))
            # A mismatched old association must wait for ownership requalification.
            for association in db.execute('SELECT id,desired_input FROM contest_resources WHERE workspace_id=?', (self.workspace,)).fetchall():
                desired = json.loads(association['desired_input'])
                desired['context']['institution'] = 'other-institution'
                db.execute('UPDATE contest_resources SET desired_input=? WHERE id=?', (json.dumps(desired), association['id']))
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'fixture pause'})
        with self.repo.connection() as db:
            before = db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0]
        result = merge_workspaces(self.repo, self.workspace, 'canonical', {'method': 'fixture', 'citations': ['official identity']})
        self.assertTrue(result['merged'])
        with self.repo.connection() as db:
            self.assertGreater(db.execute('SELECT revision FROM catalog_state WHERE id=1').fetchone()[0], before)
        self.assertEqual(pending_replay_workspaces(self.repo, [self.workspace, 'canonical'], paused_only=True),
                         {self.workspace, 'canonical'})

    def test_pending_event_guards_prior_version_and_releases_after_snapshot(self):
        self.setup_event()
        self.assertEqual(pending_replay_workspaces(self.repo, [self.workspace, 'unrelated']), {self.workspace})
        with self.repo.connection() as db:
            current = db.execute("SELECT * FROM discovery_records WHERE kind='contest_candidate'").fetchone()
            changed = json.loads(current['payload'])
            changed['unit_locator']['resource_key'] = 'new-resource'
            db.execute('UPDATE discovery_records SET payload=? WHERE source_id=? AND record_key=?',
                       (json.dumps(changed), self.source, current['record_key']))
            db.execute('DELETE FROM ingestion_resource_grants WHERE workspace_id=?', (self.workspace,))
            db.execute("UPDATE gazette_replay_events SET state='complete',required_published_revision=10")
            db.execute('UPDATE catalog_state SET published_revision=9 WHERE id=1')
        self.assertEqual(pending_replay_workspaces(self.repo, [self.workspace]), {self.workspace})
        with self.repo.connection() as db:
            db.execute('UPDATE catalog_state SET published_revision=10 WHERE id=1')
        self.assertEqual(pending_replay_workspaces(self.repo, [self.workspace]), set())

    def test_api_filters_affected_catalog_and_blocks_detail_documents_and_chat(self):
        self.setup_event()
        from app.domain import Opportunity
        from app import main
        for identity in (self.workspace, 'unrelated'):
            self.repo.put_reviewed_opportunity(Opportunity(identity, 'Concurso TI', 'Instituto Um', 'federal',
                'authorized', 'unconfirmed', 'MG', 'statutory', 'concurso',
                'https://publisher.example.org/' + identity, details={'notice_id': '1/2026'}))
        items = self.repo.public_records()
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / 'catalog.json'
            snapshot.write_text(json.dumps({'items': items, 'last_published_at': '2026-11-01T12:00:00Z'}))
            with patch.object(main, 'REPO', self.repo), patch.object(main, 'SNAPSHOT_PATH', str(snapshot)), \
                    patch.object(main, 'optional_user', return_value=None), patch.object(main, 'current_user', return_value={'id': 1}), \
                    patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '1'}):
                result = main.catalog()
                self.assertNotIn(self.workspace, [item['id'] for item in result['items']])
                self.assertIn('unrelated', [item['id'] for item in result['items']])
                self.assertTrue(result['catalog_pending'])
                for operation in (lambda: main.catalog_item(self.workspace),
                                  lambda: main.catalog_documents(self.workspace),
                                  lambda: main.require_profile_opportunity(self.workspace),
                                  lambda: main.chat(main.ChatRequest(question='Salário?', workspace_id=self.workspace), None)):
                    with self.assertRaises(main.HTTPException) as error:
                        operation()
                    self.assertEqual(error.exception.status_code, 409)

    def test_followed_and_history_hide_only_affected_saved_concurso(self):
        self.setup_event()
        from app.domain import Opportunity
        from app import main
        owner = self.repo.create_user('owner', 'test')
        for identity, status, facts in ((self.workspace, 'closed', {}), ('unrelated', 'closed', {})):
            self.repo.put_reviewed_opportunity(Opportunity(identity, 'Concurso TI', 'Instituto Um', 'federal',
                status, 'confirmed_it', 'MG', 'statutory', 'concurso',
                'https://publisher.example.org/' + identity, details={'notice_id': '1/2026'}, lifecycle=facts))
            self.repo.save(owner, identity)
        with tempfile.TemporaryDirectory() as folder:
            snapshot = Path(folder) / 'catalog.json'
            snapshot.write_text(json.dumps({'items': self.repo.public_records(), 'last_published_at': '2026-11-01T12:00:00Z'}))
            with patch.object(main, 'REPO', self.repo), patch.object(main, 'SNAPSHOT_PATH', str(snapshot)), \
                    patch.object(main, 'optional_user', return_value={'id': owner}):
                result = main.catalog(view='followed')
                self.assertEqual([item['id'] for item in result['items']], ['unrelated'])
                self.assertTrue(result['catalog_pending'])

    def test_discovery_reads_discard_results_if_replay_completes_during_read(self):
        self.setup_event()
        from app import main, workspace_views
        with self.repo.connection() as db:
            db.execute('DELETE FROM gazette_replay_events WHERE index_id=?', (self.index,))
        def stale(*args, **kwargs):
            with self.repo.connection() as db:
                db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
            return {'items': [{'id': self.workspace, 'title': 'old data'}]}
        with patch.object(main, 'REPO', self.repo), patch.object(main, 'current_user', return_value={'id': 1}), \
                patch.object(workspace_views, 'preliminary_workspaces', side_effect=stale):
            with self.assertRaises(main.HTTPException) as error:
                main.discoveries(None)
        self.assertEqual(error.exception.status_code, 409)

    def test_discovery_detail_discards_timeline_if_replay_completes_during_read(self):
        self.setup_event()
        from app import main, workspace_views
        with self.repo.connection() as db:
            db.execute('DELETE FROM gazette_replay_events WHERE index_id=?', (self.index,))
        def timeline(*args):
            with self.repo.connection() as db:
                db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
            return []
        item = {'id': self.workspace, 'title': 'old data'}
        with patch.object(main, 'REPO', self.repo), patch.object(main, 'current_user', return_value={'id': 1}), \
                patch.object(workspace_views, 'preliminary_workspaces', return_value={'items': [item]}), \
                patch.object(workspace_views, 'workspace_timeline', side_effect=timeline):
            with self.assertRaises(main.HTTPException) as error:
                main.discovery_details(self.workspace, None)
        self.assertEqual(error.exception.status_code, 409)

    def test_document_reads_discard_results_if_replay_completes_during_read(self):
        self.setup_event()
        from app import main, ingestion_workspace_text
        with self.repo.connection() as db:
            db.execute('DELETE FROM gazette_replay_events WHERE index_id=?', (self.index,))
        def stale(*args, **kwargs):
            with self.repo.connection() as db:
                db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
            return {'documents': [], 'partial': False}
        item = {'id': self.workspace, 'details': {'ingestion_version': 2, 'workspace_id': self.workspace}}
        with patch.object(main, 'REPO', self.repo), patch.object(main, 'catalog_item', return_value=item), \
                patch.object(ingestion_workspace_text, 'workspace_chat_documents', side_effect=stale):
            with self.assertRaises(main.HTTPException) as error:
                main.catalog_documents(self.workspace)
        self.assertEqual(error.exception.status_code, 409)

    def test_guard_handles_large_lists_in_bounded_batches(self):
        self.setup_event()
        values = ['unrelated-' + str(number) for number in range(321)] + [self.workspace]
        self.assertEqual(pending_replay_workspaces(self.repo, values), {self.workspace})

    def test_workspace_alias_and_original_canonical_are_both_guarded(self):
        self.setup_event()
        with self.repo.connection() as db:
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at,canonical_id) VALUES ('canonical','other-edition','{}',0,NULL)")
            db.execute('UPDATE contest_workspaces SET canonical_id=? WHERE id=?', ('canonical', self.workspace))
        self.assertEqual(pending_replay_workspaces(self.repo, [self.workspace, 'canonical']), {self.workspace, 'canonical'})


class ReplayGuardSQLite(ReplayGuardAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ReplayGuardPostgres(ReplayGuardAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_manual_review_waits_for_replay_start_then_rejects_stale_token(self):
        from app.domain import Opportunity
        self.setup_event()
        with self.repo.connection() as db:
            db.execute("UPDATE gazette_replay_events SET state='complete',required_published_revision=0")
            revision = db.execute('SELECT revision FROM ingestion_hierarchy_publication_state WHERE id=1').fetchone()[0]
        item = Opportunity('concurrent-review', 'Analista TI', 'Instituto', 'federal', 'authorized',
                           'unconfirmed', 'MG', 'statutory', 'concurso', 'https://publisher.example.org/edital')
        started = Event()

        def submit_review():
            started.set()
            return self.repo.put_reviewed_opportunity(item, review_replay_revision=revision)

        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.repo.connection() as db:
                db.execute('SELECT id FROM catalog_state WHERE id=1 FOR UPDATE').fetchone()
                future = pool.submit(submit_review)
                self.assertTrue(started.wait(5))
                time.sleep(0.15)
                self.assertFalse(future.done())
                db.execute("UPDATE gazette_replay_events SET state='scanning',required_published_revision=NULL")
                db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
            self.assertFalse(future.result(timeout=5))
        self.assertIsNone(self.repo.opportunity(item.id))

    def test_merge_waits_for_snapshot_and_forces_remasking(self):
        from app.domain import Opportunity
        from app.ingestion_merge import merge_workspaces
        from app.ingestion_routes import capture_routes, set_route
        from app.ingestion_storage import IngestionContention, transaction
        from app.catalog_projection import publish_catalog
        from app import snapshot as snapshot_module
        self.setup_event()
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publication'})
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (self.workspace,)).fetchone()[0])
            payload.update(identity_state='confirmed', institution_id='institution-one', notice_id='01/2026', kind='edition')
            db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (json.dumps(payload), self.workspace))
            db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('canonical','fixture-independent',?,0)",
                       (json.dumps({**payload, 'id': 'canonical'}),))
            for association in db.execute('SELECT id,desired_input FROM contest_resources WHERE workspace_id=?', (self.workspace,)).fetchall():
                desired = json.loads(association['desired_input'])
                desired['context']['institution'] = 'other-institution'
                db.execute('UPDATE contest_resources SET desired_input=? WHERE id=?', (json.dumps(desired), association['id']))
        for identity in ('canonical', 'unrelated'):
            self.repo.put_reviewed_opportunity(Opportunity(identity, 'Concurso TI', 'Instituto Um', 'federal',
                'authorized', 'unconfirmed', 'MG', 'statutory', 'concurso',
                'https://publisher.example.org/' + identity, details={'notice_id': '1/2026'}))
        with self.repo.connection() as db:
            for item in self.repo.public_records():
                db.execute('INSERT INTO catalog_records VALUES (?,1,?,0) ON CONFLICT(opportunity_id) DO UPDATE SET payload=excluded.payload',
                           (item['id'], json.dumps(item)))
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'fixture pause'})
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['catalog-publication'], 'v2')
        self.queue.enqueue('catalog_publish', 'merge-race-publisher', {'_ingestion_fence': fence})
        job = self.queue.claim(['catalog_publish'])
        entered, release = Event(), Event()
        original = snapshot_module.export_snapshot
        def hold_export(*args, **kwargs):
            entered.set()
            if not release.wait(8):
                raise AssertionError('Snapshot release timed out')
            return original(*args, **kwargs)
        def merge():
            return merge_workspaces(self.repo, self.workspace, 'canonical', {'method': 'fixture', 'citations': ['official identity']})
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'catalog.json')
            with patch('app.snapshot.export_snapshot', side_effect=hold_export), ThreadPoolExecutor(max_workers=2) as pool:
                publisher = pool.submit(publish_catalog, self.repo, job, path)
                self.assertTrue(entered.wait(8))
                worker = pool.submit(merge)
                try:
                    with self.assertRaises(IngestionContention):
                        worker.result(timeout=5)
                finally:
                    release.set()
                publisher.result(timeout=8)
                self.assertTrue(merge()['merged'])
            with self.repo.connection() as db:
                state = db.execute('SELECT revision,published_revision FROM catalog_state WHERE id=1').fetchone()
                self.assertGreater(state['revision'], state['published_revision'])
            self.assertEqual(pending_replay_workspaces(self.repo, ['canonical']), {'canonical'})
            self.queue.enqueue('catalog_publish', 'merge-race-second-publisher', {'_ingestion_fence': fence})
            publish_catalog(self.repo, self.queue.claim(['catalog_publish']), path)
            self.assertEqual([item['id'] for item in snapshot_module.read_snapshot(path)['items']], ['unrelated'])

    def test_resume_waits_for_filtered_snapshot_commit(self):
        from app.domain import Opportunity
        from app.ingestion_hierarchy_invalidation import hierarchy_publication_pending
        from app.ingestion_routes import capture_routes, set_route
        from app.ingestion_storage import transaction
        from app.catalog_projection import publish_catalog
        from app import snapshot as snapshot_module
        self.setup_event()
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'fixture publication'})
        for identity in (self.workspace, 'unrelated'):
            self.repo.put_reviewed_opportunity(Opportunity(identity, 'Concurso TI', 'Instituto Um', 'federal',
                'authorized', 'unconfirmed', 'MG', 'statutory', 'concurso',
                'https://publisher.example.org/' + identity, details={'notice_id': '1/2026'}))
        with self.repo.connection() as db:
            for item in self.repo.public_records():
                db.execute('INSERT INTO catalog_records VALUES (?,1,?,0) ON CONFLICT(opportunity_id) DO UPDATE SET payload=excluded.payload',
                           (item['id'], json.dumps(item)))
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'fixture pause'})
        with transaction(self.repo) as db:
            fence = capture_routes(db, ['catalog-publication'], 'v2')
        self.queue.enqueue('catalog_publish', 'paused-race-publisher', {'_ingestion_fence': fence})
        job = self.queue.claim(['catalog_publish'])
        entered, release, resumed = Event(), Event(), Event()
        original = snapshot_module.export_snapshot
        def hold_export(*args, **kwargs):
            entered.set()
            if not release.wait(8):
                raise AssertionError('Snapshot release timed out')
            return original(*args, **kwargs)
        def resume():
            try:
                return set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'fixture resume'})
            finally:
                resumed.set()
        with tempfile.TemporaryDirectory() as folder, patch('app.snapshot.export_snapshot', side_effect=hold_export), ThreadPoolExecutor(max_workers=2) as pool:
            path = str(Path(folder) / 'catalog.json')
            publisher = pool.submit(publish_catalog, self.repo, job, path)
            self.assertTrue(entered.wait(8))
            worker = pool.submit(resume)
            try:
                self.assertFalse(resumed.wait(1), 'Route resumed while a filtered snapshot was in flight')
            finally:
                release.set()
            self.assertEqual(publisher.result(timeout=8)['item_count'], 1)
            worker.result(timeout=8)
            self.assertEqual([item['id'] for item in snapshot_module.read_snapshot(path)['items']], ['unrelated'])
        with self.repo.connection() as db:
            self.assertTrue(hierarchy_publication_pending(db))
            state = db.execute('SELECT revision,published_revision FROM catalog_state WHERE id=1').fetchone()
            self.assertGreater(state['revision'], state['published_revision'])

    def test_old_snapshot_cannot_escape_while_publisher_advances_revision(self):
        self.setup_event()
        from app.domain import Opportunity
        from app import main
        self.repo.put_reviewed_opportunity(Opportunity(self.workspace, 'Concurso TI', 'Instituto Um', 'federal',
            'authorized', 'unconfirmed', 'MG', 'statutory', 'concurso',
            'https://publisher.example.org/opening', details={'notice_id': '1/2026'}))
        with self.repo.connection() as db:
            db.execute("UPDATE gazette_replay_events SET state='complete',required_published_revision=10")
            db.execute('UPDATE catalog_state SET published_revision=9 WHERE id=1')
        started, release = Event(), Event()
        snapshot = {'items': self.repo.public_records(), 'last_published_at': '2026-11-01T12:00:00Z'}
        def read(_):
            started.set()
            self.assertTrue(release.wait(5))
            return snapshot
        def publish():
            with self.repo.connection() as db:
                db.execute('UPDATE catalog_state SET published_revision=10 WHERE id=1')
        with patch.object(main, 'REPO', self.repo), patch.object(main, 'read_snapshot', side_effect=read), \
                patch.object(main, 'optional_user', return_value=None), ThreadPoolExecutor(max_workers=2) as pool:
            reader = pool.submit(main.catalog)
            self.assertTrue(started.wait(5))
            writer = pool.submit(publish)
            time.sleep(0.15)
            self.assertFalse(writer.done())
            release.set()
            self.assertEqual(reader.result(timeout=5)['items'], [])
            writer.result(timeout=5)

    def test_alias_merge_and_guard_are_serialized_before_resolving_affected_identity(self):
        self.setup_event()
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.repo.connection() as db:
                db.execute('SELECT pg_advisory_xact_lock(74201946)')
                db.execute("INSERT INTO contest_workspaces(id,identity_key,payload,updated_at) VALUES ('canonical','other-edition','{}',0)")
                future = pool.submit(pending_replay_workspaces, self.repo, [self.workspace, 'canonical'])
                time.sleep(0.15)
                self.assertFalse(future.done())
                db.execute('UPDATE contest_workspaces SET canonical_id=? WHERE id=?', ('canonical', self.workspace))
                db.execute('UPDATE workspace_record_links SET workspace_id=? WHERE workspace_id=?', ('canonical', self.workspace))
                db.execute('UPDATE ingestion_resource_grants SET workspace_id=? WHERE workspace_id=?', ('canonical', self.workspace))
            self.assertEqual(future.result(timeout=5), {self.workspace, 'canonical'})

    def test_replay_start_and_guard_are_serialized_by_catalog_lock(self):
        self.setup_event()
        with self.repo.connection() as db:
            db.execute('DELETE FROM gazette_replay_events WHERE index_id=?', (self.index,))
        with ThreadPoolExecutor(max_workers=1) as pool:
            with self.repo.connection() as db:
                db.execute('SELECT id FROM catalog_state WHERE id=1 FOR UPDATE').fetchone()
                future = pool.submit(pending_replay_workspaces, self.repo, [self.workspace])
                time.sleep(0.15)
                self.assertFalse(future.done())
                db.execute("INSERT INTO gazette_replay_events VALUES (?,?,1,1,'{}',1,1,'','scanning',NULL,0)", (self.index, self.source))
            self.assertEqual(future.result(timeout=5), {self.workspace})
