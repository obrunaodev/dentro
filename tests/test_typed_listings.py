import copy
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from backend.collectors.authority import publisher_role
from backend.collectors.documents import permitted_url
from backend.collectors.protocols import parse_html, permitted_listing, request_for
from backend.collectors.sources import collect, _retain_listing_batch
from tests.collector_config import register_source, source_definition


class TypedListingTest(unittest.TestCase):
    def setUp(self):
        self.config = {'listing_tag': 'main', 'record_reader': {
            'record': {'tag': 'article', 'class': 'contest'}, 'link': {'tag': 'a', 'class': 'title'},
            'id_attribute': 'data-id', 'kind': 'contest_candidate',
            'fields': {'institution': {'attribute': 'data-institution'},
                'notice_id': {'attribute': 'data-notice'}, 'published_at': {'tag': 'time', 'attribute': 'datetime'},
                'status_text': {'tag': 'span', 'class': 'status'}},
            'end': {'tag': 'span', 'class': 'end'}, 'empty': {'tag': 'div', 'class': 'empty'}}}
        self.source = register_source('https://publisher.org.br/orgao/concursos', path_prefix='/orgao', config=self.config)

    def card(self, number='one', title='Analista', date='2026-11-04'):
        return (f'<article class="contest" data-id="{number}" data-institution="Instituto Oficial" data-notice="01/2026">'
                f'<a class="title" href="/orgao/{number}">{title}</a><time datetime="{date}"></time>'
                '<span class="status">Inscrições abertas</span><a href="/orgao/files/783910.pdf">Anexo I</a></article>')

    def test_cards_preserve_metadata_without_including_global_navigation(self):
        body = ('<nav><a href="/orgao/concursos">Concursos públicos</a></nav><main>'
                '<header>' + self.card('menu') + '</header>' + self.card() + self.card('two', 'Técnico')
                + '<span class="end">Fim</span></main>').encode()
        rows, metadata = parse_html(body, self.source, self.source['url'])
        self.assertEqual(len(rows), 2)
        self.assertEqual([row['title'] for row in rows], ['Analista', 'Técnico'])
        self.assertEqual(rows[0]['institution'], 'Instituto Oficial')
        self.assertEqual(rows[0]['published_at'], '2026-11-04')
        self.assertEqual(rows[0]['contest_metadata'], {'notice_id': '01/2026', 'status_text': 'Inscrições abertas'})
        self.assertEqual(rows[0]['observed_links'][1]['label'], 'Anexo I')
        self.assertEqual(metadata['exhaustion'], 'explicit_end')
        self.assertTrue(all(row['record_type'] == 'contest_candidate' for row in rows))

    def test_personal_it_terms_do_not_become_publisher_filters(self):
        config = {**self.config, 'request': {'query': {'q': '{acquisition_terms}'}}, 'acquisition_terms': ['concurso público']}
        source = register_source(self.source['url'], config=config)
        source['research_context']['search_terms'] = ['Tecnologia da Informação']
        url, body, _ = request_for(source, {'page': 1})
        self.assertEqual(parse_qs(urlsplit(url).query), {'q': ['concurso público']})
        self.assertIsNone(body)
        with self.assertRaisesRegex(ValueError, 'personal IT'):
            source_definition(config={**self.config, 'request': {'query': {'q': '{search_terms}'}}})

    def test_missing_dates_are_unknown_and_literal_bad_date_is_retained(self):
        rows, _ = parse_html(('<main>' + self.card(date='not-a-date') + '</main>').encode(), self.source, self.source['url'])
        self.assertIsNone(rows[0]['published_at'])
        self.assertEqual(rows[0]['field_evidence']['published_at']['literal'], 'not-a-date')

    def test_missing_next_link_does_not_prove_completion(self):
        _, metadata = parse_html(('<main>' + self.card() + '</main>').encode(), self.source, self.source['url'])
        self.assertIsNone(metadata['next_url'])
        self.assertEqual(metadata['exhaustion'], 'unknown')

    def test_collection_retains_records_and_checkpoint_when_exhaustion_is_unproven(self):
        body = ('<main>' + self.card() + '</main>').encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.sources.fetch', return_value=body):
            result = collect(self.source['id'], document_limit=0, page_limit=1, inventory_only=True)
        self.assertEqual(len(result['observations']), 1)
        self.assertFalse(result['search_batch']['listing_complete'])
        self.assertEqual(result['search_batch']['blocked'], 'pagination_unproven')
        self.assertIsNotNone(result['search_batch']['next_cursor'])
        self.assertEqual(result['observations'][0]['listing_evidence']['sha256'], result['sha256'])

    def test_collection_keeps_two_records_with_one_shared_url(self):
        second = self.card('two').replace('/orgao/two', '/orgao/one')
        body = ('<main>' + self.card() + second + '<span class="end">Fim</span></main>').encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.sources.fetch', return_value=body):
            result = collect(self.source['id'], document_limit=0, page_limit=1, inventory_only=True)
        self.assertEqual(len(result['observations']), 2)
        self.assertTrue(result['search_batch']['listing_complete'])

    def test_force_refresh_preserves_unfinished_partition_and_can_retry_same_page(self):
        body = ('<main>' + self.card() + '</main>').encode()
        cursor = {'source': self.source['id'], 'start_date': '2026-10-01', 'end_date': '2026-10-31', 'page': 4}
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.sources.fetch', return_value=body):
            first = collect(self.source['id'], search_cursor=cursor, document_limit=0, inventory_only=True)
            second = collect(self.source['id'], search_cursor=first['search_batch']['next_cursor'],
                             force_refresh=True, document_limit=0, inventory_only=True)
        self.assertEqual(second['search_batch']['next_cursor']['page'], 4)
        self.assertEqual(second['search_batch']['start_date'], '2026-10-01')
        self.assertEqual(second['search_batch']['blocked'], 'pagination_unproven')
        self.assertEqual(len(second['observations']), 1)

    def test_typed_refresh_fetches_live_content_even_with_a_retained_legacy_listing_cache(self):
        cursor = {'source': self.source['id'], 'start_date': '2026-10-01', 'end_date': '2026-10-31', 'page': 4}
        old_body = ('<main>' + self.card('old') + '</main>').encode()
        new_body = ('<main>' + self.card('new') + '</main>').encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}):
            with patch('backend.collectors.sources.fetch', return_value=old_body):
                previous = collect(self.source['id'], search_cursor=cursor, document_limit=0, page_limit=1)
            cached = _retain_listing_batch(self.source['id'], previous, previous['observations'], cursor)
            for force in (False, True):
                with patch('backend.collectors.sources.fetch', return_value=new_body) as requests:
                    result = collect(self.source['id'], search_cursor={**cursor, 'listing_cache': cached},
                                     force_refresh=force, document_limit=1, page_limit=1)
                self.assertEqual(requests.call_count, 1)
                self.assertEqual(result['observations'][0]['url'], 'https://publisher.org.br/orgao/new')
                self.assertEqual(result['search_batch']['next_cursor']['page'], 4)
                self.assertNotIn('listing_cache', result['search_batch']['next_cursor'])

    def test_typed_listing_cannot_bypass_document_admission(self):
        body = ('<main>' + self.card() + '<span class="end">Fim</span></main>').encode()
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.sources.fetch', return_value=body) as requests:
            result = collect(self.source['id'], document_limit=10)
        self.assertEqual(requests.call_count, 1)
        self.assertNotIn('documents', result['observations'][0])
        self.assertNotIn('discovery_cursor', result['observations'][0])

    def test_ignored_daily_date_filter_retains_a_gap_without_advancing_the_day(self):
        config = {**self.config, 'date_partition': 'day', 'request': {'query': {'date': '{publication_date}'}}}
        source = register_source(self.source['url'], config=config)
        body = ('<main>' + self.card(date='2026-11-04') + '<span class="end">Fim</span></main>').encode()
        cursor = {'source': source['id'], 'start_date': '2026-10-01', 'end_date': '2026-10-31', 'page': 1}
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('backend.collectors.sources.fetch', return_value=body):
            result = collect(source['id'], search_cursor=cursor, document_limit=0, inventory_only=True)
        self.assertEqual(result['search_batch']['blocked'], 'publisher_date_filter_mismatch')
        self.assertEqual(result['search_batch']['next_cursor']['publication_date'], '2026-10-01')
        self.assertEqual(len(result['observations']), 1)

    def test_declared_empty_is_distinct_from_missing_selectors_or_error_page(self):
        rows, metadata = parse_html(b'<main><div class="empty">Sem resultados</div></main>', self.source, self.source['url'])
        self.assertEqual(rows, [])
        self.assertEqual(metadata['exhaustion'], 'explicit_end')
        for body in (b'<main>Service temporarily unavailable</main>', b'<div>No main</div>'):
            with self.assertRaises(ValueError):
                parse_html(body, self.source, self.source['url'])

    def test_navigation_records_keep_their_declared_type(self):
        config = copy.deepcopy(self.config)
        config['record_reader']['kind'] = 'listing'
        source = source_definition(self.source['url'], config=config)
        rows, _ = parse_html(('<main>' + self.card(title='2026') + '</main>').encode(), source, source['url'])
        self.assertEqual(rows[0]['record_type'], 'listing')

    def test_exact_storage_file_is_retained_without_granting_its_host(self):
        config = copy.deepcopy(self.config)
        config['record_reader']['kind'] = 'publication'
        source = register_source(self.source['url'], path_prefix='/orgao', config=config)
        body = ('<main>' + self.card().replace('href="/orgao/one"', 'href="https://storage.org.br/783910"')
                + '<span class="end">Fim</span></main>').encode()
        rows, _ = parse_html(body, source, source['url'])
        self.assertEqual(rows[0]['url'], 'https://storage.org.br/783910')
        self.assertFalse(permitted_listing(source, rows[0]['url']))
        self.assertFalse(permitted_url(source['id'], 'https://storage.org.br/another'))
        for target in ('https://publisher.org.br/orgao-b/file.pdf', 'https://www.publisher.org.br/orgao-b/file.pdf',
                       'https://youtube.com/watch?v=1'):
            with self.assertRaises(ValueError):
                parse_html(body.replace(b'https://storage.org.br/783910', target.encode()), source, source['url'])

    def test_same_url_can_identify_two_native_records(self):
        second = self.card('two').replace('/orgao/two', '/orgao/one')
        rows, _ = parse_html(('<main>' + self.card() + second + '</main>').encode(), self.source, self.source['url'])
        self.assertEqual(rows[0]['url'], rows[1]['url'])
        self.assertNotEqual(rows[0]['record_key'], rows[1]['record_key'])

    def test_duplicate_record_with_conflicting_contents_is_not_silently_merged(self):
        body = ('<main>' + self.card() + self.card(title='Outra edição') + '</main>').encode()
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            parse_html(body, self.source, self.source['url'])

    def test_nested_or_ambiguous_record_boundaries_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Nested'):
            parse_html(('<main><article class="contest">' + self.card() + '</article></main>').encode(), self.source, self.source['url'])
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            parse_html(('<main>' + self.card() + '</main><main>' + self.card('two') + '</main>').encode(), self.source, self.source['url'])


class PublisherNamespaceTest(unittest.TestCase):
    def test_exact_document_link_does_not_remove_gazette_isolation_rules(self):
        root = 'https://gazette.org.br/'
        url = root + 'edition.pdf'
        proof = {'url': url, 'role': 'document', 'discovered_from': root, 'evidence': 'Edição oficial'}
        self.assertEqual(publisher_role(url, [(root, 'gazette')], [proof]), 'gazette')

    def test_paths_match_segments_and_do_not_cross_shared_hosts(self):
        source = register_source('https://publisher.org.br/orgao-a/concursos', path_prefix='/orgao-a')
        for path in ('/orgao-b/edital.pdf', '/orgao-ab/edital.pdf', '/orgao-a/../orgao-b/edital.pdf', '/orgao-a/%2e%2e/orgao-b'):
            url = 'https://publisher.org.br' + path
            self.assertFalse(permitted_listing(source, url))
            self.assertFalse(permitted_url(source['id'], url, context={'source_definition': source}))
        self.assertTrue(permitted_url(source['id'], 'https://publisher.org.br/orgao-a/edital.pdf', context={'source_definition': source}))

    def test_shared_platform_tenant_and_exact_cdn_file_are_independent(self):
        source = register_source('https://publisher.org.br/diario?entity=A', config={'namespace_query': {'entity': 'A'}})
        context = {'source_definition': source, 'source_authorities': [{'url': 'https://cdn.org.br/file.pdf',
            'role': 'document', 'discovered_from': source['url'], 'evidence': 'Edital oficialmente vinculado'}]}
        self.assertFalse(permitted_listing(source, 'https://publisher.org.br/diario?entity=B'))
        self.assertFalse(permitted_listing(source, 'https://publisher.org.br/diario?entity=A&entity=B'))
        self.assertFalse(permitted_url(source['id'], 'https://publisher.org.br/diario?entity=B', context=context))
        self.assertTrue(permitted_url(source['id'], 'https://cdn.org.br/file.pdf', context=context))
        self.assertFalse(permitted_url(source['id'], 'https://cdn.org.br/another.pdf', context=context))

    def test_organizer_grant_cannot_authorize_its_other_concursos(self):
        roots = [('https://institution.org.br/', 'institution')]
        record = {'url': 'https://organizer.org.br/concurso/one', 'role': 'organizer',
                  'discovered_from': 'https://institution.org.br/', 'evidence': 'Banca organizadora deste concurso'}
        self.assertEqual(publisher_role(record['url'] + '/edital', roots, [record]), 'organizer')
        self.assertIsNone(publisher_role('https://organizer.org.br/concurso/two', roots, [record]))
