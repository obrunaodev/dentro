"""Keep only explicitly indexed editions and preserve supplements."""

from datetime import date
from unittest import TestCase

from rebuild.listings.range_dated_pdf_archive import _listed
from rebuild.listings.range_http import Response


class DatedEditionTests(TestCase):
    def test_requires_caption_publisher_and_exact_window(self):
        base = 'https://publisher.example.gov.br/diario'
        day = date(2026, 11, 16)
        links = [
            ('/files/DCL+n%C2%BA+239+16+de+novembro+de+2026.pdf/id1', 'Ver edição'),
            ('/files/DCL+n%C2%BA+239+16+de+novembro+de+2026+-+Suplemento.pdf/id2', 'Ver edição'),
            ('/files/DCL+n%C2%BA+240+17+de+novembro+de+2026.pdf/id3', 'Ver edição'),
            ('/files/DCL+n%C2%BA+239+16+de+novembro+de+2026.pdf/id4', 'Outro documento'),
            ('https://other.example.gov.br/DCL+n%C2%BA+239+16+de+novembro+de+2026.pdf/id5', 'Ver edição'),
        ]
        html = ''.join(f'<a href="{target}">{label}</a>' for target, label in links)
        profile = {'hosts': ['publisher.example.gov.br'], 'edition_link_caption': 'Ver edição', 'masthead': 'DCL nº'}
        found = _listed(Response(base, html.encode(), 200, {}), profile, (day, day))
        self.assertEqual({url.rsplit('/', 1)[-1] for _, url, _ in found}, {'id1', 'id2'})
