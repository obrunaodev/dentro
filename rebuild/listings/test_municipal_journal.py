from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.core.encoding import digest
from rebuild.inventory.municipal_portals import issuer_in_title
from rebuild.listings.municipal_archive_referrals import qualify
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from rebuild.listings.range_municipal_referral import attest_listing, edition_gaps
from rebuild.listings.test_municipal_archive_referrals import pdf

SCOPE = 'municipal:executive:31:3106200'
PORTAL = 'https://cidade.mg.gov.br/'
ARCHIVE = PORTAL + 'diariooficial/'
NAME = 'Diario Oficial da Estancia Turistica de Belo Horizonte'
OWNER = 'Prefeitura Estancia Turistica Belo Horizonte'
DAY = date(2026, 11, 25)


def listing(archive, heading, title):
    body = f'<title>{heading} – {title}</title><h1>{heading}</h1><a href="a.pdf">Edicao 25/11/2026</a>'
    return Response(archive, body.encode(), 200, {'content-type': 'text/html'})


class MunicipalJournalTests(TestCase):
    def lookup(self, bodies, archive=ARCHIVE, header=NAME, office=OWNER, printed=NAME, scope=SCOPE):
        portal = {'root': PORTAL, 'authority': 'Prefeitura de Belo Horizonte', 'root_sha256':
                  retain(bodies, f'<a href="{archive}"><img src="diario.png"></a>'.encode())}
        captured = {archive: listing(archive, header, office),
                    archive+'a.pdf': Response(archive+'a.pdf', pdf([printed[:14],printed[15:], '25/11/2026']), 200, {})}
        return qualify(scope, portal, DAY, bodies, monotonic()+15, lambda url, deadline: captured[url], [archive])[0]

    def test_complete_journal_and_repeated_portal_identity_bind_only_the_executive_source(self):
        issuer = 'Prefeitura Municipal de Belo Horizonte'
        self.assertTrue(issuer_in_title(issuer, OWNER))
        self.assertFalse(issuer_in_title(issuer, OWNER+' do Sul'))
        self.assertFalse(issuer_in_title(issuer, 'Camara Municipal – '+OWNER))
        with TemporaryDirectory() as tmp:
            routes = self.lookup(Path(tmp))
            self.assertEqual(len(routes), 1)
            ready = routes[0][3]['daily_reader']
            self.assertEqual((ready['state'], ready['issuer']), ('ready', issuer.lower()))
            self.assertEqual(routes[0][2], [SCOPE])
            profile = {'edition_journal': ready['edition_journal'], 'edition_scope': SCOPE}
            with self.assertRaisesRegex(ValueError, 'ownership changed'):
                attest_listing(listing(ARCHIVE, NAME, 'Camara Municipal de Belo Horizonte'), profile)

    def test_wrong_town_power_or_origin_cannot_qualify_a_journal(self):
        with TemporaryDirectory() as tmp:
            for changes in ({'header': NAME+' do Sul'}, {'printed': NAME+' do Sul'},
                            {'office': 'Camara Municipal de Belo Horizonte'},
                            {'archive': 'https://gazeta.mg.gov.br/diariooficial/'},
                            {'scope': SCOPE.replace('executive', 'legislative')}):
                with self.subTest(changes=changes):
                    self.assertEqual(self.lookup(Path(tmp), **changes), [])

    def test_only_content_gaps_on_an_already_verified_edition_can_remain_for_processing(self):
        original = Response(ARCHIVE+'edition.pdf', b'edition bytes', 200, {})
        saved = {'edition_url': original.url, 'edition_sha256': digest(original.raw)}
        reasons = ['native_pdf_text_missing','edition_scan_body_unresolved','edition_scan_screening_deferred']
        result = {'editions': [saved], 'gaps': [{'url': original.url, 'reason': reason, 'page':2} for reason in reasons]}
        self.assertEqual(edition_gaps(result,original)[1:], (dict.fromkeys(reasons,1),None))
        for problem in ('edition_listing_incomplete','date_absence_unproven','advertised_edition_original_or_masthead_unverified'):
            result['gaps'].append({'url': original.url, 'reason': problem})
            self.assertEqual(edition_gaps(result,original)[-1], problem)
            result['gaps'].pop()
        result['editions'] = []
        self.assertIsNotNone(edition_gaps(result,original)[-1])
