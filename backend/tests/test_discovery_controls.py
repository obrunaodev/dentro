from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from app.discovery_provider import provider_websites
from app.discovery_rate import ProviderCoolingDown, reserve_provider, record_provider_response
from app.source_discovery import _find_websites
from platform_fixtures import seed_registry


class DiscoveryControlsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = LocalRepository(str(Path(folder.name) / 'discovery.db'))
        seed_registry(self.repo, folder.name)
        self.policy = json.loads((Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json').read_text())
        self.policy.update(official_directories=[], request_interval_seconds=0)
        self.provider = self.policy['providers'][0]
        self.target = {'kind': 'municipal', 'jurisdiction': 'municipal', 'branch': 'executive',
                       'state': 'AA', 'municipality_id': '1100001', 'initial_urls': []}
        env = patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder.name})
        env.start()
        self.addCleanup(env.stop)

    def test_state_batch_is_cached_and_filtered_for_each_municipality(self):
        rows = [{'website': {'value': 'https://first.example.org'}, 'municipalityCode': {'value': '1100001'},
                 'institution': {'value': 'entity-1'}},
                {'website': {'value': 'https://second.example.org'}, 'municipalityCode': {'value': '1100002'},
                 'institution': {'value': 'entity-2'}}]
        with patch('app.discovery_provider.fetch', return_value=json.dumps({'results': {'bindings': rows}}).encode()) as fetcher:
            first, _ = provider_websites(self.target, self.provider, 15, repo=self.repo)
            second, _ = provider_websites({**self.target, 'municipality_id': '1100002'}, self.provider, 15, repo=self.repo)
        self.assertEqual(fetcher.call_count, 1)
        self.assertEqual(first[0]['url'], 'https://first.example.org')
        self.assertEqual(second[0]['url'], 'https://second.example.org')

    def test_provider_slot_is_shared_by_host_and_repository_connections(self):
        reserve_provider(self.repo, self.provider, now=100)
        other = LocalRepository(self.repo.path)
        with self.assertRaises(ProviderCoolingDown) as error:
            reserve_provider(other, {**self.provider, 'id': 'another-provider-on-same-host'}, now=101)
        self.assertEqual(error.exception.retry_at, 160)
        reserve_provider(other, self.provider, now=160)

    def test_retry_after_is_respected_globally(self):
        host = reserve_provider(self.repo, self.provider, now=100)
        self.assertEqual(record_provider_response(self.repo, host, 429, '600', 'Too many requests', now=100), 700)
        with self.assertRaises(ProviderCoolingDown):
            reserve_provider(self.repo, self.provider, now=699)
        reserve_provider(self.repo, self.provider, now=700)

    def test_rate_limit_is_reported_without_another_http_request(self):
        failure = HTTPError(self.provider['url'], 429, 'Provider rate limit', {'Retry-After': '600'}, None)
        with patch('app.discovery_provider.fetch', side_effect=failure) as fetcher:
            _, _, errors = _find_websites(self.target, self.policy, self.repo)
            _, _, cooldown = _find_websites(self.target, self.policy, self.repo)
        self.assertEqual(fetcher.call_count, 1)
        self.assertEqual(errors[0]['http_status'], 429)
        self.assertIsInstance(errors[0]['retry_at'], int)
        self.assertEqual(cooldown[0]['error'], 'ProviderCoolingDown')

    def test_known_official_registry_site_works_without_a_provider(self):
        target = {**self.target, 'kind': 'state', 'jurisdiction': 'state', 'municipality_id': None}
        reserve_provider(self.repo, self.provider)
        with patch('app.discovery_provider.fetch', side_effect=AssertionError('Unexpected external lookup')):
            websites, _, errors = _find_websites(target, self.policy, self.repo)
        self.assertEqual(websites[0]['url'], 'https://publisher.example.org/journal')
        self.assertEqual(errors[0]['error'], 'ProviderCoolingDown')

    def test_directory_jobs_are_not_hidden_behind_the_locality_backlog(self):
        from app.discovery_registry import DiscoveryRegistry, discovery_job
        with self.repo.connection() as db:
            for number in range(105):
                db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES (?,?,'unresolved')",
                           (str(number), json.dumps({'kind': 'municipal'})))
            db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES ('directory',?,'unresolved')",
                       (json.dumps({'kind': 'directory'}),))
        self.assertEqual(DiscoveryRegistry(self.repo).due(1)[0], 'directory')
        self.assertEqual(discovery_job('directory', 'directory')[0], 'official_directory')

    def test_new_validator_retries_dead_jobs_once_then_respects_cooldown(self):
        from app.dispatcher import dispatch_discovery
        from app.job_queue import JobQueue
        from app.source_validation import VALIDATOR_VERSION
        queue = JobQueue(self.repo)
        with self.repo.connection() as db:
            db.execute("INSERT INTO source_validation_tasks(source_id) VALUES ('publisher_fixture')")
        key = 'source_validation:publisher_fixture'
        queue.enqueue('source_validation', key, {'source_id': 'publisher_fixture', 'validator_version': VALIDATOR_VERSION - 1})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE job_key=?", (key,))
        import time
        now = int(time.time())
        dispatch_discovery(self.repo, queue, now)
        self.assertEqual(queue.get(key)['state'], 'queued')
        self.assertEqual(queue.get(key)['payload']['validator_version'], VALIDATOR_VERSION)
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE job_key=?", (key,))
        dispatch_discovery(self.repo, queue, now)
        self.assertEqual(queue.get(key)['state'], 'dead')

    def test_failed_directory_job_recovers_after_its_cooldown(self):
        import time
        from app.dispatcher import dispatch_discovery
        from app.job_queue import JobQueue
        with self.repo.connection() as db:
            db.execute('INSERT INTO reference_datasets VALUES (?,?,?)',
                       ('discovery_policy.json', json.dumps(self.policy), 'test'))
            db.execute("INSERT INTO discovery_targets(id,payload,status) VALUES ('directory',?,'unresolved')",
                       (json.dumps({'kind': 'directory'}),))
        queue = JobQueue(self.repo)
        key = 'official-directory:directory'
        queue.enqueue('official_directory', key, {'target_id': 'directory'})
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead' WHERE job_key=?", (key,))
        now = int(time.time())
        dispatch_discovery(self.repo, queue, now)
        self.assertEqual(queue.get(key)['state'], 'dead')
        dispatch_discovery(self.repo, queue, now + self.policy['failure_retry_seconds'] + 1)
        self.assertEqual(queue.get(key)['state'], 'queued')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PostgresDiscoveryControlsTest(DiscoveryControlsTest):
    def setUp(self):
        import uuid
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        super().setUp()
        schema = 'test_discovery_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))
        with tempfile.TemporaryDirectory() as folder:
            seed_registry(self.repo, folder)

    def test_provider_slot_is_shared_by_host_and_repository_connections(self):
        from app.postgres import PostgresRepository
        reserve_provider(self.repo, self.provider, now=100)
        other = PostgresRepository(self.repo.database_url)
        with self.assertRaises(ProviderCoolingDown):
            reserve_provider(other, self.provider, now=101)
