from postgres_fixtures import PostgreSQLFixture as LocalRepository
import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.domain import Opportunity
from app.history_context import history_options, history_research
from app.snapshot import export_snapshot


def preferences(role='Analista de Sistemas'):
    return {'scopes': ['state'], 'branches': ['judiciary'], 'search_terms': ['concurso público'],
            'role_terms': [role], 'states': [{'code': 'MG', 'name': 'Minas Gerais', 'cities': []}]}


def source(label='Fonte do usuário', host='publisher.example.org'):
    return {'label': label, 'url': 'https://' + host + '/acts', 'adapter': 'html',
            'jurisdiction': 'state', 'branch': 'judiciary', 'role': 'gazette',
            'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
            'allowed_hosts': [host], 'path_prefix': '/acts', 'config': {}, 'enabled': True}


class HistoryContextTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = LocalRepository(str(Path(self.temp.name) / 'history.sqlite3'))
        self.alice = self.repo.create_user('alice', 'first')
        self.bob = self.repo.create_user('bob', 'second')
        for owner in (self.alice, self.bob):
            self.repo.set_region_preferences(owner, preferences())
            self.repo.set_collection_sources(owner, [source()])
        self.put_contest('focus', 'https://publisher.example.org/acts/focus.pdf')
        self.repo.save(self.alice, 'focus')
        self.repo.save(self.bob, 'focus')

    def put_contest(self, identity, url, observation_id=None, institution='Tribunal de exemplo'):
        self.repo.put_reviewed_opportunity(Opportunity(identity, 'Analista de Sistemas 2026', institution, 'state',
            'published', 'confirmed_it', 'MG', 'clt', 'concurso', url, observation_id,
            details={'branch': 'judiciary', 'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
                     'it_roles': [{'title': 'Analista de Sistemas', 'source_url': url, 'page': 1}]}))

    def focus(self):
        return next(item for item in self.repo.public_records() if item['id'] == 'focus')

    def test_current_owner_context_rehydrates_candidates_without_mutating_public_records(self):
        self.put_contest('older', 'https://publisher.example.org/acts/2024.pdf')
        self.put_contest('untrusted', 'https://unrelated.example.org/acts/2025.pdf')
        original = self.focus()
        before = copy.deepcopy(original)
        hydrated = history_research(self.repo, original, self.alice)
        self.assertEqual(hydrated['research_context']['role_terms'], ['Analista de Sistemas'])
        self.assertEqual(hydrated['source_definition']['role'], 'gazette')
        self.assertEqual({item['id'] for item in hydrated['history_candidates']}, {'focus', 'older'})
        self.assertTrue(all(item['research_context'] == hydrated['research_context'] for item in hydrated['history_candidates']))
        self.assertEqual(original, before)
        snapshot = export_snapshot(self.repo, str(Path(self.temp.name) / 'catalog.json'))
        self.assertNotIn('research_context', json.dumps(snapshot))
        self.assertNotIn('history_research_key', json.dumps(snapshot))
        self.assertNotIn('source_definition', json.dumps(snapshot))

    def test_explicit_user_never_inherits_another_subscribers_interests_or_hosts(self):
        self.repo.set_region_preferences(self.bob, preferences('Analista'))
        self.repo.set_collection_sources(self.bob, [source(host='another.example.org')])
        self.assertIsNone(history_research(self.repo, self.focus(), self.bob))
        self.repo.set_collection_sources(self.bob, [source()])
        bob = history_research(self.repo, self.focus(), self.bob)
        alice = history_research(self.repo, self.focus(), self.alice)
        self.assertEqual(bob['research_context']['role_terms'], ['Analista'])
        self.assertEqual(alice['research_context']['role_terms'], ['Analista de Sistemas'])
        self.assertNotEqual(bob['history_research_key'], alice['history_research_key'])

    def test_removed_disabled_unconfigured_and_unsubscribed_permissions_stop_history(self):
        self.repo.set_collection_sources(self.alice, [{**source(), 'enabled': False}])
        self.assertIsNone(history_research(self.repo, self.focus(), self.alice))
        self.repo.set_collection_sources(self.alice, [])
        self.assertIsNone(history_research(self.repo, self.focus(), self.alice))
        self.repo.set_collection_sources(self.alice, [source()])
        self.repo.set_region_preferences(self.alice, {'scopes': [], 'states': []})
        self.assertIsNone(history_research(self.repo, self.focus(), self.alice))
        self.repo.set_region_preferences(self.alice, preferences())
        self.repo.unsave(self.alice, 'focus')
        self.assertIsNone(history_research(self.repo, self.focus(), self.alice))

    def test_scheduler_selects_one_eligible_subscriber_and_rotates_key_after_unfollow(self):
        first = history_research(self.repo, self.focus())
        explicit = history_research(self.repo, self.focus(), self.alice)
        self.assertEqual(first['history_research_key'], explicit['history_research_key'])
        self.repo.unsave(self.alice, 'focus')
        second = history_research(self.repo, self.focus())
        self.assertNotEqual(first['history_research_key'], second['history_research_key'])
        self.repo.unsave(self.bob, 'focus')
        self.assertIsNone(history_research(self.repo, self.focus()))

    def test_changed_interests_change_scope_key_and_changed_source_bounds_revoke_unmatched_urls(self):
        first = history_research(self.repo, self.focus(), self.alice)
        self.repo.set_region_preferences(self.alice, preferences('Analista'))
        second = history_research(self.repo, self.focus(), self.alice)
        self.assertNotEqual(first['history_research_key'], second['history_research_key'])
        changed = {**source(), 'path_prefix': '/other'}
        self.repo.set_collection_sources(self.alice, [changed])
        self.assertIsNone(history_research(self.repo, self.focus(), self.alice))

    def test_bound_observation_rehydrates_external_document_provenance_using_current_owner_context(self):
        definition = self.repo.get_collection_sources(self.alice)[0]
        publication = 'https://publisher.example.org/acts/linked'
        document = 'https://documents.example.org/edital.pdf'
        run = self.repo.record_source_run('fixture-collection', {'source': 'fixture-collection', 'status': 'success',
            'checked_at': datetime.now(timezone.utc).isoformat(), 'observations': [{
                'url': publication, 'title': 'Edital', 'source_definition': definition,
                'research_context': {'states': [], 'search_terms': ['private other query'], 'role_terms': ['private other role']},
                'documents': [{'url': document, 'sha256': 'fixture', 'status': 'extracted', 'pages': []}]}]})
        observation = self.repo.source_observations(run)[0]['id']
        self.put_contest('external', document, observation)
        self.repo.save(self.alice, 'external')
        external = next(item for item in self.repo.public_records() if item['id'] == 'external')
        hydrated = history_research(self.repo, external, self.alice)
        self.assertIsNotNone(hydrated)
        self.assertEqual(hydrated['details']['diary_origin']['act_url'], publication)
        self.assertEqual(hydrated['research_context']['role_terms'], ['Analista de Sistemas'])
        self.assertNotIn('private other', json.dumps(hydrated))
        self.repo.set_collection_sources(self.alice, [source(host='another.example.org')])
        self.assertIsNone(history_research(self.repo, external, self.alice))

    def test_invalid_public_arguments_are_rejected(self):
        for focus in (None, {}, {'id': ''}, {'id': 1}):
            with self.subTest(focus=focus), self.assertRaises(ValueError):
                history_research(self.repo, focus)
        for owner in (True, 0, -1, '1'):
            with self.subTest(owner=owner), self.assertRaises(ValueError):
                history_research(self.repo, self.focus(), owner)

    def test_resume_uses_focused_run_payload_even_when_another_focus_overwrites_same_parent_queue(self):
        research = history_research(self.repo, self.focus(), self.alice)
        parent = 'https://publisher.example.org/acts/shared-landing'
        own_document = 'https://publisher.example.org/acts/own.pdf'
        other_document = 'https://publisher.example.org/acts/other.pdf'
        own_cursor = {'pending': [own_document], 'visited': [], 'inventory': [], 'banks': []}
        for identity, key, offset, document, cursor in (
                ('focus', research['history_research_key'], 8, own_document, own_cursor),
                ('another-focus', 'another-account-scope', 24, other_document,
                 {'pending': [other_document], 'visited': [], 'inventory': [], 'banks': []})):
            self.repo.record_source_run('history', {'source': 'history', 'status': 'partial',
                'checked_at': datetime.now(timezone.utc).isoformat(), 'focus_opportunity_id': identity,
                'history_research_key': key, 'sweep_complete': False, 'document_batch': {'next_offset': 0}, 'observations': [{
                    'url': parent, 'title': 'Arquivo', 'focus_opportunity_id': identity,
                    'linked_document_batch': {'next_offset': offset}, 'discovery_cursor': cursor,
                    'document_errors': [{'url': document, 'error': 'HTTP 503'}]}]},
                expected_checkpoint=self.repo.source_checkpoint('history'))
        previous = next(sweep for sweep in self.repo.history_sweeps() if sweep['focus_opportunity_id'] == 'focus')
        self.assertEqual(self.repo.linked_document_offsets('history')[parent], 24)
        options = history_options(self.repo, research, previous)
        self.assertEqual(options['linked_document_offsets'], {parent: 8})
        self.assertEqual(options['discovery_cursors'], {parent: own_cursor})
        self.assertEqual(set(options['document_retry_after']), {own_document})
        empty = {'document_retry_after': {}, 'linked_document_offsets': {}, 'discovery_cursors': {}}
        self.assertEqual(history_options(self.repo, {**research, 'history_research_key': 'changed-scope'}, previous), empty)
        self.assertEqual(history_options(self.repo, {**research, 'id': 'another-focus'}, previous), empty)
        self.assertEqual(history_options(self.repo, research, None), empty)
