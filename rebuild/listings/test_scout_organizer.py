"""Verify links through public concurso detail pages without crossing card boundaries."""

from unittest import TestCase

from rebuild.listings.range_http import Response
from rebuild.listings.scout_organizer import referrals


ROOT = 'https://publisher.example.gov.br/concursos'
DETAIL = 'https://www.publisher.example.gov.br/certame'
PDF = 'https://gazette.example.gov.br/edition.pdf'
EVENT = 'https://organizer.example.org/contest/event'
CARD = f'''<div><div><label>Banca</label><a href="{EVENT}">Organizador</a></div>
<a href="{DETAIL}">Saiba mais</a></div>'''
OPENING = f'''<h2>Concurso público para o provimento de vagas</h2>
<a href="{PDF}#page=20">Edital Nº 72, de 13/05/2026, publicado no Diário Oficial Nº 87</a>'''


class DetailReferralTests(TestCase):
    def discover(self, card, opening):
        known = Response(ROOT, card.encode(), 200, {})

        def fetch(url, deadline):
            self.assertEqual(url, DETAIL)
            return Response(url, opening.encode(), 200, {})

        return list(referrals(ROOT, known, fetch, 100))

    def test_scoped_card_with_duplicate_button_classes_finds_original(self):
        found, = self.discover('<button class="a" class="b">Menu</button>' + CARD, OPENING)
        self.assertEqual(found[:2], (PDF, EVENT))
        self.assertEqual([page.url for page in found[2]], [ROOT, DETAIL])

    def test_declared_latin1_preserves_original_citations(self):
        from rebuild.listings.scout_organizer import _parse_referral_html

        html = ('<meta charset="iso-8859-1">' + OPENING).encode('latin1')
        self.assertIn('Edital Nº 72', ' '.join(_parse_referral_html(html).links[0]['text']))

    def test_ambiguous_card_and_multiple_openings_stay_unverified(self):
        ambiguous = CARD.replace('</div>\n<a', '<a href="https://another.example.org/event">Banca</a></div>\n<a')
        self.assertEqual(self.discover(ambiguous, OPENING), [])
        self.assertEqual(self.discover(CARD, OPENING + OPENING.replace('edition.pdf', 'other.pdf')), [])

    def test_conflicting_href_remains_rejected(self):
        broken = CARD.replace(f'href="{EVENT}"', f'href="{EVENT}" href="https://another.example.org/event"')
        self.assertEqual(self.discover(broken, OPENING), [])


class GazetteOpeningTests(TestCase):
    def test_printed_page_must_match_edition_and_original_heading(self):
        from datetime import date
        from rebuild.listings.scout_gazette_opening import _official_heading

        lines = ['PÁGINA 20', 'Diário Oficial', 'Nº 87, 14 DE MAIO DE 2026', '',
                 'SECRETARIA DE ESTADO', 'EDITAL Nº 72, DE 13 DE MAIO DE 2026',
                 'CONCURSO PÚBLICO PARA O PROVIMENTO DE VAGAS']
        signed, published = date(2026, 5, 13), date(2026, 5, 14)
        self.assertEqual(_official_heading(lines, 72, signed, 87, published, 20)[0],
                         'SECRETARIA DE ESTADO')
        with self.assertRaisesRegex(ValueError, 'edition'):
            _official_heading(lines, 72, signed, 87, published, 21)
        with self.assertRaisesRegex(ValueError, 'not a concurso opening'):
            _official_heading(lines[:-1] + ['RETIFICAÇÃO DO CONCURSO'], 72, signed, 87, published, 20)
        with self.assertRaisesRegex(ValueError, 'ambiguous'):
            _official_heading(lines + lines[-2:], 72, signed, 87, published, 20)
