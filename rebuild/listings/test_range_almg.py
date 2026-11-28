"""Test dated ALMG archive enumeration and its public request chain."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from rebuild.core.encoding import canonical
from rebuild.listings.range_almg import scan_almg
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, SourceFailure


ROOT = 'https://www.almg.gov.br/'
ORIGIN = 'https://dadosabertos.almg.gov.br'
DOCS_PATH = '/api/ajuda/swagger/view/lastest'
LANDING_PATH = '/documentacao/index'
SCHEMA_PATH = '/api/ajuda/swagger/endpoints/lastest'
ARCHIVE_PATH = '/api/v2/diario_legislativo/pesquisa'
PDF_HOST = 'mediaserver.almg.gov.br'
PROFILE = {'hosts': ['www.almg.gov.br', urlsplit(ORIGIN).hostname, PDF_HOST],
           'open_data_url': ORIGIN + '/', 'open_data_landing_path': LANDING_PATH,
           'docs_path': DOCS_PATH, 'schema_path': SCHEMA_PATH,
           'archive_path': ARCHIVE_PATH, 'pdf_host': PDF_HOST}
WINDOW = (date(2026, 11, 2), date(2026, 11, 8))


def _row(identifier, day='2026-11-08'):
    return {'id': identifier, 'tipo': {'mimeType': 'application/pdf'}, 'tamanho': 100,
            'url': f'https://{PDF_HOST}/acervo/{identifier}.pdf',
            'metadados': {'data': day, 'evento': 'Diário legislativo'}}


def _page(number, count, rows):
    page = {'tamanhoPagina': 20, 'numeroPagina': number, 'numeroOcorrencias': count,
            'totalPaginas': (count + 19) // 20}
    if rows is not None:
        page['lista'] = rows
    return canonical({'list': page})


class ALMGArchiveTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.enterContext(patch('rebuild.listings.range_almg.time.sleep'))
        self.pages = {}
        self.responses = {
            ROOT: f'<a href="{ORIGIN}/">Dados Abertos</a>'.encode(),
            ORIGIN + LANDING_PATH: f'<a href="{DOCS_PATH}#/">Documentação da API</a>'.encode(),
            ORIGIN + DOCS_PATH: f'<elements-api apiDescriptionUrl="{SCHEMA_PATH}" />'.encode(),
            ORIGIN + SCHEMA_PATH: canonical({
                'openapi': '3.0.1', 'servers': [{'url': ORIGIN}], 'paths': {ARCHIVE_PATH: {'get': {}}},
            }),
        }
        self.fetch = OfficialFetch(ROOT, PROFILE, Path(folder), time.monotonic() + 10, network=self._network)

    def _network(self, url, method, body, headers, limit, deadline):
        if url == ORIGIN + '/':
            return Response(url, b'', 307, {'location': ORIGIN.replace('https:', 'http:') + LANDING_PATH})
        if url in self.responses:
            return Response(url, self.responses[url], 200, {})
        self.assertEqual(urlsplit(url).path, ARCHIVE_PATH)
        self.assertEqual(headers, {'accept': 'application/json'})
        params = parse_qs(urlsplit(url).query)
        number = int(params.pop('p')[0])
        self.assertEqual(params, {'ini': ['20261102'], 'fim': ['20261108'], 'tipos': ['5533'], 'tp': ['20']})
        return Response(url, self.pages[number], 200, {})

    def _scan(self):
        return scan_almg(ROOT, WINDOW, self.fetch, profile=PROFILE)

    def test_verifies_edition_index_and_each_request_parent(self):
        self.pages = {1: _page(1, 21, [_row(i, '2026-11-02') for i in range(1, 21)]),
                      2: _page(2, 21, [_row(21)])}
        result = self._scan()
        self.assertEqual(result['gaps'], [])
        self.assertEqual([r['id'] for r in result['editions']], list(range(1, 22)))
        self.assertEqual(result['editions'][-1]['pdf_url'], f'https://{PDF_HOST}/acervo/21.pdf')
        self.assertEqual(result['publications'], [])
        coverage, = result['archive_coverage']
        self.assertEqual(coverage['document_count'], 21)
        self.assertEqual(coverage['window'], ['2026-11-02', '2026-11-08'])
        self.assertEqual(coverage['listing_urls'], [r['url'] for r in self.fetch.receipts[5:]])
        self.assertEqual([r['parent'] for r in self.fetch.receipts],
                         [None, ROOT, ORIGIN + '/', ORIGIN + LANDING_PATH, ORIGIN + DOCS_PATH]
                         + [ORIGIN + SCHEMA_PATH] * 2)

    def test_zero_count_without_list_is_complete(self):
        self.pages[1] = _page(1, 0, None)
        result = self._scan()
        self.assertEqual(result['gaps'], [])
        self.assertEqual(result['publications'], [])
        self.assertEqual(result['archive_coverage'][0]['document_count'], 0)

    def test_later_duplicate_retains_first_verified_page(self):
        self.pages = {1: _page(1, 21, [_row(i) for i in range(1, 21)]),
                      2: _page(2, 21, [_row(20)])}
        result = self._scan()
        self.assertEqual(len(result['editions']), 20)
        self.assertEqual(result['archive_coverage'], [])
        self.assertEqual(result['gaps'][0]['reason'], 'almg_duplicate_archive_document')

    def test_total_without_expected_rows_does_not_complete(self):
        self.pages[1] = _page(1, 2, [_row(1)])
        result = self._scan()
        self.assertEqual(result['archive_coverage'], [])
        self.assertEqual(result['gaps'][0]['reason'], 'almg_incomplete_archive_page')

    def test_out_of_window_date_does_not_complete(self):
        self.pages[1] = _page(1, 1, [_row(1, '2026-11-09')])
        result = self._scan()
        self.assertEqual(result['archive_coverage'], [])
        self.assertEqual(result['gaps'][0]['reason'], 'almg_invalid_archive_document')

    def test_openapi_ui_must_link_the_reviewed_schema(self):
        self.responses[ORIGIN + DOCS_PATH] = b'<elements-api apiDescriptionUrl="/elsewhere" />'
        with self.assertRaisesRegex(SourceFailure, 'almg_reviewed_route_not_linked'):
            self._scan()
        self.assertEqual(len(self.fetch.receipts), 4)
