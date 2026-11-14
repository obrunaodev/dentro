"""Exercise unknown directory institutions through the actual validation worker."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app.bootstrap_discovery import initialize_discovery
from app.collection import configured_targets
from app.dispatcher import dispatch_discovery
from app.ingestion_registry import validate_reader_result
from app.ingestion_listing import request_listing
from app.ingestion_employers import resolve_employer
from app.ingestion_routes import set_route
from app.worker import process_job
from collectors.http_cache import _ResponseBody
from collectors.protocols import parse_html
from collectors.listing_records import validate_record_reader
from app.ingestion_storage import transaction
from app.research_workflow import request_research
from test_ingestion_integrated_release import IntegratedReleaseAssertions
import test_ingestion_contracts as contracts


FIRST = b'''<html><main><h1>Concursos publicos do Instituto Novo</h1>
<p>Publicacoes oficiais dos concursos publicos para provimento de cargos permanentes. Consulte os editais completos em cada pagina.</p>
<article><h2>Concurso publico Edital 01/2026</h2><a href="/concursos/01">Concurso publico Edital 01/2026</a></article>
<a rel="next" href="/concursos?page=2">Proxima pagina</a></main></html>'''
SECOND = b'''<html><main><h1>Concursos publicos do Instituto Novo</h1>
<article><h2>Concurso publico Edital 02/2026</h2><a href="/concursos/02">Concurso publico Edital 02/2026</a></article>
<p class="end-of-results">Fim dos resultados</p></main></html>'''


class InstitutionAcquisitionAssertions:
    prepare = IntegratedReleaseAssertions.prepare
    record = IntegratedReleaseAssertions.record
    setUp = IntegratedReleaseAssertions.setUp
    run_job = IntegratedReleaseAssertions.run_job
    select = IntegratedReleaseAssertions.select
    enumerate = IntegratedReleaseAssertions.enumerate

    def discover_unknown_institution(self, url='https://new-institution.example.org/concursos', name='Instituto Novo'):
        initialize_discovery(self.repo, Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json')
        entry = self.registry.get(self.source)
        entry['definition']['config'] = {'items_path': 'items', 'authority_directory': True,
            'record_mapping': {'id_path': 'id', 'kind': 'unresolved', 'end_path': 'end'},
            'fields': {name: name for name in ('title', 'url', 'institution', 'institution_id',
                'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role')}}
        self.registry.revise(entry, entry['revision'], 'synthetic official institution directory')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        source = self.select()
        self.enumerate(source, [{'id': 'institution-new', 'title': name,
            'institution': name, 'institution_id': 'native-institution-new',
            'url': url, 'jurisdiction': 'state',
            'branch': 'executive', 'state': 'AA', 'municipality_id': None, 'publisher_role': 'institution'}])
        with self.repo.connection() as db:
            decision = json.loads(db.execute('SELECT payload FROM ingestion_directory_decisions').fetchone()[0])
        self.assertEqual(decision['state'], 'approved')
        return decision['candidate_id']

    def validate_pages(self, candidate, pages):
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        requested = []
        def fetch(url, **options):
            requested.append((url, options))
            self.assertIn(url, pages)
            return pages[url]
        with patch('app.source_validation.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        return self.registry.get(candidate), requested

    def enumerate_acquired(self, candidate, pages):
        request_research(self.repo, self.owner, force=True)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        source, = [item for item in configured_targets(self.repo, self.owner) if item['registry_id'] == candidate]
        set_route(self.repo, 'source:' + source['id'], 'v2', 0, {'reason': 'isolated acquired institution cohort'})
        request_listing(self.repo, source['id'], source)
        requested = []
        def fetch(url, **options):
            requested.append(url)
            return pages[url]
        with patch('collectors.sources.fetch', side_effect=fetch):
            for _ in range(8):
                job = self.queue.claim(['ingestion_listing'])
                if job is None:
                    break
                outcome = process_job(self.repo, self.queue, job, self.snapshot)
                self.assertIn(outcome, ('ready', 'idle', 'blocked'))
                if outcome == 'blocked':
                    with self.repo.connection() as db:
                        row = db.execute('SELECT reason FROM ingestion_listing_requests WHERE source_id=? AND lane=?',
                                         (source['id'], job['payload']['lane'])).fetchone()
                    self.assertEqual(row['reason'], 'pagination_unproven')
                    break
            else:
                self.fail('Acquired fixture exceeded its finite listing turns')
        return source, requested

    def test_directory_unknown_institution_acquires_a_bounded_typed_listing_reader(self):
        candidate = self.discover_unknown_institution()
        self.assertEqual(self.registry.get(candidate)['reader']['state'], 'unconfigured')
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        urls = []
        def fetch(url, **options):
            urls.append(url)
            if url == 'https://new-institution.example.org/concursos':
                return FIRST
            self.assertEqual(url, 'https://new-institution.example.org/concursos?page=2')
            return SECOND
        with patch('app.source_validation.fetch', side_effect=fetch):
            result = self.run_job(['source_validation'])
        self.assertEqual(result, 'succeeded')
        acquired = self.registry.get(candidate)
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready', acquired['protocol_validation'])
        self.assertEqual(urls, ['https://new-institution.example.org/concursos',
                               'https://new-institution.example.org/concursos?page=2'])
        self.assertTrue(acquired['protocol_validation']['enumeration_verified'])
        request_research(self.repo, self.owner, force=True)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        self.assertIn(candidate, {source['registry_id'] for source in configured_targets(self.repo, self.owner)})

    def test_safe_reader_exceeds_probe_budget_without_claiming_complete_coverage(self):
        candidate = self.discover_unknown_institution()
        pages = {'https://new-institution.example.org/concursos': FIRST}
        for number in range(2, 5):
            body = FIRST.replace(b'01/2026', f'{number:02d}/2026'.encode()).replace(b'/concursos/01', f'/concursos/{number:02d}'.encode())
            body = body.replace(b'?page=2', f'?page={number + 1}'.encode())
            if number == 4:
                body = body.replace(b'<a rel="next" href="/concursos?page=5">Proxima pagina</a>', b'<p class="end-of-results">Fim dos resultados</p>')
            pages[f'https://new-institution.example.org/concursos?page={number}'] = body
        acquired, requested = self.validate_pages(candidate, pages)
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        receipt = acquired['protocol_validation']['listing_receipt']
        self.assertFalse(receipt['complete'])
        self.assertEqual(receipt['next_url'], 'https://new-institution.example.org/concursos?page=4')
        self.assertEqual(len(requested), 3)
        source, listing_requests = self.enumerate_acquired(candidate, pages)
        self.assertEqual(len(listing_requests), 4)
        with self.repo.connection() as db:
            records = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM discovery_records WHERE source_id=?', (source['id'],))]
            coverage = [dict(row) for row in db.execute('SELECT state,payload FROM ingestion_coverage WHERE channel_id=?', (acquired['reader']['channel_id'],))]
        self.assertEqual({row['title'] for row in records}, {f'Concurso publico Edital {number:02d}/2026' for number in range(1, 5)})
        self.assertTrue(coverage)
        self.assertEqual({row['state'] for row in coverage}, {'blocked'})

    def test_homepage_navigation_acquires_a_narrower_reader_without_changing_authority_url(self):
        root = 'https://new-institution.example.org/institution'
        candidate = self.discover_unknown_institution(root)
        home = b'<main><h1>Instituto Novo</h1><p>Portal institucional oficial com informacoes administrativas, servicos publicos e publicacoes dos processos de selecao de pessoal.</p><a href="/institution/concursos">Concursos publicos</a></main>'
        pages = {root: home, root + '/concursos': FIRST.replace(b'/concursos', b'/institution/concursos'),
                 root + '/concursos?page=2': SECOND.replace(b'/concursos', b'/institution/concursos')}
        acquired, requests = self.validate_pages(candidate, pages)
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(acquired['url'], root)
        self.assertEqual(acquired['authority_evidence']['literal_link'], root)
        self.assertEqual(acquired['definition']['url'], root + '/concursos')
        self.assertEqual(acquired['definition']['path_prefix'], '/institution/concursos')
        self.assertEqual(requests[0][1]['permission'], {'roots': [root], 'exact': []})
        self.assertTrue(all(item[1]['permission']['roots'] == [root + '/concursos'] for item in requests[1:]))

    def test_sibling_namespace_next_link_is_not_requested(self):
        candidate = self.discover_unknown_institution()
        body = FIRST.replace(b'/concursos?page=2', b'/concursos-other?page=2')
        acquired, requests = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': body})
        self.assertEqual(acquired['reader']['state'], 'navigation_only')
        self.assertEqual(len(requests), 1)
        self.assertFalse(acquired['protocol_validation'].get('enumeration_verified', False))

    def test_shared_query_tenant_is_preserved_and_competing_tenant_not_requested(self):
        root = 'https://new-institution.example.org/concursos?tenant=one'
        candidate = self.discover_unknown_institution(root)
        body = FIRST.replace(b'/concursos/01', b'/concursos/01?tenant=one').replace(b'/concursos?page=2', b'/concursos?tenant=two&page=2')
        acquired, requests = self.validate_pages(candidate, {root: body})
        self.assertEqual(acquired['url'], root)
        self.assertEqual(acquired['reader']['state'], 'navigation_only')
        self.assertEqual(len(requests), 1)
        self.assertEqual(requests[0][1]['permission'], {'roots': [root], 'exact': []})

    def test_end_marker_with_next_control_is_not_certified(self):
        candidate = self.discover_unknown_institution()
        bad_end = SECOND.replace(b'</main>', b'<a rel="next" href="/concursos?page=3">Proxima</a></main>')
        acquired, requests = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': FIRST,
            'https://new-institution.example.org/concursos?page=2': bad_end})
        self.assertEqual(acquired['reader']['state'], 'navigation_only')
        self.assertEqual(len(requests), 2)
        self.assertFalse(acquired['protocol_validation'].get('enumeration_verified', False))

    def test_hidden_or_footer_marker_does_not_claim_exhaustion(self):
        candidate = self.discover_unknown_institution()
        hidden = SECOND.replace(b'<p class="end-of-results">', b'<p hidden class="end-of-results">')
        acquired, _ = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': FIRST,
            'https://new-institution.example.org/concursos?page=2': hidden})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertFalse(acquired['protocol_validation']['listing_receipt']['complete'])
        self.assertNotIn('end', acquired['definition']['config']['record_reader'])

    def test_temporary_selection_is_retained_as_a_row_for_admission(self):
        candidate = self.discover_unknown_institution()
        temporary = FIRST.replace(b'Concurso publico Edital 01/2026', b'Processo seletivo simplificado Edital 01/2026')
        acquired, _ = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': temporary,
            'https://new-institution.example.org/concursos?page=2': SECOND})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        rows = acquired['protocol_validation']['listing_receipt']['pages'][0]['records']
        self.assertEqual([row['title'] for row in rows], ['Processo seletivo simplificado Edital 01/2026'])

    def test_actual_header_navigation_and_hidden_dropdown_do_not_block_valid_listing(self):
        root = 'https://new-institution.example.org/institution'
        candidate = self.discover_unknown_institution(root)
        home = b'<header><nav><div style="display: none"><a href="/foreign">Concursos</a></div><a href="/institution/concursos">Concursos publicos</a></nav></header><main><h1>Instituto Novo</h1></main>'
        pages = {root: home, root + '/concursos': FIRST.replace(b'/concursos', b'/institution/concursos'),
                 root + '/concursos?page=2': SECOND.replace(b'/concursos', b'/institution/concursos')}
        acquired, requests = self.validate_pages(candidate, pages)
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(len(requests), 3)

    def test_an_end_marker_outside_main_does_not_stop_the_observed_next_page(self):
        candidate = self.discover_unknown_institution()
        first = FIRST.replace(b'</main>', b'</main><aside><p class="fake-end">Fim dos resultados</p></aside>')
        acquired, requests = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': first,
            'https://new-institution.example.org/concursos?page=2': SECOND})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(len(requests), 2)
        self.assertTrue(acquired['protocol_validation']['listing_receipt']['complete'])
        self.assertEqual(acquired['definition']['config']['record_reader']['end'], {'tag': 'p', 'class': 'end-of-results'})

    def test_reused_terminal_selector_with_loading_text_cannot_certify_completion(self):
        candidate = self.discover_unknown_institution()
        acquired, _ = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': FIRST,
            'https://new-institution.example.org/concursos?page=2': SECOND})
        self.assertEqual(acquired['definition']['config']['record_reader']['end_text'], 'Fim dos resultados')
        changed = SECOND.replace(b'Fim dos resultados', b'Carregando resultados')
        with self.assertRaisesRegex(ValueError, 'Listing terminal text changed'):
            parse_html(changed, acquired['definition'], 'https://new-institution.example.org/concursos?page=2')
        hidden = SECOND.replace(b'<p class="end-of-results">', b'<p style="display: none" class="end-of-results">')
        self.assertEqual(parse_html(hidden, acquired['definition'], 'https://new-institution.example.org/concursos?page=2')[1]['exhaustion'], 'unknown')
        for value in ({'end_text': 'Fim'}, {'end': {'tag': 'p'}, 'end_text': ''},
                      {'end': {'tag': 'p'}, 'end_text': 'x' * 201}):
            reader = {**acquired['definition']['config']['record_reader'], **value}
            if value == {'end_text': 'Fim'}:
                del reader['end']
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_record_reader(reader)

    def test_allowed_redirect_is_the_relative_link_base_and_retains_transport_evidence(self):
        root = 'https://new-institution.example.org/concursos'
        candidate = self.discover_unknown_institution()
        body = FIRST.replace(b'/concursos/01', b'01').replace(b'/concursos?page=2', b'?page=2')
        evidence = {'url': root, 'final_url': root + '/', 'status': 200}
        first = _ResponseBody(body, evidence)
        acquired, _ = self.validate_pages(candidate, {root: first, root + '/?page=2': SECOND})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(acquired['url'], root)
        receipt = acquired['protocol_validation']['listing_receipt']['pages'][0]
        self.assertEqual(receipt['requested_url'], root)
        self.assertEqual(receipt['url'], root + '/')
        self.assertEqual(receipt['http_evidence'], evidence)
        self.assertEqual(receipt['records'][0]['url'], root + '/01')
        self.assertNotIn('http_evidence', acquired['protocol_validation']['listing_receipt']['pages'][1])

    def test_conflicting_browser_and_http_resolution_bases_remain_unconfirmed(self):
        root = 'https://new-institution.example.org/concursos'
        candidate = self.discover_unknown_institution()
        body = _ResponseBody(FIRST, {'url': root, 'final_url': root + '/', 'status': 200})
        body.browser_evidence = {'url': root, 'hosts': ['new-institution.example.org']}
        acquired, requests = self.validate_pages(candidate, {root: body})
        self.assertNotEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(len(requests), 1)
        self.assertEqual(acquired['protocol_validation']['listing_acquisition']['reason'], 'Institution browser and HTTP base URLs disagree')

    def test_outside_namespace_final_response_is_not_used_as_an_official_listing(self):
        root = 'https://new-institution.example.org/concursos'
        candidate = self.discover_unknown_institution()
        body = _ResponseBody(FIRST, {'url': root, 'final_url': 'https://new-institution.example.org/other', 'status': 200})
        acquired, requests = self.validate_pages(candidate, {root: body})
        self.assertEqual(acquired['reader']['state'], 'broken')
        self.assertIsNone(acquired['definition'])
        self.assertEqual(len(requests), 1)
        self.assertEqual(acquired['url'], root)

    def test_repeated_query_namespace_is_not_flattened_into_a_broader_reader(self):
        root = 'https://new-institution.example.org/concursos?tenant=one&tenant=one'
        candidate = self.discover_unknown_institution(root)
        acquired, requests = self.validate_pages(candidate, {root: FIRST})
        self.assertEqual(acquired['url'], root)
        self.assertNotEqual(acquired['reader']['state'], 'enumeration_ready')
        self.assertEqual(len(requests), 1)

    def test_card_dates_stay_unknown_and_raw_context_is_retained(self):
        candidate = self.discover_unknown_institution()
        first = FIRST.replace(b'</h2>', b'</h2><time itemprop="datePublished" datetime="2026-11-04">04/11/2026</time>')
        acquired, _ = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': first,
            'https://new-institution.example.org/concursos?page=2': SECOND})
        receipts = acquired['protocol_validation']['listing_receipt']['pages']
        row = receipts[0]['records'][0]
        self.assertIsNone(row['published_at'])
        self.assertIsNone(row['original_published_at'])
        self.assertIn('04/11/2026', row['excerpt'])
        self.assertNotIn('published_at', acquired['definition']['config']['record_reader']['fields'])

    def test_a_reviewed_typed_recipe_is_preserved_when_a_later_probe_fails(self):
        candidate = self.discover_unknown_institution()
        acquired, _ = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': FIRST,
            'https://new-institution.example.org/concursos?page=2': SECOND})
        definition = acquired['definition']
        del acquired['reader_template']
        self.registry.revise(acquired, acquired['revision'], 'synthetic reviewed active recipe')
        with self.repo.connection() as db:
            db.execute('UPDATE source_validation_tasks SET next_check_at=0 WHERE source_id=?', (candidate,))
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        with patch('app.source_validation.fetch', side_effect=AssertionError('Do not replace a reviewed reader')), \
             patch('collectors.sources.fetch', return_value=b'<main><h1>Temporarily unavailable</h1></main>'):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        revised = self.registry.get(candidate)
        self.assertEqual(revised['definition'], definition)
        self.assertEqual(revised['url'], acquired['url'])
        self.assertEqual(revised['reader']['state'], 'broken')

    def test_explicit_hiring_organization_field_is_bound_on_every_crawl(self):
        candidate = self.discover_unknown_institution(name='Fundacao Aurora')
        literal = b'<span itemprop="hiringOrganization" class="observed-issuer">Fundacao Aurora</span>'
        first = FIRST.replace(b'</h2>', b'</h2>' + literal)
        second = SECOND.replace(b'</h2>', b'</h2>' + literal)
        acquired, _ = self.validate_pages(candidate, {'https://new-institution.example.org/concursos': first,
            'https://new-institution.example.org/concursos?page=2': second})
        field = acquired['definition']['config']['record_reader']['fields']['institution']
        self.assertEqual(field, {'tag': 'span', 'where': {'itemprop': 'hiringOrganization'}})
        rows, _ = parse_html(first, acquired['definition'], 'https://new-institution.example.org/concursos')
        self.assertEqual(rows[0]['institution'], 'Fundacao Aurora')
        self.assertEqual(rows[0]['field_evidence']['institution']['literal'], 'Fundacao Aurora')
        with self.repo.connection() as db:
            self.assertIsNotNone(resolve_employer(db, acquired, rows[0], '1/2026'))
        for change, body in (
            ('different_meaning', first.replace(b'itemprop="hiringOrganization"', b'itemprop="trainingOrganization"')),
            ('foreign_name', first.replace(b'Fundacao Aurora', b'Instituto Estrangeiro')),
            ('missing', first.replace(literal, b''))):
            changed, _ = parse_html(body, acquired['definition'], 'https://new-institution.example.org/concursos')
            with self.subTest(change=change), self.repo.connection() as db:
                self.assertIsNone(resolve_employer(db, acquired, changed[0], '1/2026'))
        with self.assertRaisesRegex(ValueError, 'Configured listing field is ambiguous'):
            parse_html(first.replace(literal, literal + literal), acquired['definition'], 'https://new-institution.example.org/concursos')

    def test_attribute_predicates_are_bounded_literal_metadata(self):
        reader = {'record': {'tag': 'article'}, 'link': {'tag': 'a'}, 'fields': {
            'institution': {'tag': 'span', 'where': {'itemprop': 'hiringOrganization'}}}}
        validate_record_reader(reader)
        for predicate in ({}, [], {'itemprop': ''}, {'bad attribute': 'value'}, {'itemprop': ['hiringOrganization']},
                          {'itemprop': 'x' * 201}, {f'data-{number}': 'value' for number in range(9)}):
            invalid = {**reader, 'fields': {'institution': {'tag': 'span', 'where': predicate}}}
            with self.subTest(predicate=predicate), self.assertRaises(ValueError):
                validate_record_reader(invalid)


class InstitutionAcquisitionSqliteTest(InstitutionAcquisitionAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class InstitutionAcquisitionPostgresTest(InstitutionAcquisitionAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
