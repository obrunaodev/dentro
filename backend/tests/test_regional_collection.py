from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from app.collection import configured_targets
from app.domain import Opportunity
from app.history_context import history_research
from app.regions import matches_regions
from app.scheduler import due_sources, run_due, run_history_due, run_once
from app.snapshot import export_snapshot, read_snapshot


def settings(code='MG', scopes=None, cities=None):
    names = {'MG': 'Minas Gerais', 'SP': 'São Paulo', 'RJ': 'Rio de Janeiro'}
    return {'scopes': ['state'] if scopes is None else scopes,
            'branches': ['executive', 'legislative', 'judiciary', 'independent'],
            'search_terms': ['concurso público'], 'role_terms': ['Analista de Tecnologia da Informação'],
            'states': [{'code': code, 'name': names[code], 'cities': [] if cities is None else cities}]}


def source_definition(label, jurisdiction='state', state='MG', city=None, branch='executive'):
    return {'label': label, 'url': 'https://publisher.example.org/' + label, 'adapter': 'html',
            'jurisdiction': jurisdiction, 'branch': branch, 'role': 'gazette',
            'geography': {'jurisdiction': jurisdiction, 'state': state, 'municipality_id': city},
            'allowed_hosts': ['publisher.example.org'], 'path_prefix': '/', 'config': {}, 'enabled': True}


def source_result(source, **changes):
    return {'source': source, 'status': 'success', 'checked_at': datetime.now(timezone.utc).isoformat(),
            'observations': [], 'sweep_complete': True, 'document_batch': {'next_offset': 0}, **changes}


class RegionalCollectionTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.repo = LocalRepository(str(Path(self.temp.name) / 'regions.sqlite3'))
        self.snapshot = str(Path(self.temp.name) / 'public' / 'catalog.json')
        self.alice = self.repo.create_user('alice', 'first')
        self.bob = self.repo.create_user('bob', 'second')

    def configure(self, owner, preferences, definitions):
        self.repo.set_region_preferences(owner, preferences)
        self.repo.set_collection_sources(owner, definitions)
        return {item['label']: item['id'] for item in configured_targets(self.repo, owner)}

    def test_no_configured_users_means_no_collection_even_with_archived_pending_work(self):
        self.repo.record_source_run('mg', source_result('mg', sweep_complete=False,
                                    document_batch={'next_offset': 4}), expected_checkpoint=self.repo.source_checkpoint('mg'))
        self.repo.queue_collection_refresh(self.alice, ['mg'])
        calls = []

        def collector(source, **options):
            calls.append(source)
            return source_result(source)

        self.assertEqual(configured_targets(self.repo), [])
        self.assertEqual(due_sources(self.repo), [])
        self.assertEqual(run_once(self.repo, self.snapshot, collector), [])
        self.assertEqual(calls, [])
        self.assertEqual(self.repo.source_checkpoint('mg')['offset'], 4)
        self.assertEqual(self.repo.pending_collection_refreshes()[0]['source_id'], 'mg')

    def test_scheduler_unions_selected_scopes_and_stops_sources_after_preferences_change(self):
        alice_sources = self.configure(self.alice, settings(scopes=['federal', 'state', 'municipal'],
            cities=[{'id': '3106200', 'name': 'Belo Horizonte'}]), [
                source_definition('federal-acts', 'federal', None), source_definition('federal-notices', 'federal', None),
                source_definition('state-acts'), source_definition('city-acts', 'municipal', 'MG', '3106200')])
        bob_sources = self.configure(self.bob, settings('RJ'), [source_definition('other-state-acts', state='RJ')])
        self.assertEqual({item['id'] for item in configured_targets(self.repo)}, set(alice_sources.values()) | set(bob_sources.values()))
        self.assertEqual({item['id'] for item in configured_targets(self.repo, self.bob)}, set(bob_sources.values()))
        old = [alice_sources['state-acts'], alice_sources['federal-acts']]
        self.repo.queue_collection_refresh(self.alice, old)
        new_sources = self.configure(self.alice, settings('SP'), [source_definition('new-state-acts', state='SP')])
        calls = []

        def collector(source, **options):
            calls.append(source)
            return source_result(source)

        run_due(self.repo, self.snapshot, collector)
        self.assertEqual(set(calls), set(new_sources.values()) | set(bob_sources.values()))
        self.assertEqual({item['source_id'] for item in self.repo.pending_collection_refreshes()}, set(old))
        self.repo.set_region_preferences(self.bob, {'scopes': [], 'states': []})
        self.assertEqual({item['id'] for item in configured_targets(self.repo)}, set(new_sources.values()))

    def test_forced_refresh_survives_repository_restart_and_advances_its_original_generation(self):
        sources = self.configure(self.alice, settings(scopes=['federal']), [
            source_definition('federal-acts', 'federal', None), source_definition('authorizations', 'federal', None)])
        primary = sources['federal-acts']
        for source in sources.values():
            result = source_result(source)
            if source == primary:
                result.update(sweep_complete=False, document_batch={'next_offset': 9},
                              search_batch={'next_cursor': {'page': 5}})
            self.repo.record_source_run(source, result, expected_checkpoint=self.repo.source_checkpoint(source))
        before = self.repo.source_checkpoint(primary)
        self.repo.queue_collection_refresh(self.alice, [primary])
        restarted = LocalRepository(self.repo.path)
        calls = []

        def collector(source, **options):
            calls.append((source, options))
            return source_result(source, sweep_complete=False, document_batch={'next_offset': 2},
                                 search_batch={'next_cursor': {'page': 2}})

        run_due(restarted, self.snapshot, collector)
        self.assertEqual([source for source, options in calls], [primary])
        self.assertTrue(calls[0][1]['force_refresh'])
        self.assertEqual(restarted.pending_collection_refreshes(), [])
        self.assertEqual(restarted.source_checkpoint(primary),
                         {'offset': 2, 'generation': before['generation'] + 1, 'search_cursor': {'page': 2}})

    def test_new_request_during_a_forced_collection_is_not_acknowledged_by_the_old_attempt(self):
        source = self.configure(self.alice, settings(), [source_definition('state-acts')])['state-acts']
        self.repo.queue_collection_refresh(self.alice, [source])
        requested = self.repo.pending_collection_refreshes()[0]['requested_at']

        def collector(source, **options):
            self.assertTrue(options['force_refresh'])
            self.repo.queue_collection_refresh(self.alice, [source])
            return source_result(source)

        run_due(self.repo, self.snapshot, collector)
        pending = self.repo.pending_collection_refreshes()
        self.assertEqual(len(pending), 1)
        self.assertGreater(pending[0]['requested_at'], requested)
        self.assertEqual(due_sources(LocalRepository(self.repo.path)), [source])

    def test_worker_failure_keeps_forced_request_pending_after_restart(self):
        from urllib.error import URLError
        source = self.configure(self.alice, settings(), [source_definition('state-acts')])['state-acts']
        self.repo.queue_collection_refresh(self.alice, [source])

        def collector(source, **options):
            raise URLError('Network interrupted')

        with self.assertRaises(URLError):
            run_due(self.repo, self.snapshot, collector)
        self.assertEqual(LocalRepository(self.repo.path).pending_collection_refreshes()[0]['source_id'], source)

    def test_failed_download_keeps_forced_refresh_pending(self):
        source = self.configure(self.alice, settings(), [source_definition('state-acts')])['state-acts']
        self.repo.queue_collection_refresh(self.alice, [source])
        run_due(self.repo, self.snapshot, lambda identity, **options: source_result(identity, status='failed'))
        self.assertEqual(self.repo.pending_collection_refreshes()[0]['source_id'], source)

    def test_previously_followed_history_stops_after_deadline_or_official_homologation(self):
        self.configure(self.alice, settings(), [source_definition('state-acts')])
        for identity, lifecycle in (('deadline-passed', {}), ('homologated', {'finalization_confirmed': True})):
            self.repo.put_reviewed_opportunity(Opportunity(identity, 'Analista de Tecnologia da Informação', 'Órgão', 'state', 'published',
                'confirmed_it', 'MG', 'clt', 'concurso', 'https://publisher.example.org/' + identity,
                registration_deadline='2026-11-01', lifecycle=lifecycle,
                details={'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None}, 'branch': 'executive'}))
            self.repo.save(self.alice, identity)
            item = next(item for item in self.repo.public_records() if item['id'] == identity)
            self.assertIsNotNone(history_research(self.repo, item, self.alice))
            self.repo.record_source_run('history', source_result('history', focus_opportunity_id=identity,
                sweep_complete=False, requested_as_of='2026-10-31'))
        checkpoint = self.repo.source_checkpoint('history')
        calls = []

        def collector(focus, **options):
            calls.append(focus['id'])
            return source_result('history', focus_opportunity_id=focus['id'])

        self.assertEqual(run_history_due(self.repo, self.snapshot, collector,
                         datetime(2026, 11, 2, 12, tzinfo=timezone.utc)), [])
        self.assertEqual(calls, [])
        self.assertEqual(self.repo.source_checkpoint('history'), checkpoint)

    def test_geographic_provenance_survives_assessment_persistence_and_catalog_export(self):
        geography = {'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': '3170206'}
        url = 'https://www.uberlandia.mg.gov.br/edital.pdf'
        observation = {'url': url, 'title': 'Edital de TI', 'institution': 'Prefeitura de Uberlândia',
            'geography': geography, 'research_context': {key: settings()[key] for key in ('states', 'search_terms', 'role_terms')},
            'documents': [{'url': url, 'sha256': 'opening-fixture',
                'kind': 'edital', 'media_type': 'application/pdf', 'status': 'extracted', 'pages': [{'page': 1,
                    'text': 'EDITAL Nº 01/2026 — ABERTURA DO CONCURSO PÚBLICO. '
                            'Cargo: Analista de Tecnologia da Informação. Regime celetista.'}]}]}
        self.repo.record_source_run('city_3170206', source_result('city_3170206', observations=[observation]))
        records = export_snapshot(self.repo, self.snapshot)['items']
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['details']['geography'], geography)
        self.assertEqual(records[0]['jurisdiction'], 'municipal')
        selected = settings(scopes=['municipal'], cities=[{'id': '3170206', 'name': 'Uberlândia'}])
        self.assertTrue(matches_regions(records[0], selected))
        self.assertFalse(matches_regions(records[0], settings(scopes=['municipal'],
                         cities=[{'id': '3106200', 'name': 'Belo Horizonte'}])))

    def test_state_journal_municipal_acts_match_only_the_proven_issuer_city(self):
        for identity, city in (('bh', 'Belo Horizonte'), ('uberlandia', 'Uberlândia')):
            url = 'https://www.jornalminasgerais.mg.gov.br/' + identity + '.pdf'
            institution = 'Prefeitura Municipal de ' + city
            observation = {'url': url, 'title': 'Belo Horizonte, Uberlândia — título não prova a cidade',
                'institution': institution, 'geography': {'jurisdiction': 'state', 'state': 'MG', 'municipality_id': None},
                'research_context': {key: settings()[key] for key in ('states', 'search_terms', 'role_terms')},
                'documents': [{'url': url, 'sha256': identity, 'kind': 'edital', 'media_type': 'application/pdf',
                    'status': 'extracted', 'pages': [{'page': 1, 'text': institution + ', '
                        'EDITAL Nº 01/2026 — ABERTURA DO CONCURSO PÚBLICO. '
                        'Cargo: Analista de Tecnologia da Informação. Regime celetista.'}]}]}
            self.repo.record_source_run('mg', source_result('mg', observations=[observation]))
        selected = settings(scopes=['municipal'], cities=[{'id': '3106200', 'name': 'Belo Horizonte'}])
        records = self.repo.public_records()
        self.assertEqual(len(records), 2)
        matched = [item for item in records if matches_regions(item, selected)]
        self.assertEqual([item['institution'] for item in matched], ['Prefeitura Municipal de Belo Horizonte'])
        self.assertEqual(matched[0]['details']['geography'],
                         {'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': '3106200'})
        self.assertEqual(matched[0]['details']['geography_evidence']['method'], 'official_issuer_ibge_match')
        uncertain = {'jurisdiction': 'municipal', 'institution': 'Órgão público',
                     'title': 'Prefeitura Municipal de Belo Horizonte',
                     'details': {'geography': {'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': None}}}
        self.assertFalse(matches_regions(uncertain, selected))
        self.assertFalse(matches_regions({**uncertain, 'institution': 'Prefeitura Municipal de Belo Horizonte e Uberlândia'}, selected))
        disagreement = {**uncertain, 'institution': 'Prefeitura Municipal de Belo Horizonte', 'details': {
            **uncertain['details'], 'issuer': {'name': 'Prefeitura Municipal de Uberlândia'}}}
        self.assertFalse(matches_regions(disagreement, selected))
        explicit_other_city = {**matched[0], 'details': {**matched[0]['details'],
            'geography': {'jurisdiction': 'municipal', 'state': 'MG', 'municipality_id': '3170206'}}}
        self.assertFalse(matches_regions(explicit_other_city, selected))


@unittest.skipUnless(importlib.util.find_spec('fastapi'), 'FastAPI is not installed')
class RegionalApiIntegrationTest(unittest.TestCase):
    def setUp(self):
        from starlette.requests import Request
        self.Request = Request
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        with patch.dict(os.environ, {'DENTRO_DATA_DIR': self.temp.name}, clear=False):
            from app import main
        self.main = main
        self.repo = LocalRepository(str(Path(self.temp.name) / 'api.sqlite3'))
        self.snapshot = str(Path(self.temp.name) / 'public' / 'catalog.json')
        for field, value in (('REPO', self.repo), ('SNAPSHOT_PATH', self.snapshot)):
            patched = patch.object(main, field, value)
            patched.start()
            self.addCleanup(patched.stop)
        self.alice = self.repo.create_user('alice', 'first', 'admin')
        self.bob = self.repo.create_user('bob', 'second')
        self.alice_request = self.request('alice', 'first')
        self.bob_request = self.request('bob', 'second')
        self.repo.set_region_preferences(self.alice, settings())
        self.repo.set_region_preferences(self.bob, settings('SP'))
        self.repo.set_collection_sources(self.alice, [source_definition('alice-acts')])
        self.repo.set_collection_sources(self.bob, [source_definition('bob-acts', state='SP')])

    def request(self, username, password):
        token = self.repo.login(username, password)
        return self.Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})

    def test_completed_source_is_not_a_gap_but_document_retries_remain_visible(self):
        definition = configured_targets(self.repo, self.alice)[0]
        status = {'source_id': definition['id'], 'last_attempt': source_result(definition['id'], status='partial')}
        self.assertEqual(self.main.collection_gaps([definition], [status]), [])
        status['document_retries'] = [{'url': definition['url'] + '/notice.pdf'}]
        self.assertEqual(len(self.main.collection_gaps([definition], [status])), 1)

    def put_contest(self, identity, state='MG', status='published', lifecycle=None, observation_id=None, url=None):
        item = Opportunity(identity, 'Analista de Tecnologia da Informação — ' + identity, 'Órgão público', 'state', status, 'confirmed_it', state, 'clt',
            'concurso', url if url is not None else 'https://example.org/' + identity + '.pdf', observation_id,
            details={'notice_id': '1/2026', 'geography': {'jurisdiction': 'state', 'state': state,
                                                        'municipality_id': None}}, lifecycle=lifecycle)
        self.assertTrue(self.repo.put_reviewed_opportunity(item))
        return item

    def official_contest(self, identity, finalized=False):
        url = 'https://example.org/' + identity + '.pdf'
        text = ('EDITAL 2/2026. Homologa o resultado final do concurso público.' if finalized else
                'EDITAL 1/2026. Período de inscrições de 01/01/2026 até 31/01/2026.')
        run = self.repo.record_source_run('review_fixture', source_result('review_fixture', observations=[{
            'url': url, 'title': identity, 'documents': [{'url': url, 'sha256': identity,
                'status': 'extracted', 'kind': 'edital', 'media_type': 'application/pdf',
                'pages': [{'page': 1, 'text': text}]}]}]))
        observed = self.repo.source_observations(run)[0]['id']
        self.put_contest(identity, status='published' if finalized else 'closed', observation_id=observed, url=url)

    def test_catalog_is_filtered_per_authenticated_user_and_snapshot_remains_public_only(self):
        self.put_contest('minas-gerais')
        self.put_contest('sao-paulo', 'SP')
        export_snapshot(self.repo, self.snapshot)
        alice = self.main.catalog(self.alice_request)
        bob = self.main.catalog(self.bob_request)
        self.assertEqual([item['id'] for item in alice['items']], ['minas-gerais'])
        self.assertEqual([item['id'] for item in bob['items']], ['sao-paulo'])
        self.assertNotEqual(alice['catalog_revision'], bob['catalog_revision'])
        self.assertTrue(alice['regions_configured'])
        self.repo.set_region_preferences(self.alice, {'scopes': [], 'states': []})
        self.assertEqual(self.main.catalog(self.alice_request)['items'], [])
        snapshot = read_snapshot(self.snapshot)
        self.assertEqual({item['id'] for item in snapshot['items']}, {'minas-gerais', 'sao-paulo'})
        self.assertNotIn('regions_configured', snapshot)
        self.assertNotIn('user_id', json.dumps(snapshot))
        self.assertEqual(len(self.main.catalog()['items']), 2)

    def test_refresh_endpoint_queues_only_requesting_users_configured_sources(self):
        reply = self.main.refresh_configured_regions(self.bob_request)
        self.assertEqual(reply, {'queued': True, 'source_count': 1})
        pending = self.repo.pending_collection_refreshes()
        expected = configured_targets(self.repo, self.bob)[0]['id']
        self.assertEqual([(row['user_id'], row['source_id']) for row in pending], [(self.bob, expected)])
        self.assertEqual(self.repo.get_region_preferences(self.alice)['states'][0]['code'], 'MG')

    def test_closed_and_finalized_contests_retain_official_chat_but_forbid_profile_and_history(self):
        from fastapi import HTTPException
        self.official_contest('closed')
        self.official_contest('finalized', finalized=True)
        self.repo.set_profile(self.alice, 'Private Alice profile')
        export_snapshot(self.repo, self.snapshot)
        self.assertEqual({item['lifecycle']['stage'] for item in self.main.catalog(self.alice_request)['items']},
                         {'registration_closed', 'finalized'})
        calls = []

        def assistant(question, documents, **options):
            calls.append(documents)
            self.assertNotIn('Private Alice profile', json.dumps(documents))
            return {'answer': 'Resposta oficial [1].', 'citations': [{'document_id': documents[0]['id'], 'page': 1}]}

        with patch.object(self.main, 'answer_question', side_effect=assistant):
            for identity in ('closed', 'finalized'):
                with self.subTest(identity=identity):
                    for action in (
                        lambda: self.main.save(self.main.SaveTarget(opportunity_id=identity), self.alice_request),
                        lambda: self.main.fetch_exam_history(self.main.HistoryRequest(opportunity_id=identity), self.alice_request),
                        lambda: self.main.chat(self.main.ChatRequest(question='Meu perfil combina?',
                            opportunity_id=identity, include_profile=True), self.alice_request),
                    ):
                        with self.assertRaises(HTTPException) as rejected:
                            action()
                        self.assertEqual(rejected.exception.status_code, 409)
                    documents = self.main.catalog_documents(identity)['items']
                    self.assertEqual(documents[0]['extracted_pages'], 1)
                    reply = self.main.chat(self.main.ChatRequest(question='Explique este concurso.',
                                           opportunity_id=identity), self.alice_request)
                    self.assertEqual(reply['citations'][0]['source_url'], 'https://example.org/' + identity + '.pdf')
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.repo.saved(self.alice), [])

    def test_chat_cannot_read_another_users_uploaded_pdf_or_private_profile(self):
        from fastapi import HTTPException
        self.put_contest('open')
        self.repo.set_profile(self.alice, 'Alice private profile')
        self.repo.set_profile(self.bob, 'Bob private profile')
        self.repo.add_document(self.bob, 'bob-pdf', 'Bob PDF', '/private/bob.pdf')
        self.repo.set_pages(self.bob, 'bob-pdf', [{'page': 1, 'text': 'Bob private PDF'}], 'extracted')
        with self.assertRaises(HTTPException) as rejected:
            self.main.chat(self.main.ChatRequest(question='Leia', document_ids=['bob-pdf'], opportunity_id='open'),
                           self.alice_request)
        self.assertEqual(rejected.exception.status_code, 404)

        def assistant(question, documents, **options):
            text = json.dumps(documents)
            self.assertIn('Alice private profile', text)
            self.assertNotIn('Bob private', text)
            return {'answer': 'Perfil próprio.', 'citations': []}

        with patch.object(self.main, 'answer_question', side_effect=assistant):
            self.main.chat(self.main.ChatRequest(question='Meu perfil', opportunity_id='open', include_profile=True),
                           self.alice_request)
