"""Exercise official directory candidate scope, freshness and original-edition admission."""
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.inventory.authority_directories import directory_leads
from rebuild.listings.national_source_leads import institution_candidates, publisher_candidates
from rebuild.listings.range_http import Response
from rebuild.listings.source_directory_edition import qualify
from rebuild.listings.test_dossier_daily import _fixture_pdf


class AuthorityDirectoryTests(TestCase):
    def test_seed_is_only_an_input_in_its_exact_scope(self):
        states = {row['scope'].split(':')[2] for row in self._state_gazettes()}
        self.assertEqual(len(states), 27)
        rows = publisher_candidates('state:executive:51:-')
        self.assertTrue(rows)
        self.assertTrue(all(r['edition_issuer'] == 'Mato Grosso' for r in rows))
        self.assertFalse(any('.ms.gov.br' in row['url'] for row in rows))
        self.assertEqual(directory_leads('municipal:judiciary:51:5103403', 'diario'), [])
        self.assertTrue(institution_candidates('state:independent:25:-'))
        for row in self._state_gazettes():
            self.assertNotIn('edition_day', row)

    @staticmethod
    def _state_gazettes():
        import gzip
        import json
        from rebuild.listings.national_source_leads import INVENTORY
        with gzip.open(INVENTORY) as src:
            states = json.load(src)['states']
        return [row for state in states for row in directory_leads(f"state:executive:{state['ibge_id']}:-", 'diario')]

    def test_matching_date_masthead_and_official_pdf_are_all_required(self):
        today = date(2026, 11, 25)
        root = 'https://diario.exemplo.gov.br/'
        route = dict(scope='state:executive:51:-', url=root, edition_issuer='Mato Grosso')
        def check(place, issue_day, label='Diário Oficial 25-11-2026', href='/edition.pdf'):
            original = _fixture_pdf(['DIARIO OFICIAL - ESTADO DE ' + place, issue_day])
            html = f'<a href="{href}">{label}</a>'.encode()
            def fetch(url, deadline):
                self.assertIn(url, (root, root + 'edition.pdf'))
                return Response(url, html if url == root else original, 200, {})
            with TemporaryDirectory() as folder:
                return qualify(route, today, Path(folder), monotonic() + 15, fetch)
        _, receipt = check('MATO GROSSO', '25/11/2026')
        self.assertEqual(receipt['edition_day'], '2026-11-25')
        for data in [('MATO GROSSO DO SUL', '25/11/2026'),
                     ('MATO GROSSO', '24/11/2026'),
                     ('MATO GROSSO', '25/11/2026', 'Diário Oficial 25-11-2026', 'https://other.gov.br/edition.pdf'),
                     ('MATO GROSSO', '25/10/2026','Diário Oficial 25-10-2026')]:
            with self.subTest(data=data), self.assertRaisesRegex(ValueError, 'no matching dated original'):
                check(*data)

    def test_directory_acronym_and_optional_state_phrase_preserve_jurisdiction(self):
        from rebuild.inventory.authority_directories import issuer_matches
        authority = {'authority': 'Tribunal de Justiça de Mato Grosso', 'directory_acronym': 'TJMT'}
        self.assertTrue(issuer_matches(authority, 'Portal do Tribunal de Justiça do Estado de Mato Grosso'))
        self.assertTrue(issuer_matches(authority, 'TJMT | Portal'))
        self.assertFalse(issuer_matches(authority, 'Tribunal de Justiça do Estado de Mato Grosso do Sul'))
        self.assertFalse(issuer_matches(authority, 'TJMS | Portal'))

    def test_first_acts_signature_date_is_outside_the_edition_masthead(self):
        from rebuild.listings.source_directory_edition import _masthead
        scope = {'scope': 'state:executive:43:-', 'edition_issuer': 'Rio Grande do Sul'}
        day = date(2026, 11, 24)
        banner = 'Diário Oficial do Estado do Rio Grande do Sul\n'
        for boundary in ('ATOS DO PODER EXECUTIVO', 'DECRETO Nº 12'):
            with self.subTest(boundary=boundary):
                act = '\n'+boundary+' DE 23 DE NOVEMBRO DE 2026'
                self.assertEqual(_masthead([banner+'24 de novembro de 2026'+act],scope,day), day.isoformat())
                for unproved in (banner+act, banner+'24/11/2026 23/11/2026'+act):
                    with self.assertRaisesRegex(ValueError, 'ambiguous'):
                        _masthead([unproved],scope,day)

    def test_legacy_landing_page_does_not_qualify_as_current(self):
        from rebuild.inventory.authority_directories import retired_portal
        self.assertTrue(retired_portal(['Portal do Tribunal', 'Acesso ao antigo site de internet do Tribunal']))
        self.assertFalse(retired_portal(['Portal do Tribunal', 'Consulta ao arquivo de julgados antigos']))

    def test_requested_date_keeps_unread_extra_and_ignores_another_days_pdf(self):
        from rebuild.listings.range_directory_edition import scan
        day = date(2026, 11, 25)
        base = 'https://example.gov.br/'
        profile = dict(edition_scope='state:executive:51:-', edition_issuer='Mato Grosso')
        pdf = _fixture_pdf(['DIARIO OFICIAL DO ESTADO DE MATO GROSSO', '25/11/2026', 'Edital de concurso'])
        html = b'<li><a href="view">Diario Oficial 2026-11-25</a><a href="2026-11-25.pdf">Download (PDF)</a></li>'
        html += b'<a href="broken">Edicao extra 2026-11-25</a><a href="yesterday">Diario Oficial 2026-11-24</a>'
        with TemporaryDirectory() as folder:
            def fetch(url, **kw):
                self.assertNotIn(url,(base+'view',base+'yesterday'))
                if url == base:
                    return Response(url,html,200,{'content-type':'text/html'})
                return Response(url, pdf if url.endswith('.pdf') else b'error', 200, {})
            fetch.directory = Path(folder)
            found = scan(base, day, fetch, profile, monotonic()+12)
            self.assertEqual(len(found['editions']),1)
            self.assertEqual(len(found['publications']),1)
            self.assertEqual([g['url'] for g in found['gaps']], [base+'broken'])
            absent = scan(base, date(2026,11,23), fetch, profile, monotonic()+12)
            self.assertEqual(absent['gaps'][0]['reason'], 'date_absence_unproven')
