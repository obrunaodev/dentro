from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.inventory.municipal_portals import issuer_in_title, leads
from rebuild.listings.municipal_archive_referrals import peer_links
from rebuild.listings.range_http import Response
from rebuild.listings.source_discovery_worker import _verified_portal


class GovernmentPortalTests(TestCase):
    def test_nominations_are_state_scoped_and_broken_evidence_is_held(self):
        town = {'name': 'Porto Velho', 'uf': 'RO', 'ibge_id': '1100205'}
        rows = leads('municipal:executive:11:1100205', town)
        self.assertTrue(any(r['seed_basis'] == 'community_nomination' for r in rows))
        self.assertTrue(all('.ro.gov.br' in r['url'] or '.ro.leg.br' in r['url'] for r in rows))
        self.assertEqual(leads('municipal:legislative:11:1100205', town), [])
        self.assertEqual(leads('municipal:executive:31:1100205', town), [])

    def test_redirect_to_different_tenant_cannot_register_the_hosted_institution(self):
        root = 'https://authority.example.org.br/p/example'
        other = 'https://authority.example.org.br/p/other'
        def fetch(url, deadline):
            if url == root:
                return Response(root, b'', 301, {'location': other})
            return Response(other, b'<title>Prefeitura de Exemplo</title>', 200, {})
        with TemporaryDirectory() as temp, self.assertRaisesRegex(ValueError, 'tenant_redirect_changed'):
            _verified_portal(dict(authority='Prefeitura de Exemplo', url=root, portal_type='hosted_transparency'),
                             Path(temp), monotonic()+2, fetch)

    def test_peer_cannot_grant_a_similarly_named_city_or_a_news_item(self):
        authority = 'Prefeitura Municipal de Exemplo'
        self.assertTrue(issuer_in_title(authority, 'Portal da Prefeitura de Exemplo - Governo Municipal'))
        self.assertFalse(issuer_in_title(authority, 'Prefeitura de Exemplo do Norte'))
        self.assertFalse(issuer_in_title(authority, 'Notícias sobre a Prefeitura de Exemplo'))
        self.assertFalse(issuer_in_title(authority, 'Câmara Municipal de Exemplo | Prefeitura de Exemplo'))
        self.assertTrue(issuer_in_title(authority, 'Prefeitura de Estância Turística de Exemplo | Gestão 2025-2028'))
        self.assertFalse(issuer_in_title(authority, 'Prefeitura de Estância Turística de Exemplo do Norte'))
        portal = 'https://council.example.leg.br/'
        city = 'https://example.ro.gov.br/'
        html = (f'<a href="{city}">Prefeitura Municipal</a>'
                '<a href="https://example.rs.gov.br/">Prefeitura Municipal</a>'
                '<a href="https://unscoped.leg.br/">Prefeitura Municipal</a>').encode()
        scope = 'municipal:executive:11:1100205'
        self.assertEqual(peer_links(scope, authority, portal, html, "RO"), [city])
        candidate = dict(authority=authority, url=city, seed_basis='sibling_referral')
        with TemporaryDirectory() as path:
            for heading, valid in [('Prefeitura de Exemplo', True), ('Prefeitura Municipal de Exemplo do Norte', False)]:
                def fetch(url, deadline):
                    raw = f'<span class="icon" class="secondary"></span><title>{heading}</title><meta name="description" content="{authority}">'.encode()
                    return Response(url, raw, 200, {'content-type':'text/html'})
                if valid:
                    self.assertEqual(_verified_portal(candidate, Path(path), monotonic()+3, fetch)['root'], city)
                else:
                    with self.assertRaisesRegex(ValueError, 'authority_unverified'):
                        _verified_portal(candidate, Path(path), monotonic()+3, fetch)
