from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings.range_http import Response
from rebuild.listings.source_clic_index import scan


class ClicIndexTests(TestCase):
    def test_uses_linked_columns_and_ignores_expiration_as_publication_date(self):
        root = 'https://city.example.gov.br/contests'
        index = 'https://city.example.gov.br/updated-list'
        pages = {
            root: '<a href="/updated-list">Recent contests</a>',
            index: ('<table><tr><th>Carreira</th><th>Validade</th><th>Edital no DOC</th>'
                    '<th>Página do organizador</th></tr><tr><td>Analista</td><td>20/03/2028</td>'
                    '<td><a href="/official.pdf">Edital</a></td>'
                    '<td><a href="https://organizer.example.org/event">Banca</a></td></tr></table>'),
        }

        def fetch(url, deadline):
            return Response(url,pages[url].encode(),200,{})

        with TemporaryDirectory() as temporary:
            result = scan(root,'Recent contests',Path(temporary),monotonic()+10,fetch)
            self.assertEqual(result['index_url'],index)
            self.assertEqual(result['leads'],[{'career':'Analista',
                'opening_refs':['https://city.example.gov.br/official.pdf'],
                'organizer_refs':['https://organizer.example.org/event']}])
            pages[root] = '<a href="https://other.example.org/list">Recent contests</a>'
            with self.assertRaisesRegex(ValueError,'referral'):
                scan(root,'Recent contests',Path(temporary),monotonic()+10,fetch)
