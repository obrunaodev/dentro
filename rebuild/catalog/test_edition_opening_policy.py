"""Exercise complete-edital assertion boundaries without trusting designation inputs."""

from copy import deepcopy
from unittest import TestCase

from rebuild.catalog.edition_opening_policy import validate
from rebuild.listings.daily_edition_store import _same_candidate
from rebuild.listings.edition_role_lines import textual


ISSUER = 'Instituto de Serviços Federais'
CANDIDATE = {'source':'dou','agency':'Ministério de Serviços/'+ISSUER,'date':'2025-07-09'}
MANIFEST = {'opening_page':1,'capture':{}}


def review():
    return {'reviewer':'review owner','reason':'official exact full-edital evidence',
            'issuer_id':'institution:'+'1'*64,'issuer_scope':'federal-services',
            'issuer':{'page':1,'literal':ISSUER},
            'opening':{'page':1,'literal':'EDITAL 042/2025'},
            'declaration':{'page':1,'literal':'Torna pública a realização do Concurso Público.'},
            'signature':{'page':3,'literal':'8 de julho de 2025'},
            'offering':{'page':2,'literal':'Cargo 17: Analista Judiciário - Especialidade: Análise de Dados'},
            'designation':{'code':17,'title':'Analista Judiciário','area':None,'specialty':'Análise de Dados'}}


def prove(literal,page,*,role):
    start = 30 if literal.startswith(('Torna pública','CONCURSO PÚBLICO')) else 10
    return {'page':page,'start':start,'stop':start+len(literal.split()),'page_digest':'f'*64}


class CompleteOpeningTests(TestCase):
    def test_accepts_cross_page_role_and_independent_signed_date(self):
        data = validate(review(),CANDIDATE,MANIFEST,ISSUER,prove)
        self.assertEqual((data['number'],data['signed_on']),(42,'2025-07-08'))
        self.assertEqual((data['proofs']['opening']['page'],data['proofs']['offering']['page']),(1,2))

    def test_rejects_result_and_ambiguous_short_role(self):
        invalid = review()
        invalid['declaration']['literal'] = 'Torna público o resultado final do concurso público.'
        with self.assertRaisesRegex(ValueError,'original concurso'):
            validate(invalid,CANDIDATE,MANIFEST,ISSUER,prove)
        invalid = review()
        invalid['offering']['literal'] = 'Cargo Analista Judiciário, 3 vagas'
        invalid['designation'] = {'code':3,'title':'Analista','area':None,'specialty':None}
        with self.assertRaisesRegex(ValueError,'Offering code'):
            validate(invalid,CANDIDATE,MANIFEST,ISSUER,prove)
        invalid['designation']['code'] = None
        with self.assertRaisesRegex(ValueError,'complete opening role'):
            validate(invalid,CANDIDATE,MANIFEST,ISSUER,prove)

    def test_rejects_other_issuer_and_reversed_pages(self):
        with self.assertRaisesRegex(ValueError,'bind the registered issuer'):
            validate(review(),dict(CANDIDATE,agency='Instituição de Fora'),MANIFEST,ISSUER,prove)
        invalid = review()
        invalid['offering']['page'] = 1
        with self.assertRaisesRegex(ValueError,'not ordered'):
            validate(invalid,CANDIDATE,MANIFEST,ISSUER,prove)

    def test_printed_year_does_not_invent_signature_day(self):
        data = review()
        data['opening']['literal'] = 'EDITAL SGP/ISF Nº 042/2025'
        data['declaration']['literal'] = 'CONCURSO PÚBLICO DE PROVAS PARA O PROVIMENTO DE CARGOS'
        data['signature'] = None
        result = validate(data,CANDIDATE,MANIFEST,ISSUER,prove)
        self.assertEqual((result['edition_year'],result['signed_on']),(2025,None))
        data['opening']['literal'] = 'EDITAL 042'
        with self.assertRaisesRegex(ValueError,'original concurso'):
            validate(data,CANDIDATE,MANIFEST,ISSUER,prove)

    def test_role_cannot_truncate_the_printed_title_or_specialty(self):
        line = 'Cargo Analista Judiciário\nVagas: 3'
        evidence = {'owned_pages':{1:(line,0,len(line))}}
        with self.assertRaisesRegex(ValueError,'inside the original printed line'):
            textual(evidence,{'page':1,'word_start':0,'word_end':2})
        textual(evidence,{'page':1,'word_start':0,'word_end':3})
        wrapped = 'Cargo Analista\nJudiciário\nVagas: 3'
        source = {'owned_pages':{1:(wrapped,0,len(wrapped))}}
        with self.assertRaisesRegex(ValueError,'unresolved printed continuation'):
            textual(source,{'page':1,'word_start':0,'word_end':2})
        textual(source,{'page':1,'word_start':0,'word_end':3})
        data = review()
        data['designation']['specialty'] = 'Dados'
        with self.assertRaisesRegex(ValueError,'only part'):
            validate(data,CANDIDATE,MANIFEST,ISSUER,prove)

    def test_vacancy_clause_delimits_one_complete_printed_career(self):
        data = review()
        literal = '1 .1 . Vinte vagas do cargo da carreira de Especialista em Registros Públicos (ERP), nível I.'
        source = literal + '\n1 .2 . Requisitos complementares'
        textual({'owned_pages':{2:(source,0,len(source))}},
                {'page':2,'word_start':0,'word_end':len(literal.split())})
        data['offering'] = {'page':2,'literal':literal}
        data['designation'] = {'code':None,'title':'Especialista em Registros Públicos','area':None,'specialty':None}
        self.assertEqual(validate(data,CANDIDATE,MANIFEST,ISSUER,prove)['role'],data['designation'])
        data['designation']['title'] = 'Especialista em Registros'
        with self.assertRaisesRegex(ValueError,'complete opening role'):
            validate(data,CANDIDATE,MANIFEST,ISSUER,prove)

    def test_overlap_normalizes_transport_context_without_merging_changed_identity(self):
        first = {'publication':{'listing_url':'https://example.gov.br/1','excerpt':'one','page':39}}
        second = deepcopy(first)
        second['publication'].update(listing_url='https://example.gov.br/2',excerpt='two')
        self.assertTrue(_same_candidate(first,second))
        second['publication']['page'] = 40
        self.assertFalse(_same_candidate(first,second))
