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
