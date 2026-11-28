"""Verify the registry-backed SIGPub scheduler uses exact original evidence."""

from datetime import date, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless

import psycopg

from rebuild.core.encoding import digest
from rebuild.listings.daily import run_one
from rebuild.listings.date_range import observe
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_sigpub import enroll, search_root
from rebuild.listings.source_url_registry import _record
from rebuild.listings.source_sigpub import _search


ROUTE = {'search_url': 'https://www.diariomunicipal.com.br/example/pesquisar',
         'entity_id': '78', 'label': 'Prefeitura de Exemplo'}
ORIGINAL = 'https://www.diariomunicipal.com.br/example/materia/12345678'
SCOPE = 'municipal:executive:31:3106200'


def listing(day, *, entity='78', card=None):
    return (f'<select><option value="{entity}" selected>Prefeitura de Exemplo</option></select>'
            f'<input name="busca_avancada[dataInicio]" value="{day}">'
            f'<input name="busca_avancada[dataFim]" value="{day}">'
            '<input name="busca_avancada[pagina]" value="1">'
            + (card or '<p class="busca-avancada__aviso">Nenhuma matéria encontrada com esses filtros.</p>')).encode()


def original_card(day):
    return (f'<li class="materia-card"><a href="{ORIGINAL}">Ato</a>'
            '<span class="materia-card__entidade">Prefeitura de Exemplo</span>'
            f'<dl><div><dt>Circulação</dt><dd>{day:%d/%m/%Y}</dd></div></dl></li>')


def observer_for(html, article=b'<p class="materia">Edital de concurso</p>', *, continuation=None):
    class FixtureFetch(OfficialFetch):
        def __init__(self, *args, **kwargs):
            def network(url, *unused, **options):
                if continuation and url == continuation:
                    return Response(url, b'', 503, {})
                raw = article if url == ORIGINAL else html if 'dataInicio' in url else b'<h1>Jornal</h1>'
                return Response(url, raw, 200, {'content-type': 'text/html'})

            super().__init__(*args, **kwargs, network=network)

    def observer(*args, **kwargs):
        return observe(*args, fetch_class=FixtureFetch, **kwargs)

    return observer


class SigpubRangeTests(TestCase):
    def test_later_listing_failure_preserves_first_page_original(self):
        with TemporaryDirectory() as folder:
            day = date(2026, 11, 22)
            task = ({'id': 'test'}, search_root(ROUTE),
                    {'adapter': 'sigpub', 'hosts': ['www.diariomunicipal.com.br'], 'entity_route': ROUTE}, day)
            next_url = _search(ROUTE, day.isoformat(), day.isoformat(), 2)
            markup = listing(day, card=original_card(day))
            markup += f'<a href="{next_url.replace("&", "&amp;")}" rel="next">Próxima</a>'.encode()
            receipt = observer_for(markup, continuation=next_url)(task, (day, day), Path(folder), {}, monotonic() + 5)
            self.assertEqual(receipt['state'], 'partial')
            self.assertEqual([item['url'] for item in receipt['original_documents']], [ORIGINAL])
            self.assertEqual(receipt['archive_coverage'][0]['next_page'], 2)

    def test_verified_empty_result_differs_from_wrong_entity_or_unrecognizable_page(self):
        with TemporaryDirectory() as folder:
            day = date(2026, 11, 22)
            task = ({'id': 'test'}, search_root(ROUTE),
                    {'adapter': 'sigpub', 'hosts': ['www.diariomunicipal.com.br'], 'entity_route': ROUTE}, day)
            for raw, expected in ((listing(day), 'checked'), (listing(day, entity='79'), 'blocked'),
                                  (b'<h1>Service unavailable</h1>', 'blocked')):
                receipt = observer_for(raw)(task, (day, day), Path(folder), {}, monotonic() + 5)
                self.assertEqual(receipt['state'], expected)
                self.assertEqual(receipt['publications'], [])

    @skipUnless(os.environ.get('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated migrated database required')
    def test_daily_schedule_uses_verified_scope_and_retains_original(self):
        with TemporaryDirectory() as folder, psycopg.connect(
                os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as connection:
            today, = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()
            day = today - timedelta(days=1)
            root = search_root(ROUTE)
            self.assertEqual(enroll(connection, SCOPE, today, 1), [])
            proof = {**ROUTE, 'verification': 'sigpub_entity_and_dated_article'}
            _record(connection, [SCOPE], 'diario', 'sigpub-fixture', day, root, proof)
            self.assertEqual(enroll(connection, 'municipal:legislative:31:3106200', today, 1), [])
            schedules = enroll(connection, SCOPE, today, 1)
            self.assertEqual(len(schedules), 1)
            self.assertEqual(enroll(connection, SCOPE, today, 1), schedules)

            work = Path(folder)
            raw = b'<p class="materia">Edital de concurso</p>'
            complete = run_one(connection, work, range_observer=observer_for(listing(day, card=original_card(day)), raw))
            self.assertEqual(complete['state'], 'complete')
            self.assertEqual(run_one(connection, work)['state'], 'idle')
            self.assertEqual((work / 'bodies' / digest(raw)).read_bytes(), raw)
            observation = (work / complete['result']['checkpoint_file']).read_text()
            self.assertIn(ORIGINAL, observation)
            self.assertIn(digest(raw), observation)
