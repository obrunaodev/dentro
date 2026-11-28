"""Cover date-scoped calendar discovery, original identity, explicit absence and partial supplements."""
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest import TestCase

from rebuild.listings import source_issue_calendar as calendar
from rebuild.listings.date_range import observe
from rebuild.listings.range_directory_edition import scan
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.source_directory_edition import qualify
from rebuild.listings.test_dossier_daily import _fixture_pdf


ROOT = 'https://diario.example.gov.br/'
DAY = date(2026, 11, 26)
PROFILE = {'edition_scope': 'state:executive:00:-', 'edition_issuer': 'Exemplo'}
HOME = b'<input id="dataEdicaoPortal"><a id="downloadPdf"></a><script src="/theme/Q/js/home.js"></script>'
SCRIPT = b"'/apifront/portal/edicoes/edicoes_from_data/' + data + '.json'; '/portal/edicoes/download/' + edicao_id"
INDEX = ROOT.rstrip('/') + calendar.INDEX + DAY.isoformat() + '.json'


def member(identifier, supplement=0):
    return dict(id=identifier, data='26/11/2026', numero=1801, paginas=1, suplemento=supplement)


class CalendarTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.evidence = Path(folder.name)
        self.responses = {ROOT: HOME, ROOT+'theme/Q/js/home.js': SCRIPT}
        self.calls = []

    def fetch(self, url, *_args, **kwargs):
        self.calls.append((url,kwargs.get('parent')))
        return Response(url,self.responses[url],200,{'content-type':'text/html; charset=utf-8'})

    def run_scan(self):
        def fetch(url, **kwargs):
            return self.fetch(url, **kwargs)
        fetch.directory = self.evidence
        return scan(ROOT,DAY,fetch,PROFILE,monotonic()+20)

    def test_verified_main_and_supplement_and_id_replay(self):
        self.responses[INDEX] = json.dumps(dict(erro=False, data=DAY.isoformat(),
                                            itens=[member(40),member(40),member(42,1)])).encode()
        for id_, subtitle in ((40,'PODER EXECUTIVO'),(42,'SUPLEMENTO')):
            self.responses[ROOT.rstrip('/')+calendar.ORIGINAL+str(id_)] = _fixture_pdf(
                ['DIARIO OFICIAL DO ESTADO DE EXEMPLO','26/11/2026','No 1.801',
                 subtitle, 'ATOS DO PODER EXECUTIVO', 'Edital de concurso'])
        _, proof = qualify(dict(scope=PROFILE['edition_scope'], edition_issuer='Exemplo', url=ROOT),
                           DAY,self.evidence,monotonic()+20,self.fetch)
        self.assertEqual(proof['calendar_index_url'],INDEX)
        first = self.run_scan()
        self.assertEqual(first['gaps'],[])
        self.assertEqual(len(first['editions']),2)
        self.assertEqual(len(first['publications']),2)
        self.assertEqual(first,self.run_scan())
        self.assertIn((ROOT.rstrip('/')+calendar.ORIGINAL+'42',INDEX),self.calls)
        self.responses[ROOT.rstrip('/')+calendar.ORIGINAL+'42'] = self.responses[ROOT.rstrip('/')+calendar.ORIGINAL+'40']
        held = self.run_scan()
        self.assertEqual(len(held['editions']),1)
        self.assertEqual(held['gaps'][0]['reason'],'issue_calendar_original_identity_mismatch')

    def test_empty_day_requires_exact_publisher_response(self):
        self.responses[INDEX] = json.dumps(dict(erro=True, data=DAY.isoformat(), itens=[],
                                                msg='Edição não existente!')).encode()
        found = self.run_scan()
        self.assertEqual((found['editions'],found['publications'],found['gaps']),([],[],[]))
        proof, = found['archive_coverage']
        self.assertEqual((proof['date'],proof['url'],proof['status']),(DAY.isoformat(),INDEX,'verified_no_edition'))
        for url,key in ((INDEX,'sha256'),(ROOT,'listing_sha256'),(ROOT+'theme/Q/js/home.js','script_sha256')):
            self.assertEqual((self.evidence/proof[key]).read_bytes(),self.responses[url])
        for payload in (dict(erro=False,data='2026-11-25',itens=[member(15)]),
                        dict(erro=True,data=DAY.isoformat(),itens=[],msg='Erro ao buscar'),
                        dict(erro=False,data=DAY.isoformat(),itens=[member(1),member(1,1)]),
                        dict(erro=False,data=DAY.isoformat(),itens=[member(1)|{'data':'25/11/2026'}])):
            self.responses[INDEX] = json.dumps(payload).encode()
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                self.run_scan()

    def test_day_observer_distinguishes_proven_absence_from_unproven_or_wrong_date(self):
        self.responses[INDEX] = json.dumps(dict(erro=True,data=DAY.isoformat(),itens=[],
                                               msg='Edição não existente!')).encode()
        def transport(*args, **kwargs):
            return OfficialFetch(*args, **kwargs, network=lambda url,*_,**__: self.fetch(url))
        def day():
            profile = {**PROFILE,'protocol':'scoped-edition-daily','adapter':'portal','hosts':['diario.example.gov.br']}
            return observe(({'id':'state-diary'},ROOT,profile,DAY),(DAY,DAY),self.evidence,{},monotonic()+15,
                           fetch_class=transport)
        confirmed = day()
        self.assertEqual(confirmed['state'],'checked')
        self.assertEqual(confirmed['archive_coverage'][0]['date'],DAY.isoformat())
        self.assertEqual(confirmed['archive_coverage'][0]['sha256'],confirmed['requests'][-1]['sha256'])
        self.responses[INDEX] = self.responses[INDEX].replace(DAY.isoformat().encode(),b'2026-11-25')
        for markup in (HOME,b'<a href="/archive">Arquivo</a>'):
            self.responses[ROOT] = markup
            unconfirmed = day()
            self.assertEqual(unconfirmed['state'],'blocked')
            self.assertTrue(unconfirmed['gaps'])
            self.assertNotIn('archive_coverage',unconfirmed)

    def test_missing_script_or_cross_origin_never_requests_an_index(self):
        self.responses[ROOT] = HOME.replace(b'/theme/Q/js/home.js',b'https://othersite.gov.br/home.js')
        with self.assertRaisesRegex(ValueError,'script_identity'):
            self.run_scan()
        self.responses[ROOT] = HOME
        self.responses[ROOT+'theme/Q/js/home.js'] = b'// obsolete'
        with self.assertRaisesRegex(ValueError,'protocol_unverified'):
            self.run_scan()
        self.assertFalse(any(url==INDEX for url,_ in self.calls))

    def test_original_requires_exact_number_page_count_and_supplement(self):
        pages = ['DIARIO OFICIAL\nNo 1.801\nPODER EXECUTIVO\nFUNDAMENTO LEGAL: Lei Federal No 450\n'
                 'ATOS DO PODER EXECUTIVO\nDecreto No 420']
        calendar.verify_original(pages, (1801,1,0))
        for member in ((420,1,0),(450,1,0),(1801,2,0),(1801,1,1)):
            with self.subTest(member=member), self.assertRaisesRegex(ValueError,'identity_mismatch'):
                calendar.verify_original(pages,member)

    def test_distinct_ids_which_return_the_same_original_leave_a_gap(self):
        self.responses[INDEX] = json.dumps(dict(erro=False,data=DAY.isoformat(),itens=[member(30),member(31)])).encode()
        pdf = _fixture_pdf(['DIARIO OFICIAL DO ESTADO DE EXEMPLO','26/11/2026','No 1.801'])
        for id_ in (30,31):
            self.responses[ROOT.rstrip('/')+calendar.ORIGINAL+str(id_)] = pdf
        result = self.run_scan()
        self.assertEqual(len(result['editions']),1)
        self.assertEqual(result['gaps'][0]['reason'],'issue_calendar_duplicate_original_for_distinct_ids')
