"""Check a qualified-opening grammar against the retained original CGU gazette page."""

from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase

from rebuild.native.adapter import extract_page as native_page
from rebuild.publishers.publisher import extract_page, validate
from rebuild.catalog.contest_opening import derive_opening, opening_edition
from rebuild.catalog.offering_policy import derive_role, same_opening_block


_PDF = Path(__file__).resolve().parents[2]/'docs/verification/dentro-rebuild/evidence/cgu-opening-20261009/dou-sec3-p155.pdf'
_SHA256 = '820df3f3b45f7766984049b7fe8cfb5411a17af2f68063c4a11f769cbd8459ec'
_SOURCE = ('https://pesquisa.in.gov.br/imprensa/servlet/INPDFViewer?captchafield=firstAccess'
           '&data=09%2F10%2F2026&jornal=530&pagina=155')
_ISSUER = 'Controladoria-Geral da União'


class AuthorizedOpeningTests(TestCase):
    @classmethod
    def setUpClass(cls):
        raw = _PDF.read_bytes()
        cls.reader = {'required_text':['EDITAL CGU Nº 1, DE 8 DE OUTUBRO DE 2026',_ISSUER],
                      'act_identifier':'EDITAL CGU Nº 1','act_date':'2026-10-08','publication_date':'2026-10-09',
                      'page_digest':_SHA256,'issuing_authority':_ISSUER,'gazette_name':'Diário Oficial da União',
                      'section':'3','page':155,'source_url':_SOURCE,'section_assertion':'Seção 3',
                      'source_locator':{'page_query_key':'pagina','date_query_key':'data'},
                      'publication_assertion':'Nº 192, sexta-feira, 9 de outubro de 2026'}
        # This fixture exercises reader assertions and native words before registry enrollment.
        cls.policy = {'schema_version':1,'reader':cls.reader,
                      'institution':{'name':_ISSUER,'institution_id':'test-cgu-institution',
                                     'directory_scope_key':'test-federal-directory','directory_provider':'test-gov-br',
                                     'directory_native_id':'https://www.gov.br/cgu/pt-br',
                                     'directory_policy_digest':'a'*64},
                      'relationship':{'publisher_url':'https://pesquisa.in.gov.br/',
                                      'publisher_name':'Diário Oficial da União',
                                      'effective_from':'2026-10-09','effective_until':'2026-10-09'}}
        cls.checksum = validate(cls.policy,raw,extract_page(raw))
        candidate = native_page(raw,1)
        cls.page_words = candidate['words']
        cls.words = cls.page_words[129:301]
        cls.scope = {'scope_id':'test-native-opening-range',
                     'proof':{'source':{'document_digest':candidate['document_sha256']}},
                     'fragments':[{'page':1,'part':0,'words':cls.words}]}

    def test_original_native_words_identify_issuer_serial_and_signed_year(self):
        self.assertEqual(self.checksum,_SHA256)
        opening = derive_opening('test-c2',self.policy,self.scope)
        self.assertEqual(opening_edition(opening),('test-cgu-institution',1,2026))
        self.assertEqual(opening['opening'],{'identifier':'EDITAL CGU Nº 1','number':'1','act_date':'2026-10-08'})
        self.assertEqual(opening['publication']['publication_date'],'2026-10-09')
        self.assertEqual(opening['subject'],{'roles':'Auditor Federal de Finanças e Controle (AFFC)',
                                             'scope':'vacancies_and_reserve'})

    def test_late_or_unbound_declarations_do_not_identify_an_opening(self):
        for changed in ('retificação','unrelated_issuer','wrong_date','clipped_statement','wrong_role','wrong_digest'):
            with self.subTest(changed=changed):
                policy,scope = deepcopy(self.policy),deepcopy(self.scope)
                reader = policy['reader']
                words = scope['fragments'][0]['words']
                if changed in ('retificação','wrong_role'):
                    old,new = ('realização','retificação') if changed=='retificação' else ('AUDITOR','TÉCNICO')
                    next(word for word in words if word['text']==old)['text'] = new
                elif changed=='unrelated_issuer':
                    policy['institution']['name'] = reader['issuing_authority'] = 'Test Issuer'
                elif changed=='wrong_date':
                    reader['act_date'] = '2026-10-09'
                elif changed=='clipped_statement':
                    words.pop()
                else:
                    scope['proof']['source']['document_digest'] = 'b'*64
                self.assertIsNone(derive_opening('test-c2',policy,scope))

    def test_exact_cgu_specialty_without_a_printed_area(self):
        raw = _PDF.read_bytes()
        policy_path = _PDF.parent.parent/'cgu-registry-20261118/opening-publisher-policy.json'
        policy = json.loads(policy_path.read_bytes())
        bounds = {'start':710,'stop':728}
        words = self.page_words[bounds['start']:bounds['stop']]
        literal = ' '.join(word['text'] for word in words)
        self.assertIn('ESPECIALIDADE: TECNOLOGIA DA INFORMAÇÃO - CIÊNCIA DE DADOS',literal)
        scope = deepcopy(self.scope)
        scope['fragments'][0]['words'] = words
        self.assertIsNone(derive_role('test-c2',policy,scope))
        policy['reader']['required_text'].append(literal)
        self.assertEqual(validate(policy,raw,extract_page(raw)),_SHA256)
        role = derive_role('test-c2',policy,scope)
        self.assertEqual(role['designation'],{'area':None,'code':2,'title':'Auditor Federal de Finanças e Controle (Affc)',
                                             'specialty':'Tecnologia da Informação - Ciência de Dados'})
        self.assertFalse(same_opening_block(self.page_words,{'start':129,'stop':301},bounds))

        for start,stop in ((710,727),(729,747),(710,747)):
            with self.subTest(start=start,stop=stop):
                scope['fragments'][0]['words'] = self.page_words[start:stop]
                self.assertIsNone(derive_role('test-c2',policy,scope))
        ambiguous = 'CARGO 2: AUDITOR - ESPECIALIDADE: TI - ESPECIALIDADE: DADOS'
        policy['reader']['required_text'].append(ambiguous)
        scope['fragments'][0]['words'] = [{'text':word} for word in ambiguous.split()]
        self.assertIsNone(derive_role('test-c2',policy,scope))

    def test_original_complete_numbered_heading_binds_one_role_to_the_opening(self):
        raw = _PDF.read_bytes()
        policy = json.loads((_PDF.parent.parent/'cgu-registry-20261118/opening-publisher-policy.json').read_bytes())
        opening,heading = {'start':129,'stop':301},{'start':709,'stop':728}
        scope = deepcopy(self.scope)
        words = self.page_words[heading['start']:heading['stop']]
        scope['fragments'][0]['words'] = words
        policy['reader']['required_text'].append(' '.join(word['text'] for word in words[1:]))
        self.assertEqual(validate(policy,raw,extract_page(raw)),_SHA256)
        role = derive_role('test-c2',policy,scope)
        self.assertEqual(role['numbered_heading'],'2.1.2')
        self.assertEqual(role['designation']['code'],2)
        self.assertIsNone(role['designation']['area'])
        self.assertTrue(same_opening_block(self.page_words,opening,heading))
        for changes in (((709,'2.1.3'),),((728,'2.1.2'),(730,'2:')),((659,'2.1.2'),(660,'Cargo'),(661,'2:')),
                        ((501,'2.2'),),((766,'4'),),((641,'EDITAL'),)):
            with self.subTest(changes=changes):
                page = deepcopy(self.page_words)
                for word,value in changes:
                    page[word]['text'] = value
                self.assertFalse(same_opening_block(page,opening,heading))
        self.assertFalse(same_opening_block(self.page_words,opening,{**heading,'start':710}))
        self.assertFalse(same_opening_block(self.page_words,opening,{**heading,'stop':727}))
