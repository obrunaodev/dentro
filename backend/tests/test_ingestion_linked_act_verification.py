"""Verify complete cited final-act evidence and reject uncertain relationships."""
import copy
import hashlib
import unittest

from app.ingestion_linked_act_verification import verify_linked_final_act


class LinkedActVerificationTest(unittest.TestCase):
    def setUp(self):
        self.document = {'url': 'https://official.gov.br/act.pdf', 'sha256': 'a' * 64}
        self.first = ('Publicado em: 24/04/2025 | Edição: 77\n'
                      'Órgão: Ministério da Educação/Instituto Público Exemplo\n'
                      '## EDITAL Nº 213, DE 22 DE ABRIL DE 2025\n'
                      'A Diretora-Geral do Instituto Público Exemplo, no uso de suas atribuições, resolve:\n'
                      '- 1 - HOMOLOGAR o concurso público de provas destinado ao provimento de vagas do quadro '
                      'de pessoal permanente do Instituto Público Exemplo, nos termos do Edital Geral de Concurso '
                      'Público nº 02/2024, e suas retificações, conforme especificado:\n')
        self.pages = [{'page': number, 'text': self.first if number == 1 else 'Tabela de classificação.',
                       'validation': {'accepted': True, 'stage': 'layout'}} for number in range(1, 6)]

    def verify(self, pages=None, notice='2/2024', issuer=None, total=5):
        return verify_linked_final_act(self.document, self.pages if pages is None else pages, total, notice,
                                       ['Instituto Público Exemplo'] if issuer is None else issuer)

    def test_returns_exact_boundaries_and_full_page_hashes(self):
        proof = self.verify()
        self.assertIsNotNone(proof)
        self.assertEqual(proof['notice_id'], '2/2024')
        self.assertEqual(proof['act_id'], '213/2025')
        self.assertEqual(proof['unit']['start']['line'], 3)
        self.assertEqual(proof['unit']['end']['line'], 5)
        self.assertTrue(proof['passage'].startswith('HOMOLOGAR'))
        self.assertEqual(proof['page_hashes'], [{'page': p['page'], 'text_sha256': hashlib.sha256(p['text'].encode()).hexdigest()} for p in self.pages])

    def test_rejects_missing_reordered_unaccepted_or_wrong_stage(self):
        self.assertIsNone(self.verify(self.pages[:-1]))
        self.assertIsNone(self.verify(list(reversed(self.pages))))
        for validation in ({'accepted': False, 'stage': 'layout'}, {'accepted': True, 'stage': 'native'}):
            pages = copy.deepcopy(self.pages)
            pages[2]['validation'] = validation
            self.assertIsNone(self.verify(pages))

    def test_rejects_wrong_or_ambiguous_edition_and_issuer(self):
        self.assertIsNone(self.verify(notice='6/2024'))
        self.assertIsNone(self.verify(issuer=['Outro Instituto']))
        pages = copy.deepcopy(self.pages)
        pages[0]['text'] = pages[0]['text'].replace('e suas retificações', 'nos termos do Edital nº 06/2024')
        self.assertIsNone(self.verify(pages))
        pages = copy.deepcopy(self.pages)
        pages[0]['text'] = pages[0]['text'].replace('Órgão:', 'Órgão: Outro Instituto\nÓrgão:')
        self.assertIsNone(self.verify(pages))
        pages = copy.deepcopy(self.pages)
        pages[0]['text'] = pages[0]['text'].replace('conforme especificado:', 'conforme especificado para as vagas do campus Belo Horizonte:')
        self.assertIsNone(self.verify(pages))

    def test_career_scope_must_match_the_opening_heading(self):
        pages = copy.deepcopy(self.pages)
        pages[0]['text'] = pages[0]['text'].replace(', nos termos', ', da carreira de cargos administrativos em educação, nos termos')
        heading = 'CONCURSO PÚBLICO PARA A CARREIRA DE CARGOS ADMINISTRATIVOS EM EDUCAÇÃO'
        verify = lambda body, opening: verify_linked_final_act(self.document, body, 5, '2/2024', ['Instituto Público Exemplo'], opening)
        self.assertIsNotNone(verify(pages, heading))
        self.assertIsNone(verify(pages, 'CONCURSO PÚBLICO PARA A CARREIRA DE ANALISTAS'))
        self.assertIsNone(verify(pages, heading + ' E DOCENTES'))
        pages[0]['text'] = pages[0]['text'].replace('em educação, nos termos', 'em educação do campus Exemplo, nos termos')
        self.assertIsNone(verify(pages, heading))

    def test_rejects_partial_or_multiple_acts_anywhere(self):
        for extra in ('Apenas para o cargo de Analista.', 'Referente ao cargo de Analista.',
                      'Limitada ao cargo de Analista.', 'Relativa aos cargos de Analista.',
                      'Em relação ao cargo de Analista.', 'Quanto ao cargo de Analista.',
                      'Restrito à unidade de Belo Horizonte.', 'Aplicável ao cargo de Analista.',
                      'A homologação é válida para o município de Belo Horizonte.',
                      'O resultado final restringe-se ao município de Belo Horizonte.',
                      'A homologação aplica-se aos candidatos do campus Belo Horizonte.',
                      'Os resultados apresentados referem-se ao campus Belo Horizonte.',
                      'A lista abaixo contempla os candidatos aprovados na unidade de Belo Horizonte.',
                      '2 - RETIFICAR o resultado.',
                      '## EDITAL Nº 214, DE 23 DE ABRIL DE 2025', '## PORTARIA Nº 214'):
            pages = copy.deepcopy(self.pages)
            pages[4]['text'] += '\n' + extra
            self.assertIsNone(self.verify(pages))


if __name__ == '__main__':
    unittest.main()
