"""Verify scoped CIGA rows, redirect identity and bounded compressed responses."""

from gzip import compress
from io import BytesIO
from datetime import date
import os
from time import monotonic
from unittest import TestCase, skipUnless

from rebuild.listings.national_source_leads import publisher_candidates
from rebuild.listings.range_ciga import _next_page, enroll
from rebuild.listings.publisher_rules import CIGA_SIGNED_PDF_LIMIT
from rebuild.transport.fetch import MAX_SCOPE_REQUESTS
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response, read_bounded
from rebuild.listings.source_ciga import ROOT, _exact_response, _pdf_links, _rows, entity_root


class CigaTests(TestCase):
    def test_extra_request_budget_only_applies_to_ciga_entity_root(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        def network(url, *args):
            return Response(url, b'public', 200, {})

        with TemporaryDirectory() as tmp:
            for root in (ROOT, entity_root('138')):
                fetch = OfficialFetch(root, {'hosts': ['diariomunicipal.sc.gov.br']},
                                      Path(tmp), monotonic() + 5, network=network)
                fetch.requests = MAX_SCOPE_REQUESTS
                if root == ROOT:
                    with self.assertRaisesRegex(ValueError, 'scope_budget_exhausted'):
                        fetch(root)
                else:
                    self.assertEqual(fetch(root).status, 200)

    def test_large_signed_edition_follows_only_matching_storage_path(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        root = entity_root('138')
        issue_path = '/2026/11/1795454126_edicao_5299_assinada.pdf'
        issue = 'https://edicao.dom.sc.gov.br' + issue_path
        storage = 'https://s3cache.dom.sc.gov.br/edicoes' + issue_path
        hosts = ['diariomunicipal.sc.gov.br', 'edicao.dom.sc.gov.br', 's3cache.dom.sc.gov.br']
        with TemporaryDirectory() as tmp:
            for destination in (storage, storage.replace('5299', '5300')):
                def network(url, *args):
                    if url == issue:
                        return Response(url, b'', 302, {'location': destination})
                    self.assertIn(url, (root, storage))
                    return Response(url, b'fixture', 200, {})
                fetch = OfficialFetch(root, {'hosts': hosts}, Path(tmp), monotonic() + 5, network=network)
                fetch(root)
                if destination == storage:
                    self.assertEqual(fetch(issue, parent=root, limit=CIGA_SIGNED_PDF_LIMIT).url, storage)
                else:
                    with self.assertRaisesRegex(ValueError, 'large_journal_pdf_redirected'):
                        fetch(issue, parent=root, limit=CIGA_SIGNED_PDF_LIMIT)

    @skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated PostgreSQL required')
    def test_enrollment_requires_verified_route_and_coalesces_replay(self):
        import psycopg
        from rebuild.listings.publisher_schedule_batch import enroll_batch
        from rebuild.listings.source_url_registry import _record

        day = date(2040, 1, 3)
        scope = 'municipal:executive:42:4208906'
        with psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as db:
            self.assertEqual(enroll(db, scope, day, 1), [])
            _record(db, [scope], 'diario', 'ciga-fixture', day, entity_root('138'), {
                'verification': 'ciga_entity_and_dated_original', 'entity_id': '138',
                'label': 'Prefeitura municipal de Jaraguá do Sul', 'branch': 'executive',
            })
            keys = enroll(db, scope, day, 1)
            self.assertEqual(len(keys), 1)
            self.assertEqual(enroll(db, scope, day, 1), keys)
            self.assertEqual(enroll(db, 'municipal:legislative:42:4208906', day, 1), [])
            second_scope = 'municipal:legislative:42:4208906'
            _record(db, [second_scope], 'diario', 'ciga-fixture', day, entity_root('6519'), {
                'verification': 'ciga_entity_and_dated_original', 'entity_id': '6519',
                'label': 'Câmara de Vereadores de Jaraguá do Sul', 'branch': 'legislative',
            })
            batch = enroll_batch(db, 'ciga', day, 1, 1)
            self.assertEqual([row['scope'] for row in batch], [second_scope])
            self.assertEqual(enroll_batch(db, 'ciga', day, 1, 1), [])

    def test_pagination_uses_same_entity_and_dates(self):
        base = ROOT + '?r=site%2Fportal&codigoEntidade=138&dataInicial=24%2F11%2F2026'
        next_url = base.replace('site%2Fportal', 'site/portal') + '&AtoASolrDocument_page=2'
        def html(url):
            return f'<li class="next"><a href="{url.replace("&", "&amp;")}">Próxima</a></li>'.encode()
        self.assertEqual(_next_page(Response(base, html(next_url), 200, {}), base, 1), next_url)
        with self.assertRaisesRegex(ValueError, 'changed the verified entity'):
            _next_page(Response(base, html(next_url.replace('138', '139')), 200, {}), base, 1)

    def test_official_rendition_is_distinguished_from_a_pdf_original(self):
        html = ('<a href="/arquivosbd/atos/one.doc">Salvar original</a>'
                '<a id="abrirPub" href="/arquivosbd/atos/one.pdf">Abrir publicação (pdf)</a>')
        receipt = Response(ROOT + 'atos/12', html.encode(), 200, {})
        self.assertEqual(list(_pdf_links(receipt)),
                         [('publisher_rendered_pdf', ROOT + 'arquivosbd/atos/one.pdf', None)])

    def test_signed_edition_preserves_exact_page_pointer(self):
        url = 'https://edicao.dom.sc.gov.br/2026/11/1795539774_edicao_5300_assinada.pdf'
        html = f'<a id="abrirPub" href="{url}#page=697">Abrir publicação (pdf)</a>'
        receipt = Response(ROOT + 'atos/12', html.encode(), 200, {})
        self.assertEqual(list(_pdf_links(receipt)), [('publisher_signed_edition', url, 697)])

    def test_dated_heading_accepts_city_caption_only_on_bound_issuer_link(self):
        from rebuild.listings.range_ciga import _issuer_heading
        from rebuild.listings.source_ciga import ciga_html

        root, label = entity_root('123'), 'Câmara Municipal de Exemplo'
        def check(body):
            page = ciga_html(Response(root, body.encode(), 200, {}))
            return _issuer_heading(page, root, label)
        valid = f'<h1><a href="?codigoEntidade=123&amp;r=site/portal">{label}</a><br><small>Exemplo</small></h1>'
        self.assertTrue(check(valid))
        self.assertTrue(check(f'<h1>{label}</h1>'))
        self.assertFalse(check(valid.replace('=123', '=456')))
        self.assertFalse(check(valid.replace('Câmara Municipal', 'Prefeitura')))
        self.assertFalse(check(f'<h1><a href="https://example.org/">{label}</a></h1>'))
        self.assertFalse(check(valid.replace('h1', 'h2')))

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
            read_bounded(Wire(encoded), 200, monotonic() + 5)
        with self.assertRaisesRegex(ValueError, 'response_byte_limit'):
            read_bounded(Wire(encoded), 100, monotonic() + 5, gzip_allowed=True)
        self.assertEqual(read_bounded(Wire(encoded), 200, monotonic() + 5, gzip_allowed=True), payload)
