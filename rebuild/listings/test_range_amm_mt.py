"""Check AMM-MT issuer, date, cursor and original article proof."""
from unittest import TestCase

from rebuild.listings.range_amm_mt import _listed_page, _next
from rebuild.listings.range_http import Response
from rebuild.listings.scout_organizer import _parse_referral_html
from rebuild.listings.source_amm_mt import ORIGIN, ROOT, entity, read_original


LABEL = 'Prefeitura Municipal de Exemplo'
ISSUER = {'entity_id': '46', 'short': 'pref. exemplo', 'label': LABEL}
DAY = '2026-11-23'
ACT = ORIGIN + 'publicacao/123/'


class AmmMtReaderTests(TestCase):
    def test_dated_listing_tracks_current_selected_id(self):
        raw = ('<select name="e" id="id_e"><option value="46" selected '
               f'data-full="{LABEL}">Pref. Exemplo</option></select>'
               f'<input id="id_dates" value="{DAY}">'
               '<ol id="publications-list"><li><a href="/publicacao/123/" title="Visualizar essa publicação.">'
               f'<div class="entity-title">{LABEL}</div><span class="date" '
               'title="Publicado em: 23 de Novembro de 2026">23/11/26</span></a></li></ol>').encode()
        page = _parse_referral_html(raw)
        self.assertEqual(entity(page, LABEL), ('46', 'pref. exemplo'))
        self.assertEqual(_listed_page(page, ISSUER, DAY), [(DAY, ACT)])
        foreign = raw.replace(LABEL.encode() + b'</div>', b'Outro emissor</div>')
        with self.assertRaisesRegex(ValueError, 'dated results'):
            _listed_page(_parse_referral_html(foreign), ISSUER, DAY)

    def test_continuation_cannot_redirect_to_another_issuer(self):
        raw = ('<nav id="paginate"><a href="/publicacoes/?e=47&amp;dates=2026-11-23'
               '&amp;sa=1234%2C123&amp;sb=">Próxima Página</a></nav>').encode()
        with self.assertRaisesRegex(ValueError, 'date or issuer'):
            _next(_parse_referral_html(raw), ROOT, '46', DAY)

    def test_original_body_requires_same_issuer_and_related_edition(self):
        raw = (f'<a href="/edicoes/?dates={DAY}" title="Edição relacionada a essa publicação">Edição</a>'
               '<article id="publication-info"><strong class="entity-title">Pref. Exemplo</strong>'
               '<div id="publication-text">Portaria original</div></article>').encode()
        obj = Response(ACT, raw, 200, {})
        self.assertEqual(read_original(obj, ACT, DAY, 'pref. exemplo'), 'Portaria original')
        with self.assertRaisesRegex(ValueError, 'issuer and edition date'):
            read_original(obj, ACT, '2026-11-24', 'pref. exemplo')
