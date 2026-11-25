"""Scope and provenance regressions for Amazonas' municipal institutional referrals."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from rebuild.blind.handoff_html import ListingHTML
from rebuild.inventory.am_institution_referrals import leads, mastheads
from rebuild.listings.range_http import Response
from tools.seed_am_institution_referrals import HOST, issuer, roster


class AMDirectoryTests(TestCase):
    def test_split_homepage_heading_excludes_other_hosts_and_articles(self):
        site = 'https://lago.am.gov.br/'
        body = ''.join(f'<a href="{url}"><div><h2>Prefeitura Municipal de</h2> {city}</div></a>'
                       for url, city in [(site, 'Lago'), ('/noticias', 'Outra'), ('https://other.gov.br/', 'Alheia')])
        self.assertEqual(['prefeitura municipal de lago'], mastheads(ListingHTML(body), site))

    def test_roster_to_named_government_portal_and_wrong_city(self):
        town = {'name': 'Lago', 'ibge_id': '1300000'}
        base, target = 'https://' + HOST, 'https://lago.am.gov.br/'
        bodies = {base+'/prefeituras': '<a href="/p/lago">Prefeitura de Lago</a>',
                  base+'/p/lago': f'<h1>Prefeitura de Lago</h1><a href="{target}">Site Institucional</a>',
                  target: '<h1>Prefeitura Municipal de Lago</h1>'}
        def network(url, *args, **kwargs):
            return Response(url, bodies[url].encode(), 200, {})
        with TemporaryDirectory() as tmp, patch('tools.seed_am_institution_referrals._one_request', network):
            evidence = Path(tmp)
            referral, = roster('executive', {'lago': town}, evidence)
            found = issuer(referral, evidence)
            self.assertEqual((found['scope'], found['url']), ('municipal:executive:13:1300000', target))
            self.assertTrue(all((evidence / found[k]).exists()
                                for k in ('directory_sha256', 'index_sha256', 'captured_portal_sha256')))
            bodies[target] = '<h1>Prefeitura Municipal de Lago Verde</h1>'
            with self.assertRaisesRegex(ValueError, 'identity_unverified'):
                issuer(referral, evidence)

    def test_amazonas_scope_cannot_supply_a_different_city_or_branch(self):
        rows = leads('municipal:executive:13:1300409')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['url'], 'https://www.barcelos.am.gov.br/')
        self.assertFalse(leads('municipal:legislative:13:1300409'))
        self.assertFalse(leads('municipal:executive:31:1300409'))
