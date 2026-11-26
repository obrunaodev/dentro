"""Exercise role and correction retrieval using independent document layouts and titles."""

from unittest import TestCase

from rebuild.catalog.consultation_field_search import Page, field_hits, field_pages
from rebuild.catalog.consultation_fields import specific_question


def page(text, *, key='opening', number=1, date=''):
    return Page(('', 'https://arquivo.invalid/' + key, key, number), text, date)


def resolve(question, *pages):
    return field_hits(pages, specific_question(question))


class FieldSearchTests(TestCase):
    def test_preserve_entire_role_but_never_a_neighbor(self):
        text = ('CARGO: Arquiteto\nLOTAÇÃO: Aurora/SC\n\n'
                'FUNÇÃO: Químico de Solos\nJornada: 30 horas\nSALÁRIO BASE: R$ 3.753,00\n'
                + 'Descrição do trabalho. '*26 + '\nLOCAIS DAS VAGAS (CR): Arari/MA\n\n'
                'FUNÇÃO: Engenheiro\nLOTAÇÃO: Gurupi/TO')
        for question in ['Qual o salário do Químico de Solos?', 'Qual a lotação do Químico de Solos?']:
            hit, = resolve(question,page(text))
            self.assertEqual(hit.fragment.basis, 'role')
            self.assertEqual(hit.fragment.quote,text[text.index('FUNÇÃO: Químico'):text.index('FUNÇÃO: Engenheiro')].rstrip())
            self.assertEqual(text[hit.fragment.offset:][:len(hit.fragment.quote)],hit.fragment.quote)

    def test_unproven_longer_title_and_non_salary_money_do_not_answer(self):
        p = page('FUNÇÃO: Analista\nAuxílio transporte: R$ 360,00\nLOTAÇÃO: Fraiburgo/SC')
        self.assertFalse(resolve('Qual a lotação do Analista de Redes?',p))
        self.assertFalse(resolve('Qual o salário do Analista?',p))

    def test_pay_scans_the_bound_code_row_and_emits_exact_header(self):
        pay = page('Tabela da remuneração por nível\nTítulo  Vencimento  Total\n'
                   'Mestre   IV   R$ 4.100,00   R$ 5.200,00\nDoutor   VI   R$ 6.230,00   R$ 8.000,00')
        vacancies = page('Quadro de vagas por código.\nCódigo  Nível    Local de atuação\n'
                         '  07\n     BIOLOGIA (MESTRE)\n      30 horas    Picos/PI\n'
                         '  08\n     BIOLOGIA (DOUTOR)\n      30 horas    Parauapebas/PA',number=4)
        hits = resolve('Qual o vencimento para Biologia, código 07?',pay,vacancies)
        self.assertEqual([x.fragment.basis for x in hits], ['pay_table','vacancy','pay_table'])
        self.assertIn('4.100',hits[0].fragment.quote)
        self.assertNotIn('Doutor',hits[0].fragment.quote)
        self.assertNotIn('08',hits[1].fragment.quote)
        self.assertFalse(resolve('Qual o salário do Doutor, código 07?',pay,vacancies))
        self.assertFalse(resolve('Qual o salário para nível VI Mestre, código 07?',pay,vacancies))
        self.assertFalse(resolve('Qual o salário para código 09?',pay,vacancies))
        self.assertFalse(resolve('Qual o salário para Geologia, código 07?',pay,vacancies))

    def test_campus_replacement_precedes_compatible_confirmation(self):
        opening = page('FUNÇÃO: Bibliotecário\nLOTAÇÃO: Campus A')
        r1 = page('II – Fica alterada a lotação das vagas.\n\nOnde se lê:\nLotação: Campus A.\n\n'
                  'Leia-se:\nAs vagas deste edital serão lotadas no Campus B.',key='r1',date='2026-06-08')
        r2 = page('Permanecem inalteradas as regras anteriores, inclusive a lotação no Campus B, e as vagas.',
                  key='r2',date='2026-06-10')
        hits = resolve('Qual a lotação do Bibliotecário?',r2,opening,r1)
        self.assertEqual([x.fragment.basis for x in hits], ['correction','confirmation'])
        self.assertEqual(hits[0].fragment.quote,'As vagas deste edital serão lotadas no Campus B.')
        self.assertFalse(resolve('Qual a lotação do Economista?',opening,r1))
        contradiction=page(r2.text.replace('Campus B','Campus Z'),key='r3',date='2026-06-12')
        self.assertIsNone(resolve('Qual a lotação do Bibliotecário?',opening,r1,contradiction))

    def test_changed_role_cannot_redirect_another_role(self):
        opening = page('FUNÇÃO: Museólogo\nLOTAÇÃO: Campus Leste')
        change = page('II – Fica alterada a lotação para o cargo de Pintor.\n\n'
                      'Onde se lê:\nAs vagas deste edital serão lotadas no Campus Azul.\n\n'
                      'Leia-se:\nAs vagas deste edital serão lotadas no Campus Norte.',key='c',date='2026-06-08')
        self.assertIsNone(resolve('Qual a lotação do Museólogo?',opening,change))

    def test_withdrawal_never_resurrects_pay_city_or_deadline(self):
        for question, original, replacement in [
                ('Qual o prazo de inscrição?', 'As inscrições estarão abertas até 22/08/2026.',
                 'As inscrições ficam sem data definida.'),
                ('Qual o salário do Tradutor?', 'SALÁRIO BASE: R$ 4.560,00', 'Valor a definir em ato posterior.'),
                ('Qual a lotação do Tradutor?', 'LOTAÇÃO: Campus Norte', 'A instituição informará posteriormente.')]:
            with self.subTest(question=question):
                p=page('FUNÇÃO: Tradutor\n'+original)
                change=page('Onde se lê:\n'+original+'\n\nLeia-se:\n'+replacement,key='r1',date='2026-06-04')
                self.assertIsNone(resolve(question,p,change))

    def test_registration_discards_old_date_and_fee_deadline(self):
        r1=page('Onde se lê:\nAs inscrições estarão abertas até 10/08/2026.\n\nLeia-se:\n'
                'As inscrições estarão abertas das 8h de 01/08/2026 às 17h de 14/08/2026.\n\n'
                'Pagar a taxa de inscrição até 15/08/2026.',key='r1',date='2026-06-10')
        hit,=resolve('Qual o prazo de inscrição?',r1)
        self.assertEqual(hit.fragment.quote,'As inscrições estarão abertas das 8h de 01/08/2026 às 17h de 14/08/2026.')
        later=page('Fica suspenso o período das inscrições.',key='r2',date='2026-06-11')
        self.assertIsNone(resolve('Até quando fazer a inscrição?',later,r1))
        combined=page(r1.text+'\n\nIII – Fica suspenso o período das inscrições.',key='r',date='2026-06-10')
        self.assertIsNone(resolve('Até quando fazer a inscrição?',combined))

    def test_mixed_uncertain_and_unqualified_questions_hold(self):
        p=page('FUNÇÃO: Analista\nSALÁRIO: R$ 7.000,00\nLOTAÇÃO: Mossoró/RN')
        self.assertIsNone(resolve('Salário e lotação?',p))
        self.assertFalse(resolve('Onde vou trabalhar?',p))
        self.assertEqual(specific_question('Qual o salário?').field,'pay')
        self.assertEqual(specific_question('Onde vou trabalhar?').field,'place')
        self.assertEqual(specific_question('Qual o prazo de inscrição?').field,'registration')
        self.assertIsNone(field_hits(None,specific_question('Qual o salário?')))

    def test_consolidated_or_annulled_table_prevents_reuse_of_opening_row(self):
        for operation in ('consolidated','annulment'):
            acts = {('original-url','digest'):{'facts':{'vacancy_table_operation':operation}}}
            for text in ('Qual o salário do Museólogo?','Qual a lotação do Museólogo?'):
                with self.subTest(operation=operation,question=text):
                    self.assertIsNone(field_pages(None,'',(),acts,specific_question(text)))

    def test_unspecified_pay_requires_one_explicit_role(self):
        single=page('FUNÇÃO: arquivista. SALÁRIO BASE: R$ 4.300,00.')
        hit, = resolve('Qual é a remuneração?',single)
        self.assertEqual(hit.fragment.quote,single.text)
        other=page('CARGO: Analista. VENCIMENTO: R$ 4.800,00.',number=2)
        self.assertIsNone(resolve('Qual é a remuneração?',single,other))
