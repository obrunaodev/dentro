"""Exercise exact opening clauses and scope independently of any pilot issuer."""

from copy import deepcopy
from types import SimpleNamespace
from unittest import TestCase

from rebuild.catalog.handoff_contest_policy import derive_handoff_opening


ISSUER = 'Companhia Estadual de Serviços'
ACRONYM = 'CES'
EXTRACT = (f'EXTRATO DO EDITAL Nº 007/2026, CONCURSO PÚBLICO DA{ACRONYM}.\n'
           f'A{ISSUER.replace(" ", "")} – {ACRONYM}, no uso de suas atribuições legais, torna pública a '
           'realização de Concurso Público destinado à seleção de candidatos para o preenchimento de vagas '
           'do Quadro de Empregos Públicos da Empresa, sob o regime da Consolidação das Leis do Trabalho – CLT '
           'e demais normas estabelecidas em Edital nº 7/2026. Observam-se as regras do edital.')
DECLARATION = [f'A {ISSUER} – {ACRONYM}, em conformidade com o art. 37 da Constituição, estabelece as normas',
               'para a realização de Concurso Público destinado à admissão de candidatos para o preenchimento de',
               'vagas do Quadro de Empregos Públicos da Empresa, sob o regime da Consolidação das Leis do Trabalho',
               '– CLT, mediante as condições estabelecidas neste edital e em seus Anexos.']


def _fixture(*, heading='EDITAL DO CONCURSO PÚBLICO N° 7/2026, 28 DE JULHO DE 2026',
             declaration=DECLARATION, section='1. DAS DISPOSIÇÕES PRELIMINARES', notice=EXTRACT):
    source = {'origin_id':'origin','source_key':'root','receipt_binding':'receipt','document_digest':'digest','run_id':'run'}
    receipt = {'document_digest':'digest','scan_id':'current-scan'}
    binding = SimpleNamespace(identity='binding', policy=SimpleNamespace(legal_name=ISSUER,notice_acronym=ACRONYM,
                                                                       institution_id='registry-id'),
        snapshot=SimpleNamespace(notice={'text':notice},qualification={
            'qualification_id':'qualification','origin_id':'origin','range_day':{'publication_day':'2026-07-29'},
            'evidence':{'handoff':{'source_key':'root','receipt_binding':'receipt','current_receipt':receipt},
                        'notice':{'gazette_url':'https://example.gov.br','printed_page':26,'edition_id':42}}}))
    words = []
    selector = {'page':1,'candidate_id':'candidate','decision_id':'decision','decision_digest':'digest'}
    for row,line in enumerate([heading,*declaration,section]):
        for col,word in enumerate(line.split()):
            words.append({'text':word,'order':len(words),'bbox':[col*15,row*4,col*15+14,row*4+3]})
    stop = len(words)-len(section.split())
    window = {'source':dict(source),'native_policy_revision':1,'provenance':{'current_receipt':dict(receipt)},
              'pages':[{**selector,'state':'native_evidence','words':words}]}
    proof = {'source':source,'native_policy_revision':1}
    fragment = {**selector,'part':0,'start':0,'stop':stop,'words':deepcopy(words[:stop])}
    return {'proof':proof,'scope_id':'scope','fragments':[fragment]},window,binding


class HandoffOpeningPolicyTests(TestCase):
    def test_supports_independent_issuer_and_separates_printed_and_published_dates(self):
        result = derive_handoff_opening(*_fixture())
        self.assertEqual(result['opening'],{'identifier':'EDITAL Nº 7/2026','number':'7/2026','act_date':'2026-07-28'})
        self.assertEqual(result['publication']['publication_date'],'2026-07-29')
        self.assertEqual(result['issuer_binding_id'],'binding')
        self.assertEqual(result['subject']['regime_as_printed'],'CLT')

    def test_holds_correction_with_same_extract_heading_and_issuer(self):
        for altered in (EXTRACT.replace('torna pública a realização','cancela a realização'),
                        EXTRACT.replace('torna pública a realização','não torna pública a realização'),
                        EXTRACT.replace('torna pública a realização','suspende o ato e torna pública a realização'),
                        EXTRACT.replace('Edital nº 7/2026.','Edital nº 8/2026.'),
                        EXTRACT.replace('do Trabalho – CLT','do Trabalho – estatutário')):
            with self.subTest(altered=altered):
                self.assertIsNone(derive_handoff_opening(*_fixture(notice=altered)))

    def test_holds_unsupported_opening_date_and_retification(self):
        for heading in ('EDITAL DO CONCURSO PÚBLICO N° 7/2025, 28 DE JULHO DE 2026',
                        'EDITAL DO CONCURSO PÚBLICO N° 7/2026, 30 DE JULHO DE 2026',
                        'EDITAL DO CONCURSO PÚBLICO N° 7/2026, 30 DE FEVEREIRO DE 2026',
                        'RETIFICAÇÃO DO CONCURSO PÚBLICO N° 7/2026, 28 DE JULHO DE 2026'):
            with self.subTest(heading=heading):
                self.assertIsNone(derive_handoff_opening(*_fixture(heading=heading)))

    def test_holds_different_issuer_and_a_second_act(self):
        for first in (DECLARATION[0].replace(ISSUER,'Concessionária Comercial'),
                      DECLARATION[0].replace('o art. 37','o edital anterior que cancela o art. 37'),
                      DECLARATION[0].replace('estabelece as normas','não estabelece as normas')):
            self.assertIsNone(derive_handoff_opening(*_fixture(declaration=[first,*DECLARATION[1:]])))

    def test_different_clause_wording_can_prove_the_same_subject(self):
        notice = (f'EXTRATO DE EDITAL Nº 007/2026, CONCURSO PÚBLICO DA {ACRONYM}. '
                  f'A {ISSUER} — {ACRONYM}, torna pública a abertura do concurso público '
                  'para provimento de vagas no quadro de empregos públicos pelo regime da CLT conforme Edital nº 7/2026.')
        declaration = [f'A {ISSUER} - {ACRONYM}, considerando seu regulamento interno,',
                       'torna pública a abertura do concurso público para provimento de vagas no quadro',
                       'de empregos públicos pelo regime da CLT conforme as condições deste edital.']
        self.assertIsNotNone(derive_handoff_opening(*_fixture(notice=notice,declaration=declaration)))

    def test_does_not_borrow_clt_from_a_different_clause(self):
        altered = [*DECLARATION[:2],
                   DECLARATION[2].replace('da Empresa, sob','da Empresa. Outro certame é sob'),
                   DECLARATION[3]]
        self.assertIsNone(derive_handoff_opening(*_fixture(declaration=altered)))

    def test_rejects_a_quoted_opening_and_a_negated_employment_regime(self):
        for prefix in ('declara a nulidade do edital que ', 'submete à consulta pública a proposta de edital que '):
            with self.subTest(prefix=prefix):
                quote = EXTRACT.replace('no uso de suas atribuições legais, ',prefix)
                self.assertIsNone(derive_handoff_opening(*_fixture(notice=quote)))
                first = DECLARATION[0].replace('em conformidade com o art. 37 da Constituição, ',prefix)
                self.assertIsNone(derive_handoff_opening(*_fixture(declaration=[first,*DECLARATION[1:]])))
        altered = [*DECLARATION[:2],DECLARATION[2].replace('sob o regime','sem contratação sob o regime'),DECLARATION[3]]
        self.assertIsNone(derive_handoff_opening(*_fixture(declaration=altered)))

    def test_holds_alternate_origin_stale_receipt_and_unusable_boundary(self):
        scope,window,binding = _fixture()
        window['source']['origin_id'] = 'mirror'
        self.assertIsNone(derive_handoff_opening(scope,window,binding))
        scope,window,binding = _fixture()
        window['provenance']['current_receipt']['scan_id'] = 'superseded'
        self.assertIsNone(derive_handoff_opening(scope,window,binding))
        self.assertIsNone(derive_handoff_opening(*_fixture(section='Texto intercalado')))
