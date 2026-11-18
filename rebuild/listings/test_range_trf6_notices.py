"""Exercise the TRF6 notice archive without assigning dates to malformed rows."""
from datetime import date
import unittest

from rebuild.listings.range_http import Response
from rebuild.listings.range_trf6_notices import HOME, NOTICES, PUBLICATIONS, scan_trf6_notices


class Trf6NoticeTests(unittest.TestCase):
    def test_preserves_dated_leads_when_an_older_row_has_no_publication_date(self):
        charter = HOME + 'carta-de-servicos-trf6/'
        library = 'https://portal.trf1.jus.br/dspace/handle/123/'
        markup = {
            HOME: f'<a href="{charter}">Carta de Serviços</a>',
            charter: f'<a href="{PUBLICATIONS}">Publicações</a>',
            PUBLICATIONS: f'<a href="{NOTICES}">Atos Administrativos Editais</a>',
            NOTICES: ('<figure class="wp-block-table"><table><tr><td>Data da Publicação</td><td>Ato</td></tr>'
                      f'<tr><td>06/03/2026</td><td><a href="{library}101">Edital n. 1</a></td></tr>'
                      f'<tr><td>05/03/2026</td><td><a href="{library}102">Retificação</a></td></tr>'
                      f'<tr><td>04/03/2026</td><td><a href="{library}103">Edital n. 3</a></td></tr>'
                      f'<tr><td></td><td><a href="{library}104">Edital n. 4</a></td></tr></table></figure>'),
        }
        calls = []

        def read(url, *, parent=None):
            calls.append((url, parent))
            return Response(url, markup[url].encode(), 200, {'content-type': 'text/html; charset=utf-8'})

        def observe():
            result = {'archive_coverage': [], 'publications': [], 'gaps': []}
            day = date(2026, 3, 5)
            scan_trf6_notices(read(HOME), (day, day), read, result)
            return result

        result = observe()
        self.assertEqual(calls, [(HOME, None), (charter, HOME), (PUBLICATIONS, charter), (NOTICES, PUBLICATIONS)])
        self.assertEqual(result['archive_coverage'][0]['unqualified_rows'], 1)
        self.assertEqual(result['archive_coverage'][0]['status'], 'partial')
        self.assertEqual([(lead['title'], lead['date'], lead['url']) for lead in result['publications']],
                         [('Retificação', '2026-03-05', library + '102')])
        markup[NOTICES] = markup[NOTICES].replace('<td></td>', '<td>03/03/2026</td>')
        self.assertEqual(observe()['archive_coverage'][0]['status'], 'qualified')
