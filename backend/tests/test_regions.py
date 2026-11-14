from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import importlib.util
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch

from app.regions import IBGEDirectory, RegionDirectoryError, matches_regions, region_match, validate_preferences


def preferences(scopes=None):
    return {'scopes': scopes if scopes is not None else ['federal', 'state', 'municipal'],
            'branches': ['executive', 'legislative', 'judiciary', 'independent'],
            'search_terms': ['concurso público'], 'role_terms': ['Analista de Tecnologia da Informação'],
            'states': [{'code': 'MG', 'name': 'Minas Gerais',
                        'cities': [{'id': '3106200', 'name': 'Belo Horizonte'}]}]}


class RegionValidationTest(unittest.TestCase):
    def test_limits_and_duplicates_are_rejected(self):
        invalid = [
            {'scopes': ['state'], 'states': [{'code': code, 'cities': []} for code in ('MG', 'SP', 'RJ', 'ES')]},
            {'scopes': ['municipal'], 'states': [{'code': 'MG', 'cities': [
                {'id': identifier} for identifier in ('3106200', '3170206', '3136702', '3127701')]}]},
            {'scopes': ['state'], 'states': [{'code': 'MG', 'cities': []}] * 2},
            {'scopes': ['state', 'state'], 'states': [{'code': 'MG', 'cities': []}]},
            {'scopes': ['municipal'], 'states': [{'code': 'MG', 'cities': []}]},
            {'scopes': ['federal'], 'states': []},
            {'scopes': ['municipal'], 'states': [{'code': 'MG', 'cities': [{'id': '3106200'}] * 2}]},
            {'scopes': ['municipal'], 'states': [{'code': 'MG', 'cities': [{'id': 3106200}]}]},
        ]
        for payload in invalid:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                validate_preferences(payload)
        self.assertEqual(validate_preferences({'scopes': [], 'states': []}), {'scopes': [], 'states': []})

    def test_canonical_jurisdictions_match_without_location_aliases_or_institution_name_guessing(self):
        configured = preferences()
        for item in ({'jurisdiction': 'state', 'details': {'geography': {'jurisdiction': 'state', 'state': 'MG'}}},
                     {'jurisdiction': 'municipal', 'details': {'geography': {
                         'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': '3106200'}}},
                     {'jurisdiction': 'federal', 'workplace': 'MG'}):
            with self.subTest(item=item):
                self.assertTrue(matches_regions(item, configured))
        for item in ({'jurisdiction': 'mg'}, {'jurisdiction': 'bh'},
                     {'jurisdiction': 'state', 'institution': 'Governo de Minas Gerais'},
                     {'jurisdiction': 'state', 'state_code': 'SP'},
                     {'jurisdiction': 'municipal', 'state_code': 'MG', 'municipality_id': '3170206'},
                     {'jurisdiction': 'federal', 'workplace': 'DF'}):
            with self.subTest(item=item):
                self.assertFalse(matches_regions(item, configured))

    def test_research_requires_explicit_powers_and_terms_before_configuration_is_active(self):
        payload = preferences()
        for field in ('branches', 'search_terms', 'role_terms'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                validate_preferences({**payload, field: []}, require_research=True)
        for invalid in ({'branches': ['unknown']}, {'branches': ['judiciary', 'judiciary']},
                        {'search_terms': ['same', ' SAME ']}, {'role_terms': ['']}, {'search_terms': [123]}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                validate_preferences({**payload, **invalid}, require_research=True)
        selected = {**payload, 'branches': ['judiciary']}
        item = {'jurisdiction': 'state', 'state_code': 'MG', 'branch': 'legislative'}
        self.assertFalse(matches_regions(item, selected))
        self.assertTrue(matches_regions({**item, 'branch': 'judiciary'}, selected))

    def test_federal_workplaces_are_evidence_based_and_unknown_authorizations_are_labelled(self):
        self.assertTrue(matches_regions({'jurisdiction': 'federal', 'workplace': 'Minas Gerais'}, preferences()))
        self.assertTrue(matches_regions({'jurisdiction': 'federal', 'workplaces': [{'state_code': 'MG'}]}, preferences()))
        authorized = {'jurisdiction': 'federal', 'status': 'authorized', 'workplace': None}
        self.assertEqual(region_match(authorized, preferences()), {'matches': True, 'location_unconfirmed': True})
        self.assertEqual(region_match({**authorized, 'status': 'published'}, preferences()),
                         {'matches': False, 'location_unconfirmed': False})
        self.assertFalse(matches_regions(authorized, preferences(['state'])))
        self.assertFalse(matches_regions({'jurisdiction': 'mg'}, {'scopes': [], 'states': []}))


class IBGEDirectoryTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = IBGEDirectory(self.temp.name)
        self.calls = []

    def response(self, request, **arguments):
        from io import BytesIO
        self.calls.append(request.full_url)
        payload = ([{'id': 31, 'sigla': 'MG', 'nome': 'Minas Gerais'},
                    {'id': 33, 'sigla': 'RJ', 'nome': 'Rio de Janeiro'}]
                   if '/estados?' in request.full_url else [{'id': 3106200, 'nome': 'Belo Horizonte'}])
        response = BytesIO(json.dumps(payload).encode())
        response.headers = {}
        return response

    def test_ids_are_resolved_to_official_names_and_cached_across_instances(self):
        submitted = {**preferences(['municipal']), 'states': [{'code': 'MG', 'name': 'wrong',
                    'cities': [{'id': '3106200', 'name': 'wrong'}]}]}
        with patch('app.regions.urlopen', side_effect=self.response):
            self.assertEqual(self.directory.preferences(submitted), preferences(['municipal']))
            reloaded = IBGEDirectory(self.temp.name)
            self.assertEqual(reloaded.preferences(submitted), preferences(['municipal']))
        self.assertEqual(len(self.calls), 2)
        self.assertTrue(all(url.startswith('https://servicodados.ibge.gov.br/api/v1/localidades/') for url in self.calls))

    def test_city_in_another_state_is_rejected(self):
        with patch('app.regions.urlopen', side_effect=self.response), self.assertRaises(ValueError):
            self.directory.preferences({**preferences(['municipal']), 'states': [
                {'code': 'MG', 'cities': [{'id': '3304557'}]}]})

    def test_expired_verified_cache_survives_network_failure(self):
        with patch('app.regions.urlopen', side_effect=self.response):
            expected = self.directory.states()
        path = Path(self.temp.name) / 'states.json'
        payload = json.loads(path.read_text())
        payload['fetched_at'] = 0
        path.write_text(json.dumps(payload))
        with patch('app.regions.urlopen', side_effect=URLError('offline')):
            self.assertEqual(self.directory.states(), expected)

    def test_malformed_external_or_cached_data_is_not_trusted(self):
        from io import BytesIO
        path = Path(self.temp.name) / 'states.json'
        path.write_text(json.dumps({'fetched_at': 99999999999, 'items': [{'id': 31}]}))
        response = BytesIO(b'{"not":"a directory"}')
        response.headers = {}
        with patch('app.regions.urlopen', return_value=response):
            with self.assertRaises(RegionDirectoryError):
                self.directory.states()

    def test_gzip_directory_response_is_decoded_before_validation(self):
        import gzip
        from io import BytesIO
        payload = [{'id': 31, 'sigla': 'MG', 'nome': 'Minas Gerais'}]
        response = BytesIO(gzip.compress(json.dumps(payload).encode()))
        response.headers = {'Content-Encoding': 'gzip'}
        with patch('app.regions.urlopen', return_value=response):
            self.assertEqual(self.directory.states(), [{'id': '31', 'code': 'MG', 'name': 'Minas Gerais'}])


class RegionPersistenceChecks:
    def test_preferences_are_owner_scoped_and_can_be_cleared(self):
        alice = self.repo.create_user('alice', 'first')
        bob = self.repo.create_user('bob', 'second')
        self.assertFalse(self.repo.get_region_preferences(alice)['configured'])
        saved = self.repo.set_region_preferences(alice, preferences())
        self.assertTrue(saved['configured'])
        self.assertIsNotNone(saved['updated_at'])
        self.assertEqual(self.repo.get_region_preferences(alice), saved)
        self.assertEqual(self.repo.get_region_preferences(bob)['states'], [])
        self.assertEqual(self.repo.get_region_preferences(bob)['branches'], [])
        self.assertEqual(self.repo.get_region_preferences(bob)['search_terms'], [])
        self.assertEqual(self.repo.get_region_preferences(bob)['role_terms'], [])
        self.assertEqual(self.repo.active_region_preferences()[0]['user_id'], alice)
        self.repo.set_region_preferences(alice, {'scopes': [], 'states': []})
        self.assertEqual(self.repo.active_region_preferences(), [])
        with self.assertRaises(ValueError):
            self.repo.set_region_preferences(bob, {'scopes': ['state'], 'states': []})

    def test_source_definitions_are_owner_scoped_persistent_and_validated_against_research(self):
        alice = self.repo.create_user('alice', 'first')
        bob = self.repo.create_user('bob', 'second')
        source = {'label': 'Fonte submetida', 'url': 'https://publisher.example.org/publications', 'adapter': 'html',
                  'jurisdiction': 'municipal', 'branch': 'judiciary', 'role': 'gazette',
                  'geography': {'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': '3106200'},
                  'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/', 'config': {}, 'enabled': True}
        with self.assertRaises(ValueError):
            self.repo.set_collection_sources(alice, [source])
        self.repo.set_region_preferences(alice, preferences())
        saved = self.repo.set_collection_sources(alice, [source])
        self.assertTrue(saved[0]['id'].startswith('source_'))
        self.assertEqual(self.repo.get_collection_sources(alice), saved)
        self.assertEqual(self.repo.get_collection_sources(bob), [])
        with self.assertRaises(ValueError):
            self.repo.set_collection_sources(alice, [{**source, 'geography': {**source['geography'], 'municipality_id': '3170206'}}])
        self.assertEqual(self.repo.get_collection_sources(alice), saved)
        self.repo.set_collection_sources(alice, [])
        self.assertEqual(self.repo.get_collection_sources(alice), [])

    def test_forced_refresh_is_durable_and_newer_requests_remain_pending(self):
        alice = self.repo.create_user('alice', 'first')
        bob = self.repo.create_user('bob', 'second')
        self.repo.queue_collection_refresh(alice, ['dou', 'dou', 'state:MG'])
        self.assertEqual(len(self.repo.pending_collection_refreshes()), 2)
        through = self.repo.pending_collection_refreshes()[0]['requested_at']
        self.repo.queue_collection_refresh(bob, ['dou'])
        self.repo.complete_collection_refresh('dou', through)
        remaining = self.repo.pending_collection_refreshes()
        self.assertEqual({(item['user_id'], item['source_id']) for item in remaining},
                         {(alice, 'state:MG'), (bob, 'dou')})
        self.repo.queue_collection_refresh(alice, ['dou'])
        self.assertEqual(len(self.repo.pending_collection_refreshes()), 3)


class RegionSQLiteTest(RegionPersistenceChecks, unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'regions.sqlite3'
        self.repo = LocalRepository(str(self.path))

    def test_preferences_persist_after_reopening_repository(self):
        owner = self.repo.create_user('owner', 'first')
        saved = self.repo.set_region_preferences(owner, preferences())
        self.repo.queue_collection_refresh(owner, ['dou'])
        reopened = LocalRepository(str(self.path))
        self.assertEqual(reopened.get_region_preferences(owner), saved)
        self.assertEqual(reopened.pending_collection_refreshes()[0]['source_id'], 'dou')

    def test_source_definitions_persist_after_reopening_without_becoming_other_users_defaults(self):
        owner = self.repo.create_user('owner', 'first')
        other = self.repo.create_user('other', 'second')
        self.repo.set_region_preferences(owner, preferences())
        sources = self.repo.set_collection_sources(owner, [{'label': 'Fonte oficial informada',
            'url': 'https://publisher.example.org/acts', 'adapter': 'html', 'jurisdiction': 'state',
            'branch': 'legislative', 'role': 'gazette', 'geography': {
                'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
            'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/acts', 'config': {}, 'enabled': False}])
        reopened = LocalRepository(str(self.path))
        self.assertEqual(reopened.get_collection_sources(owner), sources)
        self.assertEqual(reopened.get_collection_sources(other), [])


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class RegionPostgresTest(RegionPersistenceChecks, unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        from app.postgres import PostgresRepository
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        schema = 'test_regions_' + uuid.uuid4().hex
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.repo = PostgresRepository(make_conninfo(base, options=f'-csearch_path={schema}'))


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'FastAPI is not installed')
class RegionApiTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': self.temp.name}, clear=False):
            from app import main
        self.main = main
        self.repo = LocalRepository(str(Path(self.temp.name) / 'api.sqlite3'))
        from platform_fixtures import seed_registry
        seed_registry(self.repo, self.temp.name)
        self.owner = self.repo.create_user('owner', 'first')
        for field, value in (('REPO', self.repo), ('REGION_DIRECTORY', IBGEDirectory(Path(self.temp.name) / 'directory')),
                             ('current_user', lambda request: {'id': self.owner})):
            patched = patch.object(main, field, value)
            patched.start()
            self.addCleanup(patched.stop)

    def test_preference_endpoints_validate_and_persist_official_identity(self):
        response = IBGEDirectoryTest.response
        directory_test = type('DirectoryFixture', (), {'calls': []})()
        with patch('app.regions.urlopen', side_effect=lambda *args, **kw: response(directory_test, *args, **kw)):
            self.assertFalse(self.main.get_region_preferences(None)['configured'])
            saved = self.main.update_region_preferences(self.main.RegionPreferences(**preferences()), None)
            self.assertEqual(saved, self.main.get_region_preferences(None))
            self.assertGreater(len(saved['role_terms']), 100)
            from app.job_queue import JobQueue
            self.assertEqual(JobQueue(self.repo).get('research:' + str(self.owner))['state'], 'queued')
            self.assertEqual(self.main.region_cities('MG')['items'][0]['id'], '3106200')
            invalid = self.main.RegionPreferences(**{**preferences(['municipal']), 'states': [{'code': 'MG', 'cities': [{'id': '3304557'}]}]})
            from fastapi import HTTPException
            with self.assertRaises(HTTPException) as error:
                self.main.update_region_preferences(invalid, None)
            self.assertEqual(error.exception.status_code, 422)
        self.assertEqual(self.repo.get_region_preferences(self.owner), saved)

    def test_source_endpoints_preserve_config_and_reject_out_of_scope_source_atomically(self):
        from fastapi import HTTPException
        self.repo.set_region_preferences(self.owner, preferences())
        source = {'label': 'Fonte cadastrada', 'url': 'https://publisher.example.org/acts', 'adapter': 'html',
            'jurisdiction': 'state', 'branch': 'judiciary', 'role': 'gazette',
            'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
            'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/acts',
            'config': {'include_terms': ['expressão informada'], 'backfill': True}, 'enabled': True}
        self.assertEqual(self.main.get_source_preferences(None), {'items': []})
        saved = self.main.update_source_preferences(self.main.SourcePreferences(items=[source]), None)
        self.assertEqual(saved, self.main.get_source_preferences(None))
        self.assertEqual(saved['items'][0]['config'], source['config'])
        invalid = {**source, 'geography': {**source['geography'], 'state': 'SP'}}
        with self.assertRaises(HTTPException) as rejected:
            self.main.update_source_preferences(self.main.SourcePreferences(items=[invalid]), None)
        self.assertEqual(rejected.exception.status_code, 422)
        self.assertEqual(saved, self.main.get_source_preferences(None))
