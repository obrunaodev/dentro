import unittest
import hashlib
from app.passage_search import select_passages, document_passages


class PassageSearchTest(unittest.TestCase):
    def test_long_whitespace_regions_do_not_produce_embedding_requests(self):
        text = 'Beginning of table.' + ' ' * 7000 + 'End of table.'
        passages = list(document_passages([{'id': 'notice', 'title': 'Edital',
                                           'pages': [{'page': 1, 'text': text}]}]))
        self.assertTrue(passages)
        self.assertTrue(all(passage['text'].strip() for passage in passages))
        for passage in passages:
            evidence = passage['evidence']
            self.assertEqual(passage['text'], text[evidence['start_char']:evidence['end_char']])
    def test_passage_evidence_identifies_the_exact_stored_text_and_document(self):
        text = 'Vencimento inicial: R$ 8.000,00. Jornada: 30 horas.'
        result = select_passages('salário', [{'id': 'notice', 'title': 'Edital', 'sha256': 'document-digest',
            'url': 'https://publisher.example.org/notice.pdf', 'pages': [{'page': 2, 'text': text}]}])
        evidence = result[0]['evidence']
        self.assertEqual(text[evidence['start_char']:evidence['end_char']], result[0]['text'])
        self.assertEqual(evidence['text_sha256'], hashlib.sha256(result[0]['text'].encode()).hexdigest())
        self.assertEqual(evidence['sha256'], 'document-digest')
        self.assertEqual(evidence['url'], 'https://publisher.example.org/notice.pdf')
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
