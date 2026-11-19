"""Check distinct authority roles and preserve explicit multi-employer scope."""
from unittest import TestCase

from rebuild.listings.collective_authority import employer_scope


class EmployerScopeTests(TestCase):
    def test_direct_named_beneficiary_and_responsible_body_are_distinct(self):
        base = 'Art. 1º Autorizar a realização de concurso público'
        self.assertEqual(employer_scope(base + ' para o provimento de dez cargos no quadro de pessoal '
                                               'da Fundação de Pesquisa, conforme Anexo.'),
                         ('employer',['Fundação de Pesquisa']))
        self.assertEqual(employer_scope(base + ', sob responsabilidade do Ministério da Pesquisa, '
                                               'para a formação de cadastro de reserva.'),
                         ('responsible',['Ministério da Pesquisa']))
        with self.assertRaises(ValueError):
            employer_scope(base + ', sob responsabilidade do Ministério da Pesquisa, para provimento de vagas.')

    def test_multiple_organs_are_kept_and_omissions_are_rejected(self):
        text = ('Art. 1º Autorizar a realização de concurso público, distribuídos nos quadros de pessoal dos seguintes órgãos:\n'
                'I - Agência de Pesquisa: vinte cargos;\n'
                'II - Instituto de Ciência: dez cargos.\nArt. 2º Disposições gerais.')
        self.assertEqual(employer_scope(text),('multiple',['Agência de Pesquisa','Instituto de Ciência']))
        for changed in (text.replace('dez cargos', 'dez unidades'), text.replace('II -', 'I -')):
            with self.assertRaisesRegex(ValueError, 'organs_unverified'):
                employer_scope(changed)
