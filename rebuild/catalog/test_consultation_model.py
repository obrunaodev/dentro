"""Check Qwen line selection, supporting evidence and the post-inference revision fence."""

import unittest

from rebuild.catalog.consultation_model import cited_span
from rebuild.catalog.official_consultation import consult


class ModelCitationTests(unittest.TestCase):
    def setUp(self):
        self.field = {'basis': 'role', 'field': 'place', 'digest': 'a' * 64, 'page': 12, 'offset': 80,
                      'title': 'Anexo', 'quote': 'FUNÇÃO: Arquiteta\r\nReferência: Évora\r\nLotação: Évora'}
        self.amendment = {'basis': 'confirmation', 'digest': 'b' * 64, 'page': 2, 'offset': 40,
                          'title': 'Retificação', 'quote': 'Permanece a lotação da vaga.'}
        self.current = {'mode': 'excerpts', 'citations': [self.field, self.amendment]}
        self.query = {'question': 'Onde trabalha a arquiteta?'}

    def test_line_selection_retains_the_official_context_and_rechecks_the_scope(self):
        def select(passages, question):
            self.assertEqual(passages, [self.field, self.amendment])
            self.assertEqual(question, self.query['question'])
            return {'first': 3, 'last': 3}

        reads = iter([self.current, self.current])
        result = consult(self.query, stored=lambda _: next(reads), select=select)
        self.assertEqual(result['mode'], 'qwen')
        fact, heading, confirmation = result['citations']
        self.assertEqual(fact['quote'], 'Lotação: Évora')
        self.assertEqual(fact['offset'], 80 + self.field['quote'].index('Lotação:'))
        self.assertEqual((heading['offset'], heading['quote']), (80, 'FUNÇÃO: Arquiteta'))
        self.assertEqual(confirmation, self.amendment)

    def test_identical_text_on_another_line_keeps_its_own_offset(self):
        field = self.field | {'quote': 'FUNÇÃO: Fiscal\nLotação: Iguatu\nLotação: Iguatu'}
        selected = cited_span([field], {'first': 3, 'last': 3})[0]
        self.assertEqual(selected['offset'], field['offset'] + field['quote'].rindex('Lotação'))

    def test_replaced_or_withdrawn_evidence_cannot_be_released_after_inference(self):
        changed = {'mode': 'incomplete', 'citations': []}
        reads = iter([self.current, changed])
        self.assertEqual(consult(self.query, stored=lambda _: next(reads),
                                 select=lambda *_: {'first': 3, 'last': 3}), changed)

    def test_insufficient_or_invented_span_stays_extractive(self):
        for selection in ({'first': 0, 'last': 0}, {'first': True, 'last': 1},
                          {'first': 2, 'last': 4}, {'first': 2, 'last': 1}, {'quote': 'another role'}):
            with self.subTest(selection=selection):
                result = consult(self.query, stored=lambda _: self.current, select=lambda *_: selection)
                self.assertEqual(result, self.current)

    def test_pay_table_heading_alone_is_insufficient(self):
        field = self.field | {'basis': 'pay_table', 'quote': 'Vencimento básico\nGrau I   R$ 3.215,00'}
        self.assertEqual(cited_span([field], {'first': 1, 'last': 1}), [])

    def test_role_answer_must_contain_the_requested_field(self):
        self.assertEqual(cited_span([self.field], {'first': 2, 'last': 2}), [])
        field = self.field | {'field': 'pay', 'quote': 'CARGO: Analista\nTaxa de inscrição: R$ 105,00\nSalário: R$ 4.215,00'}
        self.assertEqual(cited_span([field], {'first': 2, 'last': 2}), [])

    def test_selected_deadline_cannot_drop_its_wrapped_closing_date(self):
        clause = self.amendment | {'basis': 'correction', 'field': 'registration',
                                   'quote': 'Inscrições de 3 de abril até\n18 de abril às 16h, hora de Brasília.'}
        self.assertEqual(cited_span([clause], {'first': 1, 'last': 1}), [clause])
