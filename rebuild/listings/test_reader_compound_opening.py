"""Exercise municipal openings which have a separate dotted edital and concurso number."""

from datetime import date
from unittest import TestCase

from rebuild.listings.reader_compound_opening import compound_identifier
from rebuild.listings.reader_municipal_opening import qualify


DAY = date(2026, 9, 17)
LABEL = 'Câmara de Vereadores de Exemplo'
SOURCE = dict(url='https://diario.example.gov.br/original.pdf', document_digest='1'*64, proof_id='2'*64)
TEXT = """Edital de abertura N.º 07.02/2026
O Presidente da Câmara Legislativa do Município de Exemplo, Estado de Santa Catarina, no uso de suas atribuições,
torna pública a realização do Concurso Público veiculado por intermédio do Edital n.º 007/2026,
sob o regime estatutário, para o provimento de vagas do quadro de servidores efetivos do Poder Legislativo Municipal.
\fExemplo (SC), 15 de setembro de 2026
Maria Paula da Silva
Presidente da Câmara Legislativa
\fANEXO I - Modelos
"""


class CompoundOpeningTests(TestCase):
    def read(self, text, **changes):
        arguments = dict(scope='municipal:legislative:42:4200556', issuer=LABEL, published=DAY, source=SOURCE)
        return qualify(text=text, **(arguments | changes))

    def test_number_and_signing_date_come_from_the_original(self):
        act = self.read(TEXT)
        self.assertEqual((act['identity']['identifier'], act['identity']['signed_on']), ('7.2/2026', '2026-09-15'))
        self.assertEqual(act['beneficiary']['power'], 'legislative')
        self.assertEqual(act['facts'], {'it_status': 'unresolved'})
        self.assertEqual(compound_identifier('007.002.01','2026'), '7.2.1/2026')

    def test_unrelated_issuer_temporary_regime_and_number_conflicts_stay_held(self):
        for phrase, replacement in (
            ('Município de Exemplo','Município de Outra Cidade'),
            ('O Presidente','Em parceria com o Presidente'),
            ('torna pública','não torna pública'),
            ('torna pública','informa que outro órgão torna pública'),
            ('torna pública','revoga o edital anterior, que diz: torna pública'),
            ('Legislativo Municipal.', 'Legislativo Municipal de Outro Município.'),
            ('Santa Catarina','Mato Grosso'),
            ('007/2026','7/2025'),
            ('007/2026','8/2026'),
            ('07.02/2026','07.00/2026'),
            ('regime estatutário','regime temporário'),
            ('servidores efetivos','servidores temporários'),
            ('\fExemplo (SC)','\fA contratação será por tempo determinado.\nExemplo (SC)'),
        ):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                self.read(TEXT.replace(phrase,replacement))
        with self.assertRaises(ValueError):
            self.read(TEXT, scope='municipal:executive:42:4200556', issuer='Prefeitura Municipal de Exemplo')

    def test_wrong_signatory_and_example_signatures_cannot_date_an_opening(self):
        for phrase, replacement in (
            ('(SC)', '(MG)'),
            ('15 de setembro','18 de setembro'),
            ('15 de setembro','com efeitos contados a partir de 10 de setembro'),
            ('Presidente da Câmara Legislativa\n','Secretária da banca\n'),
            ('\fExemplo (SC)', '\fANEXO IV - Declaração\nExemplo (SC)'),
            ('\fANEXO I', '\nExemplo (SC), 16 de setembro de 2026\nMaria da Silva\nPresidente da Câmara Legislativa\fANEXO I'),
        ):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                self.read(TEXT.replace(phrase,replacement))
