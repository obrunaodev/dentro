"""Exercise the normative branch with a denied current site and a public historical archive."""
from datetime import date
import unittest

from rebuild.listings.range_court_dspace import _probe_normative_repository
from rebuild.listings.range_court_normative import KIND, legacy_cutoff, observe_legacy_cutoff
from rebuild.listings.range_http import Response, SourceFailure


COURT_HOME = 'https://www.trt10.jus.br/'
TRT10_HOME = COURT_HOME + 'normas/'
LEGACY = TRT10_HOME + '?pagina=atos_normativos/index.php'
CURRENT = 'https://atosnormativos.trt10.jus.br/'
CURRENT_INDEX = CURRENT + '?idTRT10M=91'
WARNING = ('<form id="trt10Search" action="/normas/atos_normativos/pesquisa_ato.php"><h1>Atos Normativos</h1>'
           '<p>Sistema atualizado com atos normativos até <b>30/11/2011</b>. Para documentos posteriores a esse período, '
           f'consulte o endereço: <a href="{CURRENT}">atosnormativos.trt10.jus.br</a></p></form>')


def _response(url, markup):
    return Response(url, markup.encode(), 200, {'content-type': 'text/html; charset=utf-8'})


class NormativeScopeTests(unittest.TestCase):
    def test_denied_current_archive_preserves_exact_official_cutoff(self):
        calls = []
        pages = {
            TRT10_HOME: (f'<a href="{CURRENT_INDEX}">Atos Normativos</a>'
                         f'<a href="{LEGACY}">Atos Normativos, Resoluções e Regimento Interno</a>'),
            LEGACY: WARNING,
        }

        def fetch(url, *, parent):
            calls.append((url, parent))
            if url == CURRENT_INDEX:
                raise SourceFailure('http_403')
            return _response(url, pages[url])

        fetch.hosts = {'www.trt10.jus.br'}
        result = {'gaps': [], 'archive_coverage': []}
        day = date(2026, 10, 4)
        _probe_normative_repository(_response(COURT_HOME, f'<a href="{TRT10_HOME}">Legislação</a>'),
                                    (day, day), fetch, {'court_key': 'trt10'}, result)
        self.assertEqual(calls, [(TRT10_HOME, COURT_HOME), (CURRENT_INDEX, TRT10_HOME), (LEGACY, TRT10_HOME)])
        self.assertEqual([(gap['kind'], gap['reason']) for gap in result['gaps']], [
            ('court_normative_repository', 'http_403'), (KIND, 'court_normative_legacy_outside_requested_window')])
        self.assertEqual(result['archive_coverage'][0]['coverage_ends_on'], '2011-11-30')

    def test_historical_cutoff_requires_the_repository_named_in_the_official_form(self):
        self.assertEqual(legacy_cutoff(_response(LEGACY, WARNING), LEGACY, CURRENT), date(2011, 11, 30))
        with self.assertRaisesRegex(SourceFailure, 'current_link_unverified'):
            legacy_cutoff(_response(LEGACY, WARNING.replace(CURRENT, 'https://example.com/')), LEGACY, CURRENT)

    def test_archive_follows_moved_link_and_corroborates_the_replacement_domain(self):
        home = 'https://portal.example.jus.br/legislacao/'
        archive = home + 'anteriores/'
        current = 'https://atos.example.jus.br/'
        page = WARNING.replace('atosnormativos.trt10.jus.br', 'atos.example.jus.br').replace('trt10Search','legado')
        result = {'gaps': [], 'archive_coverage': []}
        def fetch(url, *, parent):
            self.assertEqual((url,parent),(archive,home))
            return _response(url,page)
        observe_legacy_cutoff(_response(home, '<a href="anteriores/">Atos Normativos, Resoluções e Regimento Interno</a>'),
                              current,(date(2020,4,1),date(2020,4,1)),fetch,result)
        self.assertEqual(result['archive_coverage'][0]['url'], archive)
