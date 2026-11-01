import unittest
from app.passage_search import select_passages


class PassageSearchTest(unittest.TestCase):
    def test_salary_question_also_retrieves_the_official_vencimento_table(self):
        documents = [{'id': 'notice', 'title': 'Edital', 'pages': [
            {'page': 1, 'text': 'Cargo de Analista de Tecnologia da Informação. Desenvolvimento de sistemas.'},
            {'page': 2, 'text': 'Vencimento inicial dos cargos: R$ 8.000,00. Jornada de 30 horas.'}]}]
        documents.append({'id': 'noise', 'title': 'Provas', 'pages': [
            {'page': number, 'text': 'Cargo de Analista de Tecnologia da Informação. Informática e sistemas.' * 30}
            for number in range(30)]})
        result = select_passages('salario e cargos em ti', documents)
        self.assertEqual((result[0]['document_id'], result[0]['page']), ('notice', 2))
        self.assertIn(2, [passage['page'] for passage in result])
        self.assertTrue(any('R$ 8.000,00' in passage['text'] for passage in result))

    def test_common_words_do_not_hide_it_notice_in_a_large_diary(self):
        noise = [{'page': index, 'text': 'Que para os servidores e para os serviços públicos. Tráfego viário e obras na avenida. ' * 60}
                 for index in range(1, 30)]
        pages = noise + [{'page': 30, 'text': 'CONCURSO PÚBLICO. Cargo de Analista de Informática. Inscrições até 15/11/2026.'}]
        result = select_passages('Quais concursos possuem cargos de TI e quais são as inscrições?',
                                 [{'id': 'diary', 'title': 'Diário', 'pages': pages}])
        self.assertEqual(result[0]['page'], 30)
        self.assertIn('15/11/2026', result[0]['text'])

    def test_duplicates_do_not_consume_all_the_context(self):
        documents = [{'id': 'first', 'title': 'Edital', 'pages': [{'page': i, 'text': 'Inscrição de candidatos.' * 10} for i in range(20)]},
                     {'id': 'second', 'title': 'Retificação', 'pages': [{'page': 1, 'text': 'Inscrição prorrogada até 15/11/2026.'}]}]
        result = select_passages('Qual o prazo de inscrição?', documents)
        self.assertEqual(len(result), 2)
        self.assertEqual({item['document_id'] for item in result}, {'first', 'second'})

    def test_output_is_bounded_and_unmatched_questions_still_receive_diverse_context(self):
        pages = [{'page': i, 'text': ('Conteúdo distinto número ' + str(i) + '. ') * 100} for i in range(20)]
        result = select_passages('Resuma', [{'id': 'source', 'title': 'Fonte', 'pages': pages}], budget=8000)
        self.assertGreater(len({item['page'] for item in result}), 1)
        self.assertLessEqual(sum(len(item['text']) for item in result), 8000)
        self.assertTrue(all('tokens' not in item for item in result))

    def test_malformed_document_is_rejected(self):
        with self.assertRaises(ValueError):
            select_passages('prazo', [{'id': 'x', 'title': 'x', 'pages': [{'page': 1, 'text': None}]}])
