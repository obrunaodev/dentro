import json
import os
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from backend.collectors.protocols import parse_json, parse_html, request_for
from backend.collectors.document_html import DocumentHTML
from backend.collectors.sources import collect, search_window
from tests.collector_config import register_source


class SourceWindowTest(unittest.TestCase):
    def test_five_year_search_window_is_supported(self):
        source = register_source('https://publisher.org.br/api', adapter='json', config={
            'items_path': 'data', 'fields': {'title': 'title', 'url': 'url'}})
        cursor = search_window(source, None, 5 * 366)
        self.assertEqual(search_window(source, cursor, 5 * 366), cursor)
        with self.assertRaises(ValueError):
            search_window(source, None, 5 * 366 + 1)

    def test_empty_page_before_advertised_total_remains_unfinished(self):
        source = register_source('https://publisher.org.br/api', adapter='json', config={
            'items_path': 'data', 'fields': {'title': 'title', 'url': 'url'},
            'pagination': {'parameter': 'page', 'page_size': 1, 'total_path': 'total'}})
        pages = [b'{"data":[{"title":"Edital", "url":"/one"}],"total":3}', b'{"data":[],"total":3}']
        with patch('backend.collectors.sources.fetch', side_effect=pages):
            result = collect(source['id'], page_limit=3, document_limit=0)
        self.assertFalse(result['sweep_complete'])
        self.assertFalse(result['search_batch']['listing_complete'])
        self.assertEqual(result['search_batch']['next_cursor']['page'], 2)
        self.assertEqual(result['search_batch']['pages'][0]['publisher_total'], 3)

    def test_missing_next_link_cannot_hide_remaining_advertised_results(self):
        source = register_source('https://publisher.org.br/api', adapter='json', config={
            'items_path': 'data', 'fields': {'title': 'title', 'url': 'url'},
            'pagination': {'next_path': 'next', 'page_size': 1, 'total_path': 'total'}})
        with patch('backend.collectors.sources.fetch', return_value=b'{"data":[],"total":3}'):
            result = collect(source['id'], document_limit=0)
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(result['sweep_complete'])


    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        environment = patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': folder.name})
        environment.start()
        self.addCleanup(environment.stop)

    def test_daily_empty_editions_advance_and_resume_without_skipping_days(self):
        source = register_source('https://publisher.org.br/api', adapter='json', config={
            'items_path': 'data', 'fields': {'title': 'title', 'url': 'url'},
            'date_partition': 'day', 'request': {'query': {'date': '{publication_date}'}}})
        cursor = {'source': source['id'], 'start_date': '2026-10-01', 'end_date': '2026-10-03', 'page': 1}
        requested = []

        def download(url, **kwargs):
            requested.append(parse_qs(urlsplit(url).query)['date'][0])
            return b'{"data":[]}'

        with patch('backend.collectors.sources.fetch', side_effect=download):
            first = collect(source['id'], search_cursor=cursor, page_limit=2, document_limit=0)
            second = collect(source['id'], search_cursor=first['search_batch']['next_cursor'], page_limit=2, document_limit=0)
        self.assertEqual(requested, ['2026-10-01', '2026-10-02', '2026-10-03'])
        self.assertTrue(second['sweep_complete'])

    def test_continuation_uses_last_observed_row_and_rejects_repeated_cursor(self):
        source = register_source('https://publisher.org.br/search', adapter='json', config={
            'items_path': 'data', 'fields': {'title': 'title', 'url': 'url'},
            'pagination': {'parameter': 'nextPage', 'previous_page_parameter': 'currentPage',
                           'page_size': 1, 'cursor_fields': {'last_id': 'id'}}})
        payload = json.dumps({'data': [{'title': 'Edital', 'url': '/act/one', 'id': 'observed-one'}]}).encode()
        with patch('backend.collectors.sources.fetch', return_value=payload) as network:
            result = collect(source['id'], page_limit=3, document_limit=0)
        query = parse_qs(urlsplit(network.call_args_list[1].args[0]).query)
        self.assertEqual(query['last_id'], ['observed-one'])
        self.assertEqual(query['nextPage'], ['2'])
        self.assertEqual(query['currentPage'], ['1'])
        self.assertIn('ValueError', result['search_batch']['failure'])
        self.assertEqual(result['search_batch']['pages_processed'], 1)

    def test_nested_template_fields_and_date_formats_are_declarative(self):
        source = register_source('https://publisher.org.br/api', adapter='json', config={
            'items_path': 'data', 'fields': {'title': 'document.name'},
            'template_fields': {'key': 'document.key', 'prefix': 'document.prefix'},
            'url_template': 'https://publisher.org.br/files/{key}?prefix={prefix}',
            'request': {'query': {'from': '{from_date_br}', 'until': '{to_date_dmy}'}}})
        payload = json.dumps({'data': [{'document': {'name': 'Diario', 'key': 'observed-hash', 'prefix': '20261001'}}]}).encode()
        rows, _ = parse_json(payload, source, source['url'])
        self.assertEqual(rows[0]['url'], 'https://publisher.org.br/files/observed-hash?prefix=20261001')
        url, _, _ = request_for(source, {'page': 1, 'from_date': '2026-10-01', 'to_date': '2026-10-03'})
        self.assertEqual(parse_qs(urlsplit(url).query), {'from': ['01/10/2026'], 'until': ['03-10-2026']})

    def test_partition_cannot_request_a_date_outside_the_frozen_window(self):
        source = register_source('https://publisher.org.br/api', adapter='json', config={
            'fields': {'title': 'title', 'url': 'url'}, 'date_partition': 'day'})
        cursor = {'source': source['id'], 'start_date': '2026-10-01', 'end_date': '2026-10-03',
                  'publication_date': '2026-09-30', 'page': 1}
        with patch('backend.collectors.sources.fetch') as network:
            self.assertEqual(collect(source['id'], search_cursor=cursor, document_limit=0)['status'], 'failed')
        network.assert_not_called()

    def test_main_scope_excludes_navigation_and_footer_from_links_and_document_text(self):
        source = register_source('https://publisher.org.br/concursos', config={
            'include_root': False, 'listing_tag': 'main', 'include_terms': ['edital']})
        body = b'<nav><a href="/wrong.pdf">Edital antigo</a></nav><main><h1>Publicacoes</h1><a href="/actual.pdf">Edital atual</a></main><footer>Unrelated institution</footer>'
        rows, _ = parse_html(body, source, source['url'])
        self.assertEqual([row['url'] for row in rows], ['https://publisher.org.br/actual.pdf'])
        parser = DocumentHTML(scoped_tag='main')
        parser.feed(body.decode())
        self.assertNotIn('Edital antigo', ''.join(parser.parts))
        self.assertNotIn('Unrelated institution', ''.join(parser.parts))
        self.assertIn('Edital atual', ''.join(parser.parts))

    def test_pdf_resource_scope_also_excludes_embedded_footer_files(self):
        source = register_source('https://publisher.org.br/editions', config={
            'include_root': False, 'listing_tag': 'main', 'publication_links': True})
        body = b'<main><iframe src="/edition.pdf"></iframe></main><footer><input value="/chart.pdf"></footer>'
        rows, _ = parse_html(body, source, source['url'])
        self.assertEqual([row['url'] for row in rows], ['https://publisher.org.br/edition.pdf'])

    def test_nested_matching_classes_keep_the_rest_of_the_selected_document(self):
        source = register_source('https://publisher.org.br/editions', config={
            'include_root': False, 'listing_class': 'publication', 'publication_links': True})
        body = b'<div class="publication"><div class="publication"><a href="/one.pdf">First edition</a></div><iframe src="/two.pdf"></iframe><p>Last paragraph</p></div><footer><a href="/chart.pdf">Chart</a></footer>'
        rows, _ = parse_html(body, source, source['url'])
        self.assertEqual([row['url'] for row in rows], ['https://publisher.org.br/one.pdf', 'https://publisher.org.br/two.pdf'])
        parser = DocumentHTML(scoped_class='publication')
        parser.feed(body.decode())
        self.assertIn('Last paragraph', ''.join(parser.parts))
        self.assertNotIn('Chart', ''.join(parser.parts))
