"""Scope and provenance regressions for Amazonas' municipal institutional referrals."""

from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from rebuild.blind.handoff_html import ListingHTML
from rebuild.inventory.am_institution_referrals import leads, mastheads
from rebuild.listings.range_http import Response
from tools.seed_am_institution_referrals import HOST, issuer, roster
from tools.seed_am_audited_portals import proposals, verify, verify_render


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
        portal = 'https://www.barcelos.am.gov.br/'
        self.assertIn(portal, {r['url'] for r in rows})
        self.assertNotIn(portal, {r['url'] for r in leads('municipal:legislative:13:1300409')})
        self.assertFalse(leads('municipal:executive:31:1300409'))

    def test_auditor_overrides_old_tenant_for_one_power_only(self):
        old = f'https://{HOST}/p/lago-camara'
        current = f'https://{HOST}/p/lago'
        rows = [[2026, 'Câmara Municipal de Lago', 1, 0, 1300000, 0, 0, '', '', 'L', 'CAMARA', 1],
                [2026, 'Prefeitura Municipal de Lago', 0, 0, 1300000, 0, 0, '', '', 'E', 'PREF', 1]]
        data = {'ugs':rows, 'poderes':['Executivo', 'Legislativo'],
                'links':{'L':['', old], 'E':['', current]}}
        corrected = {'CAMARA':{'p':[[old, '2013 a 2025'], ['https://camara.am.leg.br/', '2026']]}}
        markup = ''.join(f'<script id="{name}" type="application/json">{json.dumps(obj)}</script>'
                         for name,obj in [('dadosPntp',data),('linksAtualizados',corrected)])
        found = list(proposals(markup.encode(), {'1300000':'Lago'}, 2026, 'x'))
        self.assertEqual([(r['scope'],r['url']) for r in found],
                         [('municipal:legislative:13:1300000','https://camara.am.leg.br/'),
                          ('municipal:executive:13:1300000',current)])
        self.assertEqual(found[1]['portal_type'], 'hosted_transparency')

    def test_shared_transparency_host_cannot_redirect_into_another_tenant(self):
        target = f'https://{HOST}/p/lago'
        row = {'authority':'Prefeitura Municipal de Lago','url':target,'portal_type':'hosted_transparency'}
        def network(url, *args, **kwargs):
            if url == target:
                return Response(url, b'', 302, {'location':'/p/outra'})
            return Response(url, b'<h1>Prefeitura de Lago</h1>', 200, {})
        with TemporaryDirectory() as tmp, patch('tools.seed_am_institution_referrals._one_request', network):
            with self.assertRaisesRegex(ValueError, 'tenant_changed'):
                verify(row, Path(tmp))

    def test_generic_js_shell_needs_its_own_final_origin_and_issuer(self):
        url = 'https://camara.am.gov.br/'
        row = {'url':url,'portal_type':'government_site','authority':'Câmara Municipal de Lago'}
        with TemporaryDirectory() as tmp:
            receipt = {'url':url, 'html':'<title>Câmara Municipal de Lago</title>'}
            self.assertEqual(verify_render(row,url,'html',receipt,Path(tmp))['representation'], 'browser_rendered')
            for changed in ({'url':'https://other.am.gov.br/'},{'html':'<title>Câmara Municipal de Lago Verde</title>'}):
                with self.assertRaisesRegex(ValueError,'unverified'):
                    verify_render(row,url,'html',{**receipt,**changed},Path(tmp))
