import os
import tempfile
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from app.job_queue import JobQueue, LeaseLost
from platform_fixtures import seed_registry


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PlatformPostgresTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        schema = 'platform_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.url = make_conninfo(base, options=f'-csearch_path={schema}')
        self.repo = PostgresRepository(self.url)
        self.queue = JobQueue(self.repo)

    def test_parallel_consumers_claim_distinct_rows(self):
        for index in range(30):
            self.queue.enqueue('coverage', str(index), {})
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(lambda _: self.queue.claim(['coverage']), range(30)))
        self.assertEqual(len({job['id'] for job in jobs}), 30)
        self.assertEqual(len({job['lease_token'] for job in jobs}), 30)

    def test_skip_locked_does_not_wait_for_a_job_locked_by_another_transaction(self):
        self.queue.enqueue('coverage', 'locked', {}, priority=100)
        self.queue.enqueue('coverage', 'available', {})
        with self.repo.connection() as db:
            db.execute("SELECT id FROM worker_jobs WHERE job_key='locked' FOR UPDATE")
            with ThreadPoolExecutor(max_workers=1) as pool:
                job = pool.submit(self.queue.claim, ['coverage']).result(timeout=3)
        self.assertEqual(job['job_key'], 'available')

    def test_expired_owner_cannot_commit_evidence_after_reclamation(self):
        self.queue.enqueue('collection', 'fenced', {})
        old = self.queue.claim(['collection'])
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (old['id'],))
        current = self.queue.claim(['collection'])
        result = {'status': 'partial', 'checked_at': '2026-10-31T00:00:00Z', 'observations': []}
        with self.assertRaises(LeaseLost):
            self.repo.record_source_run('fixture', result, job_lease=old)
        self.assertEqual(self.repo.source_runs(), [])
        self.repo.record_source_run('fixture', result, job_lease=current)
        self.queue.finish(current)

    def test_registry_candidates_require_review_on_postgres(self):
        from app.source_registry import SourceRegistry
        with tempfile.TemporaryDirectory() as folder:
            entry = seed_registry(self.repo, folder)
        registry = SourceRegistry(self.repo)
        candidate = {**entry, 'id': 'candidate', 'url': 'https://publisher.example.org/other'}
        self.assertTrue(registry.discover(candidate))
        self.assertNotIn('candidate', registry.due())
        self.assertEqual(registry.summary()['pending_candidates'], 1)
        current = registry.pending()[0]
        current['authority_status'] = 'approved'
        registry.revise(current, 1, 'review')
        self.assertIn('candidate', registry.due())
        self.assertEqual(registry.get('candidate')['revision'], 2)

    def test_configured_directory_detail_is_idempotent_on_postgres(self):
        from app.institution_inventory import discover_directory
        from app.source_registry import SourceRegistry
        definition = {'id': 'fixture', 'url': 'https://directory.gov.br/', 'entry_tag': 'h3',
            'branch': 'judiciary', 'jurisdiction': 'federal', 'exclude_labels': '^$', 'detail_pages': True,
            'detail_reader': {'scope_tag': 'article', 'scope_class': 'institution', 'identity_tag': 'h1',
                              'website_label': 'Site institucional'}}
        pages = {definition['url']: b'<h3><a href="/court">Court Example</a></h3>',
            'https://directory.gov.br/court': b'<article class="institution"><h1>Court Example</h1><a href="https://court.example.org/">Site institucional</a></article>'}
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
            seed_registry(self.repo, folder)
            self.queue.enqueue('official_directory', 'directory', {})
            lease = self.queue.claim(['official_directory'])
            policy = {'official_directories': [definition], 'request_timeout_seconds': 5, 'max_pages': 3}
            with patch('app.institution_inventory.fetch', side_effect=lambda url, **kwargs: pages[url]):
                first = discover_directory(self.repo, {'directory_id': 'fixture'}, policy, lease)
                second = discover_directory(self.repo, {'directory_id': 'fixture'}, policy, lease, first)
            self.assertEqual(first['candidate_ids'], second['candidate_ids'])
            candidate = SourceRegistry(self.repo).get(first['candidate_ids'][0])
            self.assertEqual(candidate['url'], 'https://court.example.org/')
            self.assertEqual(candidate['authority_status'], 'pending')
            self.assertEqual(candidate['revision'], 1)

    def test_coverage_configured_request_and_stale_lease_on_postgres(self):
        from app.coverage_worker import check_source
        from app.source_registry import SourceRegistry
        with tempfile.TemporaryDirectory() as folder:
            entry = seed_registry(self.repo, folder)
            registry = SourceRegistry(self.repo)
            current = registry.get(entry['id'])
            current['definition'] = {**current['definition'], 'adapter': 'json', 'config': {
                'request': {'query': {'date': '{publication_date}'}}, 'date_partition': 'day',
                'items_path': 'items', 'fields': {'title': 'title', 'url': 'url'}}}
            registry.revise(current, current['revision'], 'fixture')
            self.queue.enqueue('coverage', 'coverage-postgres', {})
            stale = self.queue.claim(['coverage'])
            with self.repo.connection() as db:
                db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (stale['id'],))
            active = self.queue.claim(['coverage'])
            def response(url, **kwargs):
                self.assertIn('?date=', url)
                return b'{"items": []}'
            with patch('app.coverage_worker.fetch', side_effect=response), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
                with self.assertRaises(LeaseLost):
                    check_source(self.repo, entry['id'], stale)
                result = check_source(self.repo, entry['id'], active)
            self.assertEqual(result['status'], 'reachable')
            self.assertFalse(registry.get(entry['id'])['endpoint_verification']['historical_coverage_verified'])

    def test_coverage_form_and_spreadsheet_on_postgres(self):
        from app.coverage_worker import check_source
        from app.source_registry import SourceRegistry
        from test_durable_workers import DurableWorkerTest
        from urllib.parse import parse_qs
        with tempfile.TemporaryDirectory() as folder:
            entry = seed_registry(self.repo, folder)
            registry = SourceRegistry(self.repo)
            source = registry.get(entry['id'])
            source['definition'] = {**source['definition'], 'adapter': 'form', 'config': {
                'form': {'id': 'search', 'fields': {'from': '{from_date_br}', 'to': '{to_date_br}'},
                         'event_parameter': 'event', 'submit_value': 'find', 'date_column': 0,
                         'title_column': 1, 'date_kind': 'publication'}}}
            registry.revise(source, source['revision'], 'fixture')
            self.queue.enqueue('coverage', 'form-pg', {})
            def response(url, data=None, **options):
                fields = parse_qs(data.decode()) if data else {}
                start, end = fields.get('from', [''])[0], fields.get('to', [''])[0]
                return (f'<form id="search" action="/journal"><input name="state" value="secret">'
                        f'<input name="from" value="{start}"><input name="to" value="{end}">'
                        '<button name="find">Find</button></form>').encode()
            with patch('app.coverage_worker.fetch', side_effect=response), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
                result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
            self.assertEqual(result['status'], 'reachable')
            self.assertNotIn('secret', str(registry.get(entry['id'])['endpoint_verification']))
            source = registry.get(entry['id'])
            source['definition'] = {**source['definition'], 'adapter': 'spreadsheet', 'config': {
                'sheet': 'Publications', 'fields': {'title': 'Title', 'url': 'URL'}}}
            registry.revise(source, source['revision'], 'fixture')
            self.queue.enqueue('coverage', 'spreadsheet-pg', {})
            workbook = DurableWorkerTest._health_workbook(['Title', 'URL'])
            with patch('app.coverage_worker.fetch', return_value=workbook), patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
                result = check_source(self.repo, entry['id'], self.queue.claim(['coverage']))
            self.assertEqual(result['status'], 'reachable')
            self.assertFalse(registry.get(entry['id'])['endpoint_verification']['historical_coverage_verified'])

    def test_source_review_pagination_and_authority_decisions_use_postgres(self):
        from app.source_registry import SourceRegistry
        from app.source_review import review_page, decide_source
        with tempfile.TemporaryDirectory() as folder:
            entry = seed_registry(self.repo, folder)
        registry = SourceRegistry(self.repo)
        registry.discover({**entry, 'id': 'candidate', 'url': 'https://publisher.example.org/new'})
        page = review_page(self.repo, query='publisher')
        self.assertEqual(page['items'][0]['id'], 'candidate')
        decision = {'action': 'approve', 'note': 'Official link checked', 'institution': 'Publisher',
            'identity_confirmed': True, 'evidence_url': 'https://publisher.example.org/official',
            'jurisdiction': 'state', 'branch': 'executive', 'state': 'AA', 'municipality_id': None}
        actor = {'id': self.repo.create_user('reviewer', 'testing', 'admin'), 'username': 'reviewer'}
        current = decide_source(self.repo, 'candidate', 1, decision, actor)
        self.assertEqual(current['authority_status'], 'approved')
        self.assertIsNone(current['definition'])
        self.assertFalse(review_page(self.repo, authority='approved')['items'][0]['collector_ready'])
        registry.discover({**entry, 'id': 'municipal-candidate', 'url': 'https://publisher.example.org/city',
            'jurisdiction': 'municipal', 'definition': None,
            'geography': {'jurisdiction': 'municipal', 'state': 'AA', 'municipality_id': '1100001'}})
        self.assertEqual(review_page(self.repo, query='Fixture city')['items'][0]['id'], 'municipal-candidate')

    def test_production_vocabulary_and_registry_read_database_without_json_files(self):
        from app.source_registry import SourceRegistry
        from reference_data import generic_role_terms
        with tempfile.TemporaryDirectory() as folder:
            seed_registry(self.repo, folder)
        with patch.dict('os.environ', {'DATABASE_URL': self.url}), patch.object(Path, 'read_text', side_effect=AssertionError('Seed read')):
            self.assertIn('Analista', generic_role_terms())
            self.assertEqual(SourceRegistry(self.repo).summary()['sources'], 1)

    def test_discovery_targets_attempt_history_and_validation_use_postgres(self):
        import json
        from app.bootstrap_discovery import initialize_discovery
        from app.discovery_registry import DiscoveryRegistry
        from app.source_discovery import discover_target
        from app.source_registry import SourceRegistry
        from app.source_validation import validate_candidate
        with tempfile.TemporaryDirectory() as folder:
            entry = seed_registry(self.repo, folder)
            policy = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json').read_text())
            policy['request_interval_seconds'] = 0
            path = Path(folder) / 'discovery_policy.json'
            path.write_text(json.dumps(policy))
            initialize_discovery(self.repo, path)
            target_id = 'municipal:1100001:executive'
            self.queue.enqueue('discovery', 'discovery', {'target_id': target_id})
            job = self.queue.claim(['discovery'])
            with patch('app.discovery_provider.fetch', return_value=b'{"results":{"bindings":[]}}'), \
                    patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
                self.assertEqual(discover_target(self.repo, target_id, job)['status'], 'unresolved')
            self.queue.finish(job)
            self.assertEqual(DiscoveryRegistry(self.repo).get(target_id)['attempts'], 1)
            registry = SourceRegistry(self.repo)
            registry.discover({**entry, 'id': 'new-candidate', 'url': 'https://publisher.example.org/new'})
            self.queue.enqueue('source_validation', 'validation', {'source_id': 'new-candidate'})
            job = self.queue.claim(['source_validation'])
            with patch('app.source_validation.fetch', return_value=b'<script src="app.js"></script>'), \
                    patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
                self.assertEqual(validate_candidate(self.repo, 'new-candidate', job)['status'], 'unsupported')
            self.queue.finish(job)
            self.assertIsNone(registry.get('new-candidate')['definition'])


    def test_automatic_research_selection_and_refresh_use_postgres(self):
        from platform_fixtures import configure_owner
        from app.research_workflow import request_research, select_research_sources
        with tempfile.TemporaryDirectory() as folder:
            entry = seed_registry(self.repo, folder)
        owner = configure_owner(self.repo, entry['definition'])
        self.repo.set_collection_sources(owner, [])
        request_research(self.repo, owner, force=True)
        job = self.queue.claim(['research'])
        self.assertEqual(select_research_sources(self.repo, job)['source_count'], 1)
        self.queue.finish(job)
        self.assertEqual(self.repo.get_collection_sources(owner)[0]['registry_id'], entry['id'])
        self.assertEqual(len(self.repo.pending_collection_refreshes()), 1)
