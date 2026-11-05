import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from app.collection import configured_targets
from app.dispatcher import dispatch
from app.ingestion_routes import RouteChanged, set_route
from app.ingestion_source_owner import source_owner
from app.ingestion_storage import transaction
from app.job_queue import verify_lease
from app.research_workflow import research_status
from app.source_registry import SourceRegistry
from platform_fixtures import configure_owner
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class SourceOwnerAssertions:
    prepare = AdmissionAssertions.prepare

    def selection(self):
        self.prepare()
        owner = configure_owner(self.repo, {**self.entry['definition'], 'registry_id': self.entry['id']})
        target, = configured_targets(self.repo)
        self.assertNotEqual(target['id'], self.source)
        return owner, target

    def test_scheduler_adopts_new_account_query_of_an_activated_channel(self):
        _, target = self.selection()
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '0'}):
            dispatch(self.repo)
            dispatch(self.repo)
        with self.repo.connection() as db:
            route = db.execute('SELECT * FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone()
            self.assertIsNotNone(route, 'A selected query must inherit its verified activated publisher channel')
            self.assertEqual((route['mode'], route['epoch']), ('v2', 1))
            receipt = json.loads(route['receipt'])
            self.assertEqual(receipt['method'], 'verified_channel_alias')
            self.assertEqual(receipt['registry_id'], self.entry['id'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_listing_requests WHERE source_id=?', (target['id'],)).fetchone()[0], 2)
            self.assertIsNone(db.execute('SELECT id FROM worker_jobs WHERE job_key=?', ('collection:' + target['id'],)).fetchone())
            self.assertIsNone(db.execute('SELECT reason FROM ingestion_dispatch_blocks WHERE source_id=?', (target['id'],)).fetchone())

    def test_changed_user_research_keeps_the_same_verified_channel_owner(self):
        owner, first = self.selection()
        self.assertEqual(source_owner(self.repo, first['id'], first), 'v2')
        preferences = self.repo.get_region_preferences(owner)
        preferences['role_terms'] = ['Informática']
        self.repo.set_region_preferences(owner, preferences)
        second, = configured_targets(self.repo)
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(source_owner(self.repo, second['id'], second), 'v2')
        with self.repo.connection() as db:
            channels = db.execute('SELECT DISTINCT channel_id FROM ingestion_channel_aliases WHERE source_id IN (?,?)',
                (first['id'], second['id'])).fetchall()
        self.assertEqual(len(channels), 1)

    def test_unactivated_channel_is_visible_and_automatically_recovers_after_its_owner_is_activated(self):
        owner, target = self.selection()
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'isolated channel awaiting cutover'})
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '0'}):
            dispatch(self.repo)
        status = research_status(self.repo, owner)
        self.assertEqual(len(status['ingestion_blocks']), 1)
        self.assertEqual(status['ingestion_blocks'][0]['source_id'], target['id'])
        self.assertEqual(status['ingestion_blocks'][0]['category'], 'route')
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT id FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone())
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_listing_requests WHERE source_id=?', (target['id'],)).fetchone()[0], 0)
        set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'isolated verified channel activation'})
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '0'}):
            dispatch(self.repo)
        self.assertEqual(research_status(self.repo, owner)['ingestion_blocks'], [])

    def test_explicit_paused_legacy_or_shadow_routes_are_not_overwritten(self):
        _, target = self.selection()
        for epoch, mode in enumerate(('paused', 'legacy', 'shadow')):
            set_route(self.repo, 'source:' + target['id'], mode, epoch, {'reason': 'isolated explicit source owner'})
            self.assertEqual(source_owner(self.repo, target['id'], target), 'blocked')
            with self.repo.connection() as db:
                row = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone()
                self.assertEqual((row['mode'], row['epoch']), (mode, epoch + 1))

    def test_a_revoked_publisher_cannot_lend_its_activated_alias(self):
        _, target = self.selection()
        entry = SourceRegistry(self.repo).get(self.source)
        entry['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(entry, entry['revision'], 'isolated authority revocation')
        self.assertEqual(source_owner(self.repo, target['id'], target), 'blocked')
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT id FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone())

    def test_a_stale_recipe_does_not_inherit_the_publishers_owner(self):
        _, target = self.selection()
        stale = {**target, 'config': {**target['config'], 'acquisition_terms': ['different acquisition rule']}}
        self.assertEqual(source_owner(self.repo, target['id'], stale), 'blocked')
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT id FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone())

    def test_unrelated_registry_identity_cannot_borrow_a_matching_host(self):
        _, target = self.selection()
        self.assertEqual(source_owner(self.repo, target['id'], {**target, 'registry_id': 'unregistered-publisher'}), 'blocked')

    def test_an_existing_different_institution_on_the_same_host_cannot_inherit(self):
        self.selection()
        from app.ingestion_authority import publisher_scope
        from collectors.registry import validate_source
        registry = SourceRegistry(self.repo)
        namespace = 'https://publisher.example.org/another-institution'
        definition = {**self.entry['definition'], 'url': namespace, 'path_prefix': '/another-institution'}
        candidate = {**self.entry, 'id': 'another-institution', 'url': namespace, 'definition': None}
        self.assertTrue(registry.discover(candidate))
        candidate = registry.get(candidate['id'])
        candidate.update(authority_status='approved', definition=definition,
            authority_review={'reviewer_id': 1, 'evidence_url': namespace, 'verified_namespace': namespace,
                              'verified_scope': publisher_scope(candidate), 'verified_institution': 'Outra instituição'})
        registry.revise(candidate, candidate['revision'], 'synthetic independent publisher')
        selected = {**validate_source(definition), 'registry_id': candidate['id']}
        self.assertEqual(source_owner(self.repo, selected['id'], selected), 'blocked')
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT id FROM ingestion_routes WHERE id=?', ('source:' + selected['id'],)).fetchone())

    def test_shared_pause_blocks_new_aliases_without_creating_an_owner(self):
        _, target = self.selection()
        set_route(self.repo, 'shared-resources', 'paused', 1, {'reason': 'isolated shared pause'})
        self.assertEqual(source_owner(self.repo, target['id'], target), 'blocked')
        with self.repo.connection() as db:
            self.assertIsNone(db.execute('SELECT id FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone())

    def test_control_jobs_keep_v2_fences_without_authorizing_legacy_collection(self):
        self.prepare()
        for kind in ('coverage', 'source_validation', 'source_assessment', 'source_repair'):
            self.assertIsNotNone(self.queue.enqueue(kind, kind + '-fixture', {'source_id': self.source}))
            job = self.queue.claim([kind])
            self.assertEqual(job['payload']['_ingestion_fence']['protocol'], 'v2')
            with transaction(self.repo) as db:
                verify_lease(db, job)
        self.assertIsNone(self.queue.enqueue('collection', 'forbidden-legacy', {'source_id': self.source}))


class SourceOwnerSqliteTest(SourceOwnerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class SourceOwnerPostgresTest(SourceOwnerAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_concurrent_alias_inheritance_creates_one_epoch(self):
        _, target = self.selection()
        with ThreadPoolExecutor(max_workers=4) as workers:
            modes = list(workers.map(lambda _: source_owner(self.repo, target['id'], target), range(4)))
        self.assertEqual(modes, ['v2'] * 4)
        with self.repo.connection() as db:
            row = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', ('source:' + target['id'],)).fetchone()
            self.assertEqual((row['mode'], row['epoch']), ('v2', 1))
