"""Require real daily-reader replay before scheduling municipal archive referrals."""

from datetime import date
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase, skipUnless

from rebuild.listings.municipal_archive_referrals import qualify
from rebuild.transport.http import Response
from rebuild.transport.bodies import retain
from rebuild.listings.test_municipal_archive_referrals import pdf


SCOPE = 'municipal:executive:31:3106200'
OTHER = 'municipal:legislative:31:3106200'
PORTAL = 'https://town.example.gov.br/'
ARCHIVE = 'https://archive.example.org/'
AUTHORITY = 'Prefeitura Municipal de Belo Horizonte'
DAY = date(2026,11,25)


def referral(folder, rows, contents):
    listing = ''.join(f'<a href="{href}">{label}</a>' for href,label in rows).encode()
    calls = []
    def fetch(url, deadline):
        calls.append(url)
        if url == ARCHIVE:
            return Response(url, listing, 200, {'content-type':'text/html'})
        return Response(url, contents[url.removeprefix(ARCHIVE)], 200, {})
    evidence = {'root':PORTAL,'root_sha256':retain(folder,f'<a href="{ARCHIVE}">Diario oficial</a>'.encode()),
                'authority':AUTHORITY}
    routes, _ = qualify(SCOPE,evidence,DAY,folder,monotonic()+20,fetch,[])
    return routes[0][3], calls


class MunicipalDailyReferralTests(TestCase):
    def test_full_witness_reuses_pdf_and_fails_closed_on_other_edition_or_unhandled_listing(self):
        label = 'Edicao 25/11/2026'
        first, second = 'main.pdf', 'extra.pdf'
        good = pdf(['Diario oficial', AUTHORITY, '25/11/2026'])
        with TemporaryDirectory() as d:
            for bad in (pdf(['Diario oficial',AUTHORITY+' do Sul','25/11/2026']),
                        pdf(['Diario oficial', '25/11/2026', 'DECRETO 3/2026',AUTHORITY]),
                        pdf(['Diario oficial',AUTHORITY, '24/11/2026']), b'file unavailable'):
                proof, _ = referral(Path(d),[(first,label),(second,label+' - suplemento')],{first:good,second:bad})
                self.assertEqual(proof['daily_reader']['state'],'held')
            proof, calls = referral(Path(d),[(first,label)],{first:good})
            self.assertEqual(proof['daily_reader']['originals'],{ARCHIVE+first:proof['original_sha256']})
            self.assertEqual(calls, [ARCHIVE,ARCHIVE+first])
            proof, _ = referral(Path(d),[(first,'25/11/2026')],{first:good})
            self.assertEqual(proof['daily_reader']['reason'],'date_absence_unproven')

    @skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated PostgreSQL required')
    def test_enrollment_rechecks_exact_scope_and_never_schedules_held_or_repeated_evidence(self):
        from psycopg import connect
        from rebuild.listings.publisher_schedule_batch import enroll_batch
        from rebuild.listings.range_municipal_referral import enroll
        from rebuild.listings.source_url_registry import _record

        with TemporaryDirectory() as d, connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'],autocommit=True) as db:
            good = pdf(['Diario oficial',AUTHORITY, '25/11/2026'])
            proof, _ = referral(Path(d),[('a.pdf','Edicao 25/11/2026')],{'a.pdf':good})
            _record(db,[SCOPE],'diario','fixture-municipal',DAY,ARCHIVE,{**proof,'daily_reader':{'state':'held'}})
            self.assertEqual(enroll_batch(db,'municipal-edition',DAY,8,1), [])
            _record(db,[SCOPE],'diario','fixture-municipal',DAY,ARCHIVE,proof)
            with self.assertRaisesRegex(ValueError,'source-bound'):
                enroll(db,SCOPE,DAY,1,only_url=ARCHIVE)
            _record(db,[SCOPE],'orgao','fixture-portal',DAY,PORTAL,{'root_sha256':proof['issuer_portal_sha256']})
            result = enroll_batch(db,'municipal-edition',DAY,8,1)
            self.assertEqual([(row['scope'],row['url']) for row in result],[(SCOPE,ARCHIVE)])
            self.assertEqual(enroll_batch(db,'municipal-edition',DAY,8,1), [])
            _record(db,[OTHER],'diario','copied-proof',DAY,ARCHIVE,proof)
            with self.assertRaisesRegex(ValueError,'source-bound'):
                enroll(db,OTHER,DAY,1,only_url=ARCHIVE)
            from rebuild.listings.daily_store import set_enabled
            set_enabled(db,result[0]['schedule_key'],False)
