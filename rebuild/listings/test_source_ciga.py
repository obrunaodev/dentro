"""Verify scoped CIGA rows, redirect identity and bounded compressed responses."""

from gzip import compress
from io import BytesIO
from time import monotonic
from unittest import TestCase

from rebuild.listings.national_source_leads import publisher_candidates
from rebuild.listings.range_http import Response, _read
from rebuild.listings.source_ciga import ROOT, _exact_response, _rows


class CigaTests(TestCase):
    def test_registry_keeps_ciga_entities_in_their_branch(self):
        executive = publisher_candidates('municipal:executive:42:4208906')
        legislative = publisher_candidates('municipal:legislative:42:4208906')
        self.assertEqual([r['entity_id'] for r in executive if r['provider'] == 'ciga'], ['138'])
        self.assertEqual([r['entity_id'] for r in legislative if r['provider'] == 'ciga'], ['6519'])

    def test_listing_requires_exact_issuer_and_act_id(self):
        html = ('<h4><a href="/atos/12">Ato</a></h4>'
                '<span class="quiet">N.º 12 - 24/11/2026 - Prefeitura municipal de Exemplo</span>'
                '<h4><a href="/atos/13">Ato</a></h4>'
                '<span class="quiet">N.º 14 - 24/11/2026 - Prefeitura municipal de Exemplo</span>')
        receipt = Response(ROOT, html.encode(), 200, {})
        found = list(_rows(receipt, 'Prefeitura municipal de Exemplo', '2026-11-24', '2026-11-24'))
        self.assertEqual(found, [('2026-11-24', ROOT + 'atos/12')])
        self.assertEqual(list(_rows(receipt, 'Câmara municipal de Exemplo', '2026-11-24', '2026-11-24')), [])

    def test_redirect_to_another_act_is_held(self):
        def fetch(url, deadline):
            return Response(url, b'', 302, {'location': 'https://static.dom.sc.gov.br/?r=site/atoView&id=13'})
        with self.assertRaisesRegex(ValueError, 'reviewed publisher edge'):
            _exact_response(fetch, ROOT + 'atos/12', 'https://static.dom.sc.gov.br/?r=site/atoView&id=12', 100)

    def test_gzip_is_opt_in_and_decoded_size_is_bounded(self):
        payload = b'a' * 200
        encoded = compress(payload)

        class Wire(BytesIO):
            length = None
            def getheader(self, key):
                return {'Content-Encoding': 'gzip', 'Content-Length': str(len(encoded))}.get(key)

        with self.assertRaisesRegex(ValueError, 'unsupported_content_encoding'):
            _read(Wire(encoded), 200, monotonic() + 5)
        with self.assertRaisesRegex(ValueError, 'response_byte_limit'):
            _read(Wire(encoded), 100, monotonic() + 5, gzip_allowed=True)
        self.assertEqual(_read(Wire(encoded), 200, monotonic() + 5, gzip_allowed=True), payload)
