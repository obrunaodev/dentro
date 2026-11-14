from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import tempfile
import unittest
from pathlib import Path

from app.job_queue import JobQueue
from app.research_workflow import request_research, select_research_sources, research_status, dispatch_research
from app.source_registry import SourceRegistry
from platform_fixtures import seed_registry, configure_owner


class ResearchWorkflowTest(unittest.TestCase):
    def test_stale_result_does_not_bypass_current_validator_failure_cooldown(self):
        from app.research_workflow import _queue_unreadable_sources
        from app.source_validation import VALIDATOR_VERSION
        entry = {**self.entry, 'definition': None, 'authority_status': 'seeded',
                 'protocol_validation': {'validator_version': VALIDATOR_VERSION - 1}}
        key = 'source_validation:' + entry['id']
        self.queue.enqueue('source_validation', key,
                           {'source_id': entry['id'], 'validator_version': VALIDATOR_VERSION})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE job_key=?", (key,))
        _queue_unreadable_sources(self.repo, [entry], False)
        self.assertEqual(self.queue.get(key)['state'], 'dead')
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET payload=? WHERE job_key=?",
                       (json.dumps({'source_id': entry['id'], 'validator_version': VALIDATOR_VERSION - 1}), key))
        _queue_unreadable_sources(self.repo, [entry], False)
        self.assertEqual(self.queue.get(key)['state'], 'queued')
        self.assertEqual(self.queue.get(key)['payload']['validator_version'], VALIDATOR_VERSION)

    def test_periodic_scope_research_includes_known_gazettes_and_respects_cooldown(self):
        import time
        from app.research_workflow import _prioritize_scope
        preferences = self.repo.get_region_preferences(self.owner)
        target = {'kind': 'state', 'jurisdiction': 'state', 'branch': preferences['branches'][0],
                  'state': preferences['states'][0]['code'], 'municipality_id': None}
        with self.repo.connection() as db:
            db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,'source_known')", ('known', json.dumps(target)))
        _prioritize_scope(self.repo, preferences, False)
        self.assertEqual(self.queue.get('discovery:known')['priority'], 50)
        claimed = self.queue.claim(['discovery']); self.queue.finish(claimed)
        with self.repo.connection() as db:
            db.execute('UPDATE discovery_targets SET next_check_at=? WHERE id=?', (int(time.time()) + 3600, 'known'))
        _prioritize_scope(self.repo, preferences, False)
        self.assertEqual(self.queue.get('discovery:known')['state'], 'succeeded')

    def test_periodic_research_retries_unreadable_sources_without_manual_refresh(self):
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry['definition'] = None
        registry.revise(entry, entry['revision'], 'unreadable_fixture')
        request_research(self.repo, self.owner)
        result = select_research_sources(self.repo, self.queue.claim(['research']))
        self.assertEqual(result['source_count'], 0)
        self.assertEqual(self.queue.claim(['source_validation'])['payload']['source_id'], entry['id'])

    def test_current_failed_reader_respects_retry_date(self):
        import time
        from app.source_validation import VALIDATOR_VERSION
        registry = SourceRegistry(self.repo)
        entry = registry.get(self.entry['id'])
        entry.update(definition=None, protocol_validation={'validator_version': VALIDATOR_VERSION, 'status': 'unsupported'})
        registry.revise(entry, entry['revision'], 'unreadable_fixture')
        with self.repo.connection() as db:
            db.execute('INSERT INTO source_validation_tasks(source_id,next_check_at) VALUES (?,?)',
                       (entry['id'], int(time.time()) + 3600))
        request_research(self.repo, self.owner)
        select_research_sources(self.repo, self.queue.claim(['research']))
        self.assertIsNone(self.queue.claim(['source_validation']))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = LocalRepository(str(Path(folder.name) / 'research.db'))
        self.entry = seed_registry(self.repo, folder.name)
        self.owner = configure_owner(self.repo, self.entry['definition'])
        self.repo.set_collection_sources(self.owner, [])
        self.queue = JobQueue(self.repo)

    def test_saved_scope_selects_sources_and_forces_crawler_without_manual_urls(self):
        request_research(self.repo, self.owner, force=True)
        job = self.queue.claim(['research'])
        result = select_research_sources(self.repo, job)
        self.queue.finish(job)
        self.assertEqual(result['source_count'], 1)
        self.assertEqual(self.repo.get_collection_sources(self.owner)[0]['registry_id'], self.entry['id'])
        self.assertEqual(len(self.repo.pending_collection_refreshes()), 1)
        self.assertEqual(research_status(self.repo, self.owner)['state'], 'succeeded')

    def test_new_location_replaces_previous_subscriptions(self):
        self.repo.set_collection_sources(self.owner, [self.entry['definition']])
        preferences = self.repo.get_region_preferences(self.owner)
        self.repo.set_region_preferences(self.owner, {**preferences, 'states': [{'code': 'BB', 'name': 'Other', 'cities': []}]})
        request_research(self.repo, self.owner)
        result = select_research_sources(self.repo, self.queue.claim(['research']))
        self.assertEqual(result['source_count'], 0)
        self.assertEqual(self.repo.get_collection_sources(self.owner), [])

    def test_pending_sources_are_sent_to_agent_not_activated(self):
        SourceRegistry(self.repo).discover({**self.entry, 'id': 'pending', 'url': 'https://publisher.example.org/candidate'})
        request_research(self.repo, self.owner)
        result = select_research_sources(self.repo, self.queue.claim(['research']))
        self.assertEqual(result['candidates_assessed'], 1)
        self.assertIsNotNone(self.queue.claim(['source_assessment']))
        self.assertEqual(len(self.repo.get_collection_sources(self.owner)), 1)

    def test_research_for_another_account_preserves_existing_selection(self):
        request_research(self.repo, self.owner)
        self.assertEqual(select_research_sources(self.repo, self.queue.claim(['research']))['source_count'], 1)
        previous = self.repo.get_collection_sources(self.owner)
        settings = self.repo.get_region_preferences(self.owner)
        other = self.repo.create_user('isolated-owner', 'testing')
        self.repo.set_region_preferences(other, {**settings, 'branches': ['legislative']})
        request_research(self.repo, other)
        self.assertEqual(select_research_sources(self.repo, self.queue.claim(['research']))['source_count'], 0)
        self.assertEqual(self.repo.get_collection_sources(self.owner), previous)
        self.assertEqual(self.repo.get_collection_sources(other), [])

    def test_other_accounts_scope_does_not_select_this_publisher(self):
        settings = self.repo.get_region_preferences(self.owner)
        other = self.repo.create_user('other-owner', 'testing')
        self.repo.set_region_preferences(other, {**settings, 'branches': ['legislative']})
        request_research(self.repo, other)
        self.assertEqual(select_research_sources(self.repo, self.queue.claim(['research']))['source_count'], 0)
        self.assertEqual(self.repo.get_collection_sources(self.owner), [])

    def test_ingestion_blocks_only_include_selected_sources_for_each_account(self):
        from app.collection import configured_targets
        from app.ingestion_routes import set_route
        self.repo.set_collection_sources(self.owner, [self.entry['definition']])
        source, = configured_targets(self.repo, self.owner)
        set_route(self.repo, 'source:' + source['id'], 'v2', 0, {'reason': 'test selection'})
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_dispatch_blocks VALUES (?,?,?)',
                       (source['id'], 'Listing requires a verified enumeration reader', 100))
            db.execute('INSERT INTO ingestion_dispatch_blocks VALUES (?,?,?)',
                       ('another-source', 'Publisher authority is unresolved or revoked', 101))
        other = self.repo.create_user('other-owner', 'testing')
        self.repo.set_region_preferences(other, self.repo.get_region_preferences(self.owner))
        result = research_status(self.repo, self.owner)['ingestion_blocks']
        self.assertEqual(result, [{'source_id': source['id'], 'label': source['label'], 'url': source['url'],
                                   'category': 'reader', 'checked_at': 100}])
        self.assertEqual(research_status(self.repo, other)['ingestion_blocks'], [])
        set_route(self.repo, 'source:' + source['id'], 'paused', 1, {'reason': 'test pause'})
        self.assertEqual(research_status(self.repo, self.owner)['ingestion_blocks'][0]['category'], 'route')
        set_route(self.repo, 'source:' + source['id'], 'legacy', 2, {'reason': 'test legacy'})
        self.assertEqual(research_status(self.repo, self.owner)['ingestion_blocks'], [])

    def test_incomplete_ingestion_issues_are_scoped_to_selected_sources(self):
        from app.collection import configured_targets
        from app.ingestion_routes import set_route
        self.repo.set_collection_sources(self.owner, [self.entry['definition']])
        source, = configured_targets(self.repo, self.owner)
        set_route(self.repo, 'source:' + source['id'], 'v2', 0, {'reason': 'test selection'})
        record = {'title': 'Publicação com identidade incompleta', 'url': 'https://publisher.example.org/journal/one'}
        with self.repo.connection() as db:
            db.execute('''INSERT INTO discovery_records(source_id,record_key,revision,kind,payload,outcome,budget,updated_at)
                VALUES (?, 'record',1,'unresolved',?,'inspection_incomplete','{}',100)''', (source['id'], json.dumps(record)))
            db.execute("INSERT INTO ingestion_inspection_evidence VALUES (?, 'record',1,'incomplete',?,101)",
                       (source['id'], json.dumps({'reason': 'inspection_identity_ambiguous'})))
            db.execute('INSERT INTO linked_resources(resource_key,source_id,url) VALUES (?,?,?)',
                       ('resource', source['id'], 'https://publisher.example.org/document.pdf'))
            db.execute('INSERT INTO ingestion_resource_refresh_gaps VALUES (?,?,?,?)',
                       (source['id'], 'resource', 'current_permission_unavailable', 102))
        result = research_status(self.repo, self.owner)['ingestion_issues']
        self.assertEqual(result['inspections']['total'], 1)
        self.assertEqual(result['inspections']['items'][0]['reason'], 'inspection_identity_ambiguous')
        self.assertEqual(result['file_refreshes']['total'], 1)
        self.assertEqual(result['file_refreshes']['items'][0]['url'], 'https://publisher.example.org/document.pdf')
        other = self.repo.create_user('unrelated-owner', 'testing')
        self.repo.set_region_preferences(other, self.repo.get_region_preferences(self.owner))
        empty = research_status(self.repo, other)['ingestion_issues']
        self.assertEqual((empty['inspections']['total'], empty['file_refreshes']['total']), (0, 0))

    def test_failed_candidate_batch_does_not_starve_later_candidates(self):
        registry = SourceRegistry(self.repo)
        for index in range(11):
            registry.discover({**self.entry, 'id': f'candidate-{index:02d}',
                               'url': f'https://publisher.example.org/candidate-{index:02d}'})
        request_research(self.repo, self.owner)
        job = self.queue.claim(['research'])
        self.assertEqual(select_research_sources(self.repo, job)['candidates_assessed'], 10)
        self.queue.finish(job)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE kind='source_assessment'")
        request_research(self.repo, self.owner)
        self.assertEqual(select_research_sources(self.repo, self.queue.claim(['research']))['candidates_assessed'], 1)
        self.assertIsNotNone(self.queue.claim(['source_assessment']))


    def test_new_preferences_are_not_delayed_by_the_old_jobs_cooldown(self):
        import time
        request_research(self.repo, self.owner)
        old = self.queue.claim(['research'])
        preferences = self.repo.get_region_preferences(self.owner)
        self.repo.set_region_preferences(self.owner, {**preferences, 'branches': ['legislative']})
        self.queue.cancel(old)
        self.assertEqual(len(dispatch_research(self.repo, self.queue, int(time.time()))), 1)
        latest = self.queue.claim(['research'])
        self.assertTrue(latest['payload']['force'])
        self.assertEqual(latest['payload']['preferences_updated_at'], self.repo.get_region_preferences(self.owner)['updated_at'])

    def test_verified_inventory_growth_does_not_hit_manual_source_input_limit(self):
        import copy
        from collectors.registry import validate_source
        rows = []
        for index in range(101):
            entry = copy.deepcopy(self.entry)
            entry['id'] = 'additional-' + str(index)
            entry['url'] += '?institution=' + str(index)
            entry['definition'] = validate_source({**entry['definition'], 'url': entry['url']})
            rows.append((entry['id'], entry['jurisdiction'], entry['branch'], entry['geography']['state'],
                         entry['geography']['municipality_id'], entry['url'], json.dumps(entry), 'test', 'seeded'))
        with self.repo.connection() as db:
            db.executemany("""INSERT INTO registry_sources
                (id,jurisdiction,branch,state,municipality_id,url,payload,updated_at,authority_status)
                VALUES (?,?,?,?,?,?,?,?,?)""", rows)
        request_research(self.repo, self.owner)
        result = select_research_sources(self.repo, self.queue.claim(['research']))
        self.assertEqual(result['source_count'], 102)
