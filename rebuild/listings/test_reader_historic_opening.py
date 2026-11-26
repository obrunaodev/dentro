"""Prevent historical projections from admitting announcements or borrowing signatures."""
from datetime import date
from unittest import TestCase

from rebuild.listings.reader_historic_opening import qualify


SCOPE = 'municipal:legislative:42:4200507'
ISSUER = 'Câmara de Vereadores de Vila do Cedro'
DAY = date(2025, 7, 17)
SOURCE = dict(url='https://diariomunicipal.sc.gov.br/atos/731', document_digest='1'*64, proof_id='2'*64)
TITLE = 'Extrato do Edital de Concurso Público nº 07/2025'
BODY = '''EDITAL DE CONCURSO PÚBLICO Nº 007/2025
A Câmara Municipal de Vila do Cedro, por meio de sua Presidente, torna pública a abertura de inscrições do concurso público para provimento de cargos efetivos.
Vila do Cedro (SC), 14 de julho de 2025.
Marina Alves
Presidente da Câmara Municipal
'''


def read(text=BODY, title=TITLE, day=DAY):
    return qualify(SCOPE, ISSUER, text, day, SOURCE, title)


class HistoricOpeningTests(TestCase):
    def test_republications_share_the_same_signed_identity(self):
        first = read()
        self.assertEqual(first['identity']['identifier'], '7/2025')
        self.assertEqual(first['identity']['signed_on'], '2025-07-14')
        self.assertEqual(first['identity'], read(day=date(2025, 7, 22))['identity'])
        self.assertEqual(first['source'], SOURCE)

    def test_reject_wrong_employer_identifier_or_subsequent_act(self):
        variants = [(BODY.replace('Câmara Municipal de Vila do Cedro, por', 'Câmara Municipal de Vila Grande, por'), TITLE),
                    (BODY, TITLE.replace('07/2025','03/2025')), (BODY, 'Retificação do ' + TITLE),
                    ('EDITAL DE CONVOCAÇÃO\n' + BODY, TITLE), (BODY, 'Resultado do concurso público 07/2025'),
                    (BODY.replace('por meio de sua Presidente', 'a Prefeitura de Vila Grande'), TITLE)]
        for text, title in variants:
            with self.subTest(text=text[:90], title=title):
                self.assertIsNone(read(text, title))

    def test_tenure_requires_an_actual_rule_for_appointment_to_the_existing_establishment(self):
        career = BODY.replace('provimento de cargos efetivos', 'preenchimento de categoria funcional, constante no quadro de pessoal')
        self.assertIsNone(read(career))
        operative = 'O candidato que não apresentar a habilitação exigida no ato da nomeação será desclassificado.'
        self.assertIsNotNone(read(career + operative))
        self.assertIsNone(read(career + operative + '\nO contrato de trabalho por prazo determinado terá seis meses.'))

    def test_out_of_town_signature_requires_confirmation_of_the_exact_employer(self):
        away = BODY.replace('Vila do Cedro (SC),','Cidade Vizinha-SC,')
        self.assertIsNone(read(away))
        self.assertIsNotNone(read(away.replace('Presidente da Câmara Municipal', 'Presidente - Câmara Municipal de Vila do Cedro/SC')))
        self.assertIsNone(read(BODY.replace('Presidente da Câmara Municipal', 'Presidente da Fundação Privada')))

    def test_conflicting_signatures_or_wrong_state_cannot_supply_a_signing_date(self):
        self.assertIsNone(read(BODY.replace('(SC)', '(SP)')))
        self.assertIsNone(read(BODY + '\nVila do Cedro/SC, 29 de julho de 2025.\nMarina Alves\nPresidente'))
        self.assertIsNone(read(BODY.replace('14 de julho de 2025', '1 de agosto de 2025')))

    def test_split_date_and_signed_on_one_line(self):
        split = BODY.replace('14 de julho', '14\nde julho').replace('Marina Alves\nPresidente', 'Marina Alves Presidente')
        self.assertEqual(read(split + '\nANEXO I – ATRIBUIÇÕES')['identity']['signed_on'], '2025-07-14')
