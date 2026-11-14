from app.legacy_sqlite import LegacySQLiteRepository as LocalRepository
import json
import os
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path

from app.assessment import assess_observation, automatic_opportunity
from app.collection import configured_targets
from app.migrate_sqlite import migrate
from research_fixtures import configured_observation
from test_user_research import preferences, source


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ResearchPostgresTest(unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'test_research_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as db:
            db.execute('CREATE SCHEMA ' + schema)
        self.url = make_conninfo(base, options='-csearch_path=' + schema)
        self.repo = PostgresRepository(self.url)

    def test_account_sources_and_interests_survive_restart_without_cross_owner_access(self):
        from app.postgres import PostgresRepository
        alice = self.repo.create_user('alice', 'first')
        bob = self.repo.create_user('bob', 'second')
        self.repo.set_region_preferences(alice, preferences())
        self.repo.set_region_preferences(bob, preferences('BB', 'Estado Beta'))
        alice_sources = self.repo.set_collection_sources(alice, [source()])
        bob_sources = self.repo.set_collection_sources(bob, [source('BB', 'legislative')])
        original = self.repo.get_region_preferences(alice)
        restarted = PostgresRepository(self.url)
        self.assertEqual(restarted.get_collection_sources(alice), alice_sources)
        self.assertEqual(restarted.get_collection_sources(bob), bob_sources)
        self.assertEqual(restarted.get_region_preferences(alice), original)
        self.assertNotEqual(alice_sources[0]['id'], bob_sources[0]['id'])
        targets = configured_targets(restarted, alice)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0]['geography']['state'], 'AA')
        targets[0]['label'] = 'Changed only in the caller'
        self.assertEqual(restarted.get_collection_sources(alice), alice_sources)

    def test_invalid_source_update_is_atomic_and_refresh_requests_remain_owner_scoped(self):
        alice = self.repo.create_user('alice', 'first')
        bob = self.repo.create_user('bob', 'second')
        for user in (alice, bob):
            self.repo.set_region_preferences(user, preferences())
            self.repo.set_collection_sources(user, [source()])
        original = self.repo.get_collection_sources(alice)
        for invalid in ([source(), source()], [source('BB')], [source(branch='independent')]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.repo.set_collection_sources(alice, invalid)
            self.assertEqual(self.repo.get_collection_sources(alice), original)
        job = configured_targets(self.repo, alice)[0]['id']
        self.repo.queue_collection_refresh(alice, [job])
        self.repo.queue_collection_refresh(bob, [job])
        requests = self.repo.pending_collection_refreshes()
        self.assertEqual({item['user_id'] for item in requests}, {alice, bob})
        self.assertEqual({item['source_id'] for item in requests}, {job})
        self.repo.set_collection_sources(alice, [])
        self.assertEqual(self.repo.get_collection_sources(alice), [])
        self.assertEqual(self.repo.get_collection_sources(bob), original)

    def test_sqlite_migration_preserves_account_sources_preferences_and_queued_jobs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            sqlite = LocalRepository(str(root / 'development.sqlite3'))
            alice = sqlite.create_user('alice', 'first')
            sqlite.set_region_preferences(alice, preferences())
            expected_sources = sqlite.set_collection_sources(alice, [source()])
            expected_preferences = sqlite.get_region_preferences(alice)
            job = configured_targets(sqlite, alice)[0]['id']
            sqlite.queue_collection_refresh(alice, [job])
            expected_queue = sqlite.pending_collection_refreshes()
            counts = migrate(root / 'development.sqlite3', self.url, root, '/data')
        self.assertEqual(counts['user_collection_sources'], 1)
        self.assertEqual(counts['user_region_preferences'], 1)
        self.assertEqual(counts['collection_refresh_requests'], 1)
        self.assertEqual(self.repo.get_collection_sources(alice), expected_sources)
        self.assertEqual(self.repo.get_region_preferences(alice), expected_preferences)
        self.assertEqual(self.repo.pending_collection_refreshes(), expected_queue)
        self.assertEqual(configured_targets(self.repo, alice)[0]['id'], job)
        self.assertIsNotNone(self.repo.login('alice', 'first'))
        self.assertGreater(self.repo.create_user('bob', 'second'), alice)

    def test_canonical_publication_reuses_legacy_authorization_id_across_jobs(self):
        workbook = 'https://publisher.example.org/authorizations.xlsx'
        observation = configured_observation({'url': workbook, 'workbook_url': workbook,
            'sheet': 'Autorizações', 'row': 9, 'institution': 'Órgão Autorizado',
            'title': 'PORTARIA Nº 1, DE 1 DE NOVEMBRO DE 2026',
            'excerpt': 'Tipo: Concurso Público.'}, 'federal', 'authorization')
        observation['assessment'] = assess_observation('legacy-job', observation)
        with self.repo.connection() as db:
            run = db.execute('INSERT INTO source_runs(source_id,status,checked_at,result) VALUES (?,?,?,?)',
                ('legacy-job', 'partial', '2026-11-01T12:00:00Z', '{}')).lastrowid
            observed = db.execute('INSERT INTO source_observations(run_id,payload) VALUES (?,?) RETURNING rowid AS id',
                                  (run, json.dumps(observation))).fetchone()['id']
        item = automatic_opportunity('legacy-job', {**observation, 'id': observed})
        self.assertIsNotNone(item)
        self.repo.put_reviewed_opportunity(replace(item, id='legacy-authorization'), automatic=True)
        fresh = {key: value for key, value in observation.items() if key != 'assessment'}
        self.repo.record_source_run('new-account-job', {'source': 'new-account-job', 'status': 'partial',
            'checked_at': '2026-11-02T12:00:00Z', 'observations': [fresh]})
        self.assertEqual([item['id'] for item in self.repo.catalog()], ['legacy-authorization'])
        self.assertEqual(len(self.repo.opportunity_observations('legacy-authorization')), 2)
        self.repo.record_source_run('new-account-job', {'source': 'new-account-job', 'status': 'partial',
            'checked_at': '2026-11-02T12:01:00Z', 'observations': [{**fresh, 'row': 10}]})
        self.assertEqual(len(self.repo.catalog()), 2)


if __name__ == '__main__':
    unittest.main()
