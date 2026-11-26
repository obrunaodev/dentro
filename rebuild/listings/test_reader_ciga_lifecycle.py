from datetime import date
from unittest import TestCase

from rebuild.listings.reader_ciga_lifecycle import confirmed_suspension

ORDER = """Decreto nº 09/2026, de 10 de março de 2026.
Lia Silva, Presidente da Câmara Municipal de Vereadores de Rio Claro, no uso das atribuições.
CONSIDERANDO a suspensão das atividades da banca organizadora;
DECRETA:
Art. 1º-Asuspensãocautelardo Concurso Público da Câmara Municipal, Edital nº 004/2025.
Art. 2º - A referida suspensão abrange todas as etapas e os prazos do concurso.
Câmara Municipal de Vereadores de Rio Claro, SC, em 10 de março de 2026.
Lia Silva
Presidente da Câmara Municipal de Vereadores"""


class MunicipalSuspension(TestCase):
    def read(self, text, title='DECRETO 09'):
        return confirmed_suspension('municipal:legislative:42:4200000', 'Câmara de Vereadores de Rio Claro',
                                    text, date(2026, 3, 11), {}, title)

    def test_whole_contest_signed_decree_uses_the_parent_year(self):
        act = self.read(ORDER)
        self.assertEqual((act.opening, act.lifecycle, act.signed), ('4/2025', 'suspended', date(2026,3,10)))

    def test_preamble_exceptions_and_mismatched_signature_are_insufficient(self):
        for original, replacement in (
                ('Asuspensãocautelardo Concurso Público', 'Suspender o contrato da banca do Concurso Público'),
                ('abrange todas as etapas', 'abrange a prova oral'), ('os prazos', 'os prazos, exceto os da prova oral'),
                ('004/2025.', '004/2025, para o cargo de técnico.'),
                ('Rio Claro, SC, em', 'Novo Rio Claro, SC, em'),
                ('Lia Silva\nPresidente', 'Lia Souza\nPresidente'),
                ('do concurso.', 'do Edital 08/2025.'), ('SC, em', 'PR, em'), ('Lia Silva\nPresidente', 'Lia Silva\nSecretária'),
                ('SC, em 10 de março', 'SC, em 11 de março')):
            document = ORDER.replace(original, replacement)
            with self.subTest(original=original):
                self.assertIsNone(self.read(document))
        self.assertIsNone(self.read(ORDER, 'Decreto 10'))
