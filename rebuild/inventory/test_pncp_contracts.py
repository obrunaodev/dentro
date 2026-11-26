"""Exercise legal-entity matching, official detail verification and resumable PostgreSQL page commits."""
from datetime import date, timedelta
import json
import os
from pathlib import Path
from unittest import TestCase, skipUnless
from urllib.parse import parse_qs, urlsplit
import psycopg

from rebuild.inventory.pncp_contract_batch import advance, lead_handoff, position, scheduled_day
from rebuild.inventory.pncp_contracts import PAGE_SIZE, eligibility, identity, verified_lead
from rebuild.inventory.pncp_scout_handoff import current_hints, matched_hint
from rebuild.listings.range_http import Response
from rebuild.listings.deepseek_scout import scout, verify

DAY = date(2026, 10, 8)
CNPJ = '12345678000100'


def contract(number, subject='Organização de concurso público para provimento de empregos públicos efetivos'):
    return dict(numeroControlePNCP=f'{CNPJ}-2-{number:06d}/2026', tipoContrato={'id':1}, tipoPessoa='PJ',
                orgaoEntidade={'cnpj':CNPJ,'razaoSocial':'Fundação Pública','poderId':'E','esferaId':'E'},
                unidadeOrgao={'ufSigla':'XX','codigoIbge':'9900000'}, dataAssinatura='2026-10-07',
                dataPublicacaoPncp='2026-10-08T12:00:00', objetoContrato=subject,
                nomeRazaoSocialFornecedor='Fundação Avaliação', niFornecedor='11223344000155')


def response(url, value):
    return Response(url,json.dumps(value).encode(),200,{})


class ContractIdentityTests(TestCase):
    def test_only_signed_corporate_recruitment_is_eligible(self):
        self.assertEqual(eligibility(contract(1)), 'signed_recruitment_lead')
        self.assertEqual(eligibility(contract(2,'Execução de concurso público')), 'review_recruitment_scope')
        for updates in [dict(tipoPessoa='PF'),dict(tipoContrato={'id':7}),dict(dataAssinatura=None),
                        dict(objetoContrato='Execução de concurso público para contratação temporária'),
                        dict(objetoContrato='Organização de concurso cultural para escolha de poesia'),
                        dict(objetoContrato='Apoio logístico para realização de concurso público para cargos efetivos'),
                        dict(objetoContrato='Locação de salas para realização de concurso público')]:
            self.assertIsNone(eligibility(contract(3) | updates))

    def test_supplier_mismatch_and_wrong_official_endpoint_are_withheld(self):
        row = contract(5)
        with self.assertRaisesRegex(ValueError,'disagree'):
            verified_lead(row,lambda url,_:response(url,row | {'niFornecedor':'99887766000123'}))
        with self.assertRaisesRegex(ValueError,'redirect'):
            verified_lead(row,lambda url,_:response(url+'x',row))
        result = verified_lead(row,lambda url,_:response(url,row))
        self.assertEqual((result['control'],result['supplier_cnpj']), (row['numeroControlePNCP'],row['niFornecedor']))
        self.assertNotIn('objetoContrato',result)
        self.assertNotIn('website',result)

    def test_contract_enriches_one_scout_search_without_verifying_its_event(self):
        lead=verified_lead(contract(5),lambda url,_:response(url,contract(5)))
        event='https://banca.example.org/concurso/9'
        root='https://municipio.example.gov.br/concursos'
        requests=[]
        def provider(key,path,payload):
            requests.append(path)
            if path.endswith('/search'):
                self.assertIn(lead['supplier'],payload['query'])
                return {'results':[{'url':event,'title':'Concurso'}]}
            question=json.loads(payload['messages'][-1]['content'])
            self.assertEqual(question['signed_organization_leads'][0]['pncp_id'],lead['control'])
            return {'choices':[{'message':{'content':'{"index":0}'}}]}
        self.assertEqual(scout('fixture',root,'banca',provider,contract_hints=[lead]), event)
        self.assertEqual(len(requests),2)
        empty=lambda url,_:Response(url,b'<main>Sem edital</main>',200,{})
        self.assertEqual(verify(root,event,Path('.'),empty,kind='banca')['status'],'held')


@skipUnless(os.getenv('DENTRO_PNCP_TEST_DSN'), 'Dedicated disposable PostgreSQL required')
class ContractBatchTests(TestCase):
    def setUp(self):
        self.db = self.enterContext(psycopg.connect(os.environ['DENTRO_PNCP_TEST_DSN'],autocommit=True))
        if self.db.info.dbname != 'pncp_regression':
            self.fail('A disposable pncp_regression database is required')
        self.db.execute('BEGIN')
        self.addCleanup(self.db.rollback)
        migrations=Path(__file__).parents[1]/'migrations/iaia'
        for n in ('0005','0006','0155','0156','0167'):
            self.db.execute(next(migrations.glob(n+'_*.sql')).read_text())
        self.first=[contract(i,'Manutenção de equipamento público') for i in range(1,PAGE_SIZE+1)]
        self.last=contract(PAGE_SIZE+1)

    def fetch(self,url,_):
        if url == identity(self.last)[1]:return response(url,self.last)
        page=int(parse_qs(urlsplit(url).query)['pagina'][0])
        rows=self.first if page==1 else [self.last]
        return response(url,{'numeroPagina':page,'totalPaginas':2,'totalRegistros':PAGE_SIZE+1,'data':rows})

    def test_interrupt_resume_and_replay(self):
        self.assertFalse(advance(self.db,DAY,self.fetch)['complete'])
        def interrupted(url,limit):
            if url==identity(self.last)[1]:raise TimeoutError('official endpoint timeout')
            return self.fetch(url,limit)
        with self.assertRaises(TimeoutError):
            advance(self.db,DAY,interrupted)
        self.assertEqual(position(self.db,DAY)['next_page'],2)
        self.assertEqual(lead_handoff(self.db,DAY,DAY),[])
        self.assertTrue(advance(self.db,DAY,self.fetch)['complete'])
        self.assertTrue(advance(self.db,DAY,lambda *_:self.fail('A completed page was fetched twice'))['complete'])
        self.assertEqual([x['control'] for x in lead_handoff(self.db,DAY,DAY)],[self.last['numeroControlePNCP']])

    def test_repeated_page_identity_keeps_scan_incomplete(self):
        advance(self.db,DAY,self.fetch)
        self.last=self.first[-1]
        with self.assertRaisesRegex(ValueError,'membership'):
            advance(self.db,DAY,self.fetch)
        self.assertFalse(position(self.db,DAY)['complete'])

    def test_dense_page_resumes_unseen_details_before_advancing(self):
        self.first[:13]=[contract(i) for i in range(1,14)]
        visited=[]
        def many(url,limit):
            if '/api/pncp/' in url:
                row=next(r for r in self.first if identity(r)[1]==url)
                visited.append(url)
                return response(url,row)
            return self.fetch(url,limit)
        first=advance(self.db,DAY,many)
        self.assertEqual((first['records_seen'],first['staged_leads'],first['next_page']),(0,12,1))
        self.assertEqual(lead_handoff(self.db,DAY,DAY),[])
        self.assertEqual(advance(self.db,DAY,many)['next_page'],2)
        self.assertEqual(len(set(visited)),len(visited))
        self.assertEqual(len(visited),13)

    def test_overlap_withholds_corrected_supplier_after_complete_recheck(self):
        today=DAY+timedelta(days=1)
        advance(self.db,DAY,self.fetch)
        advance(self.db,DAY,self.fetch)
        self.assertEqual(scheduled_day(self.db,DAY,today,{}),(DAY,today))
        self.last=self.last|{'objetoContrato':'Apoio logístico para realização de concurso público'}
        advance(self.db,DAY,self.fetch,checked_on=today)
        self.assertEqual(len(lead_handoff(self.db,DAY,DAY)),1)
        advance(self.db,DAY,self.fetch,checked_on=today)
        self.assertEqual(lead_handoff(self.db,DAY,DAY),[])
        self.assertIsNone(scheduled_day(self.db,DAY,today,{}))

    def test_public_contract_hint_needs_exact_issuer_and_power(self):
        self.last['orgaoEntidade'].update(esferaId='F',poderId='E')
        advance(self.db,DAY,self.fetch)
        completed=advance(self.db,DAY,self.fetch)
        self.assertIn('banca',completed['discovery_requests']['federal:executive:-:-'])
        ref='https://orgao.example.gov.br/concursos'
        self.db.execute('''INSERT INTO public.dentro_iaia_official_source_history
            (scope,kind,route_key,evidence_sha256,observed_on,url,evidence)
            VALUES ('federal:executive:-:-','orgao','issuer',%s,%s,%s,'{}')''',('1'*64,DAY,ref))
        def issuer(url,_):
            return Response(url,b'<footer>CNPJ: 12.345.678/0001-00</footer>',200,{})
        self.assertEqual(current_hints(self.db,'federal:executive:-:-',DAY,ref,issuer)[0]['control'],
                         self.last['numeroControlePNCP'])
        self.assertEqual(current_hints(self.db,'federal:legislative:-:-',DAY,ref,issuer),[])
        self.assertEqual(current_hints(self.db,'federal:executive:-:-',DAY,ref,
                                     lambda url,_:Response(url,b'<footer>CNPJ: 98.765.432/0001-00</footer>',200,{})),[])
        self.assertFalse(matched_hint('municipal:executive:52:5200000',{'issuer_cnpj':CNPJ,'power':'N'},
                                     b'<footer>CNPJ: 12.345.678/0001-00</footer>'))
