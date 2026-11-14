from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import ast
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.collection import configured_targets
from app.catalog_search import personalized_catalog
from app.migrate_research import archived_geography, migrate_archived_geography


def preferences(code='AA', name='Estado Alfa'):
    return {'scopes': ['state'], 'states': [{'code': code, 'name': name, 'cities': []}],
            'branches': ['executive', 'legislative', 'judiciary'],
            'search_terms': ['concurso público'], 'role_terms': ['Analista de Redes']}


def source(code='AA', branch='judiciary'):
    return {'label': 'Diário informado pelo usuário', 'url': 'https://publisher.example.org/publications',
            'adapter': 'html', 'jurisdiction': 'state', 'branch': branch, 'role': 'gazette',
            'geography': {'jurisdiction': 'state', 'state': code, 'municipality_id': None},
            'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/',
            'config': {'include_root': True}, 'enabled': True}


class ResearchAccountCase(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = str(Path(self.directory.name) / 'accounts.db')
        self.repo = LocalRepository(self.path)
        self.alice = self.repo.create_user('alice', 'first')
        self.bob = self.repo.create_user('bob', 'second')


class UserResearchTest(ResearchAccountCase):
    def test_legacy_regions_are_preserved_without_inventing_interests_or_sources(self):
        saved = {'scopes': ['state'], 'states': preferences()['states']}
        with self.repo.connection() as db:
            db.execute('INSERT INTO user_region_preferences VALUES (?,?,?)',
                       (self.alice, json.dumps(saved), '2026-10-31'))
        actual = self.repo.get_region_preferences(self.alice)
        self.assertEqual(actual['states'], saved['states'])
        self.assertFalse(actual['configured'])
        self.assertEqual(actual['role_terms'], [])
        self.assertEqual(actual['branches'], [])
        self.assertEqual(configured_targets(self.repo), [])

    def test_source_ownership_and_interest_configuration_survive_repository_restart(self):
        self.repo.set_region_preferences(self.alice, preferences())
        actual = self.repo.set_collection_sources(self.alice, [source()])
        restarted = LocalRepository(self.path)
        self.assertEqual(restarted.get_collection_sources(self.alice), actual)
        self.assertEqual(restarted.get_collection_sources(self.bob), [])
        self.assertEqual(restarted.get_region_preferences(self.alice)['role_terms'], ['Analista de Redes'])
        self.assertEqual(len(configured_targets(restarted, self.alice)), 1)
        self.assertEqual(configured_targets(restarted, self.bob), [])

    def test_source_scope_cannot_escape_the_owners_regions_or_selected_powers(self):
        self.repo.set_region_preferences(self.alice, preferences())
        for invalid in (source('BB'), source(branch='independent')):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.repo.set_collection_sources(self.alice, [invalid])
        self.assertEqual(self.repo.get_collection_sources(self.alice), [])

    def test_disabled_and_outdated_sources_stop_after_configuration_changes(self):
        self.repo.set_region_preferences(self.alice, preferences())
        self.repo.set_collection_sources(self.alice, [source()])
        first = configured_targets(self.repo)[0]['id']
        self.repo.set_region_preferences(self.alice, {**preferences(), 'role_terms': ['Técnico em Segurança']})
        self.assertNotEqual(configured_targets(self.repo)[0]['id'], first)
        self.repo.set_collection_sources(self.alice, [{**source(), 'enabled': False}])
        self.assertEqual(configured_targets(self.repo), [])
        self.repo.set_collection_sources(self.alice, [source()])
        self.repo.set_region_preferences(self.alice, preferences('BB', 'Estado Beta'))
        self.assertEqual(configured_targets(self.repo), [])

    def test_shared_url_with_different_research_has_independent_cursors(self):
        for user, terms in ((self.alice, ['Analista de Redes']), (self.bob, ['Técnico em Dados'])):
            self.repo.set_region_preferences(user, {**preferences(), 'role_terms': terms})
            self.repo.set_collection_sources(user, [source()])
        targets = configured_targets(self.repo)
        self.assertEqual(len(targets), 2)
        self.assertNotEqual(targets[0]['id'], targets[1]['id'])
        self.assertEqual({tuple(item['research_context']['role_terms']) for item in targets},
                         {('Analista de Redes',), ('Técnico em Dados',)})

    def test_duplicate_source_rejection_is_atomic(self):
        self.repo.set_region_preferences(self.alice, preferences())
        original = self.repo.set_collection_sources(self.alice, [source()])
        with self.assertRaises(ValueError):
            self.repo.set_collection_sources(self.alice, [source(), source()])
        self.assertEqual(self.repo.get_collection_sources(self.alice), original)

    def test_archived_geography_migration_is_data_driven_unambiguous_and_idempotent(self):
        settings = preferences()
        settings['states'][0]['cities'] = [{'id': '1100001', 'name': 'Vila Aurora'}]
        self.repo.set_region_preferences(self.alice, settings)
        for identifier, jurisdiction in (('state', 'aa'), ('city', 'va'), ('unknown', 'zz')):
            with self.repo.connection() as db:
                db.execute('INSERT INTO opportunities VALUES (?,?,?)',
                           (identifier, json.dumps({'id': identifier, 'jurisdiction': jurisdiction}), 'review'))
        counts = migrate_archived_geography(self.repo)
        self.assertEqual(counts, {'updated_records': 2, 'updated_versions': 0, 'unresolved_records': 1})
        self.assertEqual(self.repo.opportunity('city')['details']['geography']['municipality_id'], '1100001')
        self.assertEqual(migrate_archived_geography(self.repo)['updated_records'], 0)
        ambiguous = [settings, {**settings, 'states': [{'code': 'BB', 'name': 'Outro', 'cities': [
            {'id': '2200001', 'name': 'Vila Aurora'}]}]}]
        self.assertIsNone(archived_geography({'jurisdiction': 'va'}, ambiguous))


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'FastAPI is not installed')
class ResearchApiTest(ResearchAccountCase):
    def setUp(self):
        super().setUp()
        with patch.dict('os.environ', {'DENTRO_DATA_DIR': self.directory.name}):
            from app import main
        self.main = main
        binding = patch.object(main, 'REPO', self.repo)
        binding.start()
        self.addCleanup(binding.stop)

    def request(self, user):
        from starlette.requests import Request
        token = self.repo.login(user, 'first' if user == 'alice' else 'second')
        return Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})

    def admin_request(self):
        from starlette.requests import Request
        if not self.repo.user_exists('operator'):
            self.repo.create_user('operator', 'testing', role='admin')
        token = self.repo.login('operator', 'testing')
        return Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})

    def test_manual_fetch_is_queued_and_job_administration_requires_admin(self):
        from app.job_queue import JobQueue
        request = self.admin_request()
        owner = self.main.admin_user(request)['id']
        self.repo.set_region_preferences(owner, preferences())
        self.repo.set_collection_sources(owner, [source()])
        target = configured_targets(self.repo, owner)[0]['id']
        result = self.main.refresh(self.main.RefreshRequest(source_id=target, lookback_days=30), request)
        self.assertTrue(result['queued'])
        job = JobQueue(self.repo).get('collection:' + target)
        self.assertEqual(job['payload']['lookback_days'], 30)
        self.assertEqual(self.repo.source_runs(), [])
        self.assertEqual(len(self.main.worker_jobs(request)['items']), 1)
        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as error:
            self.main.worker_jobs(self.request('alice'))
        self.assertEqual(error.exception.status_code, 403)

    def test_discovery_progress_and_retry_require_admin_and_queue_work(self):
        from app.bootstrap_discovery import initialize_discovery
        from app.job_queue import JobQueue
        from fastapi import HTTPException
        from platform_fixtures import seed_registry
        seed_registry(self.repo, self.directory.name)
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        request = self.admin_request()
        progress = self.main.discovery_progress(request)
        self.assertEqual(sum(row['count'] for row in progress['summary']), 6)
        with self.assertRaises(HTTPException) as denied:
            self.main.discovery_progress(self.request('alice'))
        self.assertEqual(denied.exception.status_code, 403)
        target = 'municipal:1100001:executive'
        self.assertTrue(self.main.retry_discovery(target, request)['queued'])
        self.assertEqual(JobQueue(self.repo).get('discovery:' + target)['state'], 'queued')
        with self.assertRaises(HTTPException) as missing:
            self.main.retry_discovery('missing', request)
        self.assertEqual(missing.exception.status_code, 404)

    def test_registry_review_is_authorized_validated_and_revision_checked(self):
        from platform_fixtures import seed_registry
        from app.source_registry import SourceRegistry
        from fastapi import HTTPException
        seed_registry(self.repo, self.directory.name)
        registry = SourceRegistry(self.repo)
        entry = registry.get(registry.due()[0])
        entry['label'] = 'Reviewed publisher'
        body = self.main.RegistryUpdate(expected_revision=1, entry=entry)
        with self.assertRaises(HTTPException) as denied:
            self.main.review_registry_source(entry['id'], body, self.request('alice'))
        self.assertEqual(denied.exception.status_code, 403)
        request = self.admin_request()
        updated = self.main.review_registry_source(entry['id'], body, request)
        self.assertEqual(updated['revision'], 2)
        with self.assertRaises(HTTPException):
            self.main.review_registry_source(entry['id'], body, request)
        updated['definition']['branch'] = 'legislative'
        with self.assertRaises(HTTPException):
            self.main.review_registry_source(entry['id'], self.main.RegistryUpdate(expected_revision=2, entry=updated), request)
        self.assertEqual(registry.get(entry['id'])['revision'], 2)

    def test_source_decisions_enforce_auth_evidence_and_revision(self):
        from platform_fixtures import seed_registry
        from app.bootstrap_discovery import initialize_discovery
        from app.source_registry import SourceRegistry
        from fastapi import HTTPException
        entry = seed_registry(self.repo, self.directory.name)
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        SourceRegistry(self.repo).discover({**entry, 'id': 'candidate', 'url': 'https://publisher.example.org/new'})
        request = self.admin_request()
        body = self.main.SourceDecision(expected_revision=1, action='approve', note='Confirmed official link',
            institution='Publisher', identity_confirmed=True, evidence_url='https://publisher.example.org/official',
            jurisdiction='state', branch='executive', state='AA')
        with self.assertRaises(HTTPException) as denied:
            self.main.decide_registry_source('candidate', body, self.request('alice'))
        self.assertEqual(denied.exception.status_code, 403)
        self.assertEqual(self.main.registry_review_page(request)['items'][0]['id'], 'candidate')
        approved = self.main.decide_registry_source('candidate', body, request)
        self.assertEqual(approved['authority_status'], 'approved')
        self.assertIsNone(approved['definition'])
        with self.assertRaises(HTTPException) as conflict:
            self.main.decide_registry_source('candidate', body, request)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertTrue(self.main.revalidate_registry_source('candidate', request)['queued'])

    def test_archived_source_evidence_is_bound_to_the_reviewed_source(self):
        from platform_fixtures import seed_registry
        from app.source_registry import SourceRegistry
        from fastapi import HTTPException
        entry = seed_registry(self.repo, self.directory.name)
        registry = SourceRegistry(self.repo)
        current = registry.get(entry['id'])
        current['protocol_validation'] = {'samples': [], 'pages': [{'url': entry['url'], 'archive_key': 'proof/body'}]}
        registry.revise(current, 1, 'validation')
        archive = Path(self.directory.name) / 'proof'
        archive.mkdir()
        (archive / 'body').write_bytes(b'<h1>Official evidence</h1><script>alert(1)</script>')
        with patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': self.directory.name}):
            request = self.admin_request()
            response = self.main.registry_evidence(entry['id'], 'proof/body', request)
            self.assertIn(b'Official evidence', response.body)
            self.assertNotIn(b'alert', response.body)
            self.assertEqual(response.media_type, 'text/plain')
            with self.assertRaises(HTTPException) as rejected:
                self.main.registry_evidence(entry['id'], '../unrelated', request)
            self.assertEqual(rejected.exception.status_code, 404)

    def test_sources_api_uses_authenticated_ownership_and_returns_validated_data(self):
        self.repo.set_region_preferences(self.alice, preferences())
        saved = self.main.update_source_preferences(self.main.SourcePreferences(items=[source()]), self.request('alice'))
        self.assertTrue(saved['items'][0]['id'].startswith('source_'))
        self.assertEqual(self.main.get_source_preferences(self.request('alice')), saved)
        self.assertEqual(self.main.get_source_preferences(self.request('bob')), {'items': []})

    def test_reference_api_preserves_account_choices_and_imported_sources_feed_the_crawler(self):
        from reference_data import research_terms
        from app.bootstrap_registry import import_registry
        import_registry(self.repo, Path(__file__).resolve().parents[1] / 'reference_data')
        reference = self.main.get_research_reference(self.request('alice'))
        self.assertEqual(reference['role_terms'], research_terms()['role_terms'])
        settings = {**preferences('MG', 'Minas Gerais'), 'scopes': ['state'],
                    'search_terms': reference['search_terms'], 'role_terms': reference['role_terms']}
        self.repo.set_region_preferences(self.alice, settings)
        result = self.main.get_source_reference(self.request('alice'))
        self.assertTrue(result['items'])
        self.assertTrue(all(item['geography']['state'] == 'MG' for item in result['items']))
        self.assertEqual(self.main.get_source_reference(self.request('bob'))['items'], [])
        self.assertEqual(self.repo.get_collection_sources(self.alice), [])
        definition = next(item['definition'] for item in result['items'] if item['definition'])
        self.main.update_source_preferences(self.main.SourcePreferences(items=[definition]), self.request('alice'))
        targets = configured_targets(self.repo, self.alice)
        self.assertTrue(targets)
        self.assertEqual(targets[0]['research_context']['role_terms'], sorted(set(reference['role_terms'])))
        self.assertEqual(self.repo.get_collection_sources(self.bob), [])

    def test_coverage_reports_missing_powers_instead_of_equating_one_diary_with_complete_coverage(self):
        self.repo.set_region_preferences(self.alice, preferences())
        self.repo.set_collection_sources(self.alice, [source()])
        gaps = self.main.missing_source_coverage(self.repo.get_region_preferences(self.alice),
                                                  configured_targets(self.repo, self.alice))
        self.assertEqual(len(gaps), 2)
        self.assertTrue(all(gap['status'] == 'missing' for gap in gaps))
        self.assertFalse(any('judiciary' in gap['source_id'] for gap in gaps))

    def test_municipal_coverage_requires_only_executive_and_legislative(self):
        selected = {**preferences(), 'scopes': ['municipal'],
                    'branches': ['executive', 'legislative', 'judiciary', 'independent'],
                    'states': [{'code': 'AA', 'cities': [{'id': '1100001'}]}]}
        gaps = self.main.missing_source_coverage(selected, [])
        self.assertEqual({item['source_id'] for item in gaps},
                         {'missing:municipal:executive:AA:1100001', 'missing:municipal:legislative:AA:1100001'})


class RuntimeConfigurationBoundaryTest(unittest.TestCase):
    def test_executable_modules_have_no_seeded_publishers_places_or_institution_aliases(self):
        root = Path(__file__).resolve().parents[1]
        forbidden = {'bh', 'mg', 'bh_dom', 'dou', 'mgi', 'trt3', 'almg', 'tjmg', '3106200',
                     'Belo Horizonte', 'Minas Gerais', 'Bacen', 'BCB', 'ANPD'}
        violations = []
        for folder in ('app', 'collectors'):
            for path in (root / folder).glob('*.py'):
                for node in ast.walk(ast.parse(path.read_text())):
                    if isinstance(node, ast.Constant) and isinstance(node.value, str):
                        if node.value in forbidden or any(host in node.value for host in (
                                'jornalminasgerais.', 'pbh.gov.br', 'trt3.jus.br', 'almg.gov.br', 'tjmg.jus.br')):
                            violations.append(f'{path.name}:{node.lineno}: {node.value!r}')
        self.assertEqual(violations, [])


class PersonalCatalogTest(unittest.TestCase):
    def item(self, identifier, role, branch='judiciary', **changes):
        return {'id': identifier, 'title': role, 'jurisdiction': 'state', 'role_status': 'confirmed_it',
                'lifecycle': {'stage': 'notice_published'}, 'details': {
                    'geography': {'jurisdiction': 'state', 'state': 'AA'}, 'branch': branch,
                    'it_roles': [{'title': role}]}, **changes}

    def test_shared_region_does_not_share_another_users_role_interest(self):
        items = [self.item('first', 'Analista de Redes'), self.item('second', 'Técnico em Dados')]
        alice = {**preferences(), 'configured': True}
        bob = {**alice, 'role_terms': ['Técnico em Dados']}
        self.assertEqual([item['id'] for item in personalized_catalog(items, alice)], ['first'])
        self.assertEqual([item['id'] for item in personalized_catalog(items, bob)], ['second'])
        self.assertEqual(personalized_catalog(items, {**alice, 'configured': False}), [])

    def test_unknown_authorizations_remain_explicit_and_branch_filters_still_apply(self):
        items = [self.item('future', 'Autorização', role_status='unconfirmed', lifecycle={'stage': 'authorized'}),
                 self.item('other-power', 'Analista de Redes', branch='independent')]
        result = personalized_catalog(items, {**preferences(), 'configured': True})
        self.assertEqual([item['id'] for item in result], ['future'])
        legacy = self.item('legacy', 'Analista de Redes', branch=None)
        self.assertTrue(personalized_catalog([legacy], {**preferences(), 'configured': True})[0]['branch_unconfirmed'])
