"""Exercise explicit contest-level delegation and original-edital website referrals."""

from unittest import TestCase

from rebuild.catalog.organizer_referral import _assertions


_EXECUTION = ('1.2. O Concurso Público será regido por este edital, por seus Anexos, avisos, '
              'atos complementares e eventuais retificações, sendo sua execução de responsabilidade '
              'da Fundação Estadual até a homologação do resultado final.')
_REFERRAL = ('1.8. O edital completo deste Concurso Público estará disponível para consulta e download '
             'nos endereços eletrônicos www.instituicao.gov.br e www.publicacoes.org.br.')


def _fixture(execution=_EXECUTION, referral=_REFERRAL, following='1.3.'):
    pages, fragments = [], []
    for page,text,after in ((1,execution,following),(2,referral,'2.')):
        words = []
        for row,line in enumerate(('Texto anterior.',text,after)):
            for col,value in enumerate(line.split()):
                words.append({'text':value,'order':len(words),'bbox':[col*15,row*4,col*15+14,row*4+3]})
        checkpoint = {'page':page,'candidate_id':f'candidate-{page}','decision_id':f'decision-{page}',
                      'decision_digest':f'digest-{page}'}
        pages.append({**checkpoint,'state':'native_evidence','words':words})
        fragments.append({**checkpoint,'part':0,'start':2,'stop':len(words)-1,'words':words[2:-1]})
    source = {'origin_id':'exact-employer-receipt'}
    proof = {'source':source,'native_policy_revision':2}
    return {'proof':proof,'fragments':fragments},{**proof,'pages':pages}


class OrganizerReferralTests(TestCase):
    def test_execution_and_websites_are_separate_assertions(self):
        result = _assertions(*_fixture())
        self.assertEqual(result['execution']['banca_as_printed'],'Fundação Estadual')
        self.assertEqual(result['original_edital_referral']['discovery_roots'],
                         ['https://www.instituicao.gov.br/','https://www.publicacoes.org.br/'])
        self.assertEqual(set(result['execution']),{'banca_as_printed','mandate'})

    def test_stage_work_and_conditional_mandate_cannot_become_contest_execution(self):
        for clause in ('1.2. A Prova Objetiva é de responsabilidade da Fundação Estadual.',
                       _EXECUTION.replace('sua execução','a eventual execução'),
                       _EXECUTION.replace('sendo sua','não sendo sua')):
            self.assertIsNone(_assertions(*_fixture(execution=clause)))

    def test_annex_website_duplicates_and_url_paths_do_not_create_referral_authority(self):
        for clause in (_REFERRAL.replace('O edital completo','O Anexo VI'),
                       _REFERRAL.replace('www.publicacoes.org.br','www.instituicao.gov.br'),
                       _REFERRAL.replace('www.publicacoes.org.br','https://www.publicacoes.org.br/inscricoes')):
            self.assertIsNone(_assertions(*_fixture(referral=clause)))

    def test_requires_exact_current_receipt_and_adjacent_printed_boundary(self):
        scope,window = _fixture()
        window['source'] = {'origin_id':'different-receipt'}
        self.assertIsNone(_assertions(scope,window))
        self.assertIsNone(_assertions(*_fixture(following='1.4.')))
