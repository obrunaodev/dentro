"""Check official Assomasul dated archive and issuer-page evidence."""

from datetime import date
from unittest import TestCase

from rebuild.listings.source_assomasul import editions, issuer_pages


DAY = date(2026, 11, 19)
STORAGE = 'https://diario-oficial-prd.nyc3.digitaloceanspaces.com/files/media/'
COVER = 'Diário Oficial\nda Associação dos Municípios de Mato Grosso do Sul\nANO XVIII Nº 123  19 de novembro de 2026'


class AssomasulTests(TestCase):
    def test_regular_and_supplement_keep_separate_identities(self):
        base = STORAGE + '21/123---19-11-2026'
        html = (f'<a href="{base}.pdf">123 - 19-11-2026 <small>2.2 MB</small></a>'
                f'<a href="{base}---SUPLEMENTO.pdf">123 - 19-11-2026 - SUPLEMENTO <small>1 MB</small></a>')
        self.assertEqual(editions(html.encode(), DAY), {
            ('123', False): base + '.pdf',
            ('123', True): base + '---SUPLEMENTO.pdf',
        })

    def test_rejects_unrelated_document_host(self):
        raw = b'<a href="https://example.org/example.pdf">123 - 19-11-2026</a>'
        with self.assertRaisesRegex(ValueError, 'disagrees'):
            editions(raw, DAY)

    def test_requires_exact_issuer_on_original_page(self):
        pages = [COVER + '\nPrefeitura Municipal de Santa Rita    2',
                 'Diário Oficial\nASSOMASUL\n\nPrefeitura Municipal de\nSanta Rita do Sul\nPortaria']
        self.assertEqual(issuer_pages(pages, DAY, '123'), {})
        pages[1] = pages[1].replace('Santa Rita do Sul', 'Santa Rita')
        self.assertEqual(issuer_pages(pages, DAY, '123'), {'prefeitura municipal de santa rita': 2})
        with self.assertRaisesRegex(ValueError, 'cover'):
            issuer_pages(pages, DAY, '124')

    def test_archive_header_is_confined_to_its_reviewed_get(self):
        from pathlib import Path

        from rebuild.listings.range_http import OfficialFetch
        from rebuild.transport.http import SourceFailure
        from rebuild.listings.source_assomasul import ARCHIVE, ROOT

        fetch = OfficialFetch(ROOT, {'hosts': ['diariooficialms.com.br', 'example.org']},
                              Path('/unused'), 0)
        fetch.seen.add(ROOT)
        headers = {'X-Requested-With': 'XMLHttpRequest'}
        valid = ARCHIVE + '?data=19/11/2026'
        self.assertEqual(fetch._authorization(valid, ROOT, 'GET', None, headers),
                         {'x-requested-with': 'XMLHttpRequest'})
        with self.assertRaisesRegex(SourceFailure, 'unexpected_request_header'):
            fetch._authorization('https://example.org/?data=19/11/2026', ROOT, 'GET', None, headers)
