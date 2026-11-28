from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings.archive_imprint import printed_delegation
from rebuild.listings.municipal_archive_referrals import qualify
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from rebuild.listings.test_dioe_archive import COVER, DAY, INDEX, ISSUER, LANDING, PORTAL, ROOT, ROW, SCOPE, URL, index
from rebuild.listings.test_municipal_archive_referrals import pdf

BANNER = ['DIARIO OFICIAL', 'MUNICIPIO DE ADOLFO', '15/01/2020 Ano VI Edicao 488', ISSUER,
          'Site: www.adolfo.sp.gov.br', 'Diario: www.imprensaoficialmunicipal.com.br/adolfo']


class ArchiveImprintTests(TestCase):
    def test_first_party_pdf_delegates_only_its_own_issuer_and_exact_tenant(self):
        self.assertEqual(printed_delegation('\n'.join(BANNER), ISSUER, PORTAL, [ROOT]), ROOT)
        for replacement in (BANNER[:3] + BANNER[4:], BANNER[:4] + ['Camara Municipal'] + BANNER[4:],
                            BANNER[:-1] + [BANNER[-1] + '-do-sul'], BANNER[:-2] + ['Site: adversary.br', BANNER[-1]],
                            BANNER[:2] + ['Information updated'] + BANNER[3:]):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                printed_delegation('\n'.join(replacement), ISSUER, PORTAL, [ROOT])

    def test_archive_imprint_is_only_a_referral_and_current_dated_original_must_pass(self):
        archive, viewer, original = (PORTAL + s for s in ('portal/diario-oficial', 'issue/5', 'upload/doc.pdf'))
        def html(url, raw):
            return Response(url, raw, 200, {'content-type': 'text/html'})
        docs = {archive: html(archive, b'<a href="/issue/5">Ler online</a>'),
                viewer: html(viewer, b'''defaultUrl: {value: '/upload/doc.pdf'}'''),
                original: Response(original, pdf(BANNER), 200, {}), ROOT: html(ROOT, LANDING),
                INDEX: index([ROW]), URL: Response(URL, pdf(COVER), 200, {})}
        with TemporaryDirectory() as tmp:
            bodies = Path(tmp)
            issuer = dict(authority=ISSUER, root=PORTAL,
                          root_sha256=retain(bodies, f'<a href="{archive}">Diario oficial Imprensa Municipal Ver mais</a>'.encode()))
            def fetch(url, deadline):
                return docs.get(url, Response(url, b'', 404, {}))
            def run():
                return qualify(SCOPE, issuer, DAY, bodies, monotonic()+30, fetch, [ROOT])[0]
            rows = run()
            self.assertEqual(len(rows), 1)
            proof = rows[0][3]
            self.assertEqual([r['url'] for r in proof['archive_imprint']], [archive, viewer, original])
            self.assertTrue(all((bodies/r['sha256']).exists() for r in proof['archive_imprint']))
            self.assertEqual(proof['edition_day'], str(DAY))
            docs[URL] = Response(URL, pdf(['Unrelated']), 200, {})
            self.assertEqual(run(), [])
            docs[viewer] = html(viewer, b"""defaultUrl: {value: 'https://elsewhere.example/a.pdf'}""")
            self.assertEqual(run(), [])
