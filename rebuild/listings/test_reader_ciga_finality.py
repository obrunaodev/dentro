"""Exercise municipal whole-concurso findings and their counterexamples."""
from copy import deepcopy
from datetime import date
from unittest import TestCase

from rebuild.institutions.source import digest
from rebuild.listings.reader_ciga_finality import finality_candidate, finality_facts
from rebuild.listings.reader_ciga_notices import _party, inspect

ISSUER = 'Câmara de Vereadores de Rio Claro'
SCOPE = 'municipal:legislative:42:4200000'
DAY = date(2026, 3, 11)
TITLE = 'Portaria nº 9/2026 Homologação do Concurso Público 01/2025'
AUTHORITY = 'Câmara Municipal de Vereadores de Rio Claro'
ORDER = f"""PORTARIA Nº 9/2026
“QUE HOMOLOGA O CONCURSO PÚBLICO Nº 01/2025 DA {AUTHORITY} – SC”.
O Presidente da {AUTHORITY} – SC, no uso das atribuições legais e regimentais,
RESOLVE:
Art. 1° - Fica homologado o C oncurso P úblico nº 01/2025, conforme resultado final anexado com a presente portaria.
Art. 2° - Esta Portaria entrará em vigor na data de sua publicação, ficando revogadas as disposições em contrário.
Gabinete da Presidência da Câmara de Vereadores Rio Claro, 10 de março de 2026.
Lia Silva
Presidente"""

ANNEX = """1.2 O concurso público será executado sob a responsabilidade da Universidade de Exemplo, doravante denominada UNE.
ANEXO III – CARGO, VAGA, REMUNERAÇÃO E CARGA HORÁRIA.
Cargo
Vagas
Remuneração
Carga HoráriaSemanal
Analista
01 + CR*
1.550,00
30h
Motorista
01 + CR*
1.200,00
30h
*Cadastro Reserva.
ANEXO IV – CRONOGRAMA"""
HEADER = f"""{AUTHORITY}/SC
CONCURSO PÚBLICO - 001/2025
ORGANIZAÇÃO: Universidade de Exemplo - UNE
HOMOLOGAÇÃO DO RESULTADO DEFINITIVO DO CONCURSO PÚBLICO (AMPLA CONCORRÊNCIA E PCD)"""


def page(role, n):
    return '\n'.join([HEADER, f'{role} - RIO CLARO', 'INSCRIÇÃO NOME NOTA FINAL POSIÇÃO',
                      '0000015 Maria Souza 7,00 1º Classificado Ampla Concorrência', f'Página {n} de 2'])


RESULT = page('Analista', 1)+'\n'+page('Motorista', 2)


class ApprovedPublication(TestCase):
    def setUp(self):
        party = _party(SCOPE, ISSUER)
        self.opening = dict(identity=dict(kind='edital', identifier='1/2025', signed_on='2025-02-01',
                                          issuer_id=party['institution_id']), lifecycle='edital_published',
                            beneficiary=party, source=dict(document_digest=digest(ANNEX.encode())), published_on='2025-02-02')
        self.notice = dict(identity=dict(kind='publicacao', issuer_id=party['institution_id']),
                           references=[self.opening['identity']], beneficiary=party, source=dict(document_digest='a'*64),
                           published_on=str(DAY))

    def read(self, text=ORDER, title=TITLE, opening=ANNEX, act=None):
        return finality_facts(self.opening, self.notice if act is None else act, opening, text, title)

    def test_order_uses_a_dated_officer_and_explicit_article_one(self):
        fact = self.read()['whole_homologation']
        self.assertEqual((fact['basis'], fact['act_document'], fact['opening_document']),
                         ('operative_declaration', 'a'*64, self.opening['source']['document_digest']))
        self.assertEqual(len(fact['proof_digest']), 64)
        notice = inspect(SCOPE, ISSUER, ORDER, DAY, self.notice['source'], publisher_title=TITLE)
        self.assertEqual((notice.kind, notice.identifier, notice.signed, notice.assess_finality),
                         ('publicacao', TITLE, DAY, True))

    def test_proposal_signature_scope_and_printed_identity_must_agree(self):
        for old, new in (('Fica homologado', 'Foi anteriormente homologado'), ('RESOLVE:', 'CONSIDERANDO:'),
                         ('Art. 1°', 'Art. 3°'), ('nº 01/2025, conforme', 'nº 02/2025, conforme'),
                         ('10 de março', '18 de março'), ('Lia Silva\nPresidente', 'Lia Silva\nSecretária'),
                         ('Gabinete da Presidência da Câmara de Vereadores Rio Claro',
                          'Gabinete da Presidência da Câmara de Vereadores Outro'),
                         ('em vigor', 'em vigor exclusivamente para o cargo de motorista'),
                         ('Art. 2°', 'Art. 2° — O cargo de contador fica reservado. Art. 3°')):
            with self.subTest(old=old, new=new):
                self.assertFalse(self.read(ORDER.replace(old, new)))
        self.assertFalse(self.read(title=TITLE.replace('9/2026', '10/2026')))
        self.assertFalse(self.read(title=TITLE.replace('01/2025', '02/2025')))
        other = deepcopy(self.notice)
        other['references'][0]['identifier'] = '9/2022'
        self.assertFalse(self.read(act=other))

    def test_result_requires_exact_universe_general_modality_and_complete_document(self):
        title = 'Concurso 01/2025 — homologação do resultado definitivo'
        self.assertEqual(self.read(RESULT, title)['whole_homologation']['basis'], 'all_opening_roles')
        for changed in (RESULT.replace('Motorista - RIO CLARO', 'Analista - RIO CLARO'),
                        RESULT.replace('01/2025', '02/2025'), RESULT.replace('AMPLA CONCORRÊNCIA E PCD', 'PCD'),
                        RESULT.replace('0000015 Maria Souza 7,00 1º', '0000015 Maria Souza 7,00 2º'),
                        RESULT.replace('/SC', '/PR'), RESULT.replace('Página 1 de 2', 'Página 2 de 2'),
                        RESULT.replace('ORGANIZAÇÃO: Universidade de Exemplo', 'ORGANIZAÇÃO: Universidade de Outro'),
                        RESULT+'\nA homologação é parcial.', RESULT.replace('Página 2 de 2','')):
            with self.subTest(change=changed[:300]):
                self.assertFalse(self.read(changed, title))
        for changed in (ANNEX.replace('Motorista\n01 + CR*', 'Motorista\nquantidade desconhecida'),
                        ANNEX.replace('ANEXO IV', 'Contador\n01 + CR*\n900,00\n30h\nANEXO IV')):
            self.assertFalse(self.read(RESULT, title, changed))
        self.assertFalse(self.read(RESULT, title+' (PCD)'))
        self.assertFalse(self.read(RESULT, title.replace('01/2025','03/2025')))

    def test_a_later_appointment_reciting_a_prior_disposition_is_neutral(self):
        text = (f'{AUTHORITY}\nConsiderando a homologação do resultado final do concurso público 01/2025, '
                'resolve nomear o candidato aprovado para o cargo de contador.')
        self.assertIsNone(finality_candidate(ISSUER, text, 'Portaria de nomeação'))
        self.assertFalse(self.read(text, 'Portaria de nomeação'))

    def test_single_role_classification_needs_explicit_publisher_approval_and_both_rankings(self):
        opening = """4.7 CARGO DE NÍVEL SUPERIOR:
Contador Descrição sumária: executar atividades contábeis.
Cargos Habilitação Profissional
Vagas
Carga
Horaria
Semanal
Vencimento
(R$)
Contador
Curso superior em contabilidade.
01 40 6.127,15
CÂMARA MUNICIPAL DE RIO CLARO"""
        title = f'Homologação da Classificação Final do Concurso Público nº 01/2025 {AUTHORITY}/SC'
        ranking = f"""Publicação da Classificação Final
Concurso Público nº 01/2025
{AUTHORITY}/SC
Inexistindo recursos protocolados, torna-se oficial a Classificação Final do Concurso Público nº 01/2025 da {AUTHORITY}/SC, conforme lista de classificados por cargo, representado pelo Anexo I desta publicação.
Rio Claro/SC, 10 de março de 2026.
Lia Silva
Presidente da {AUTHORITY}"""
        table = '\nINSCRIÇÃO\nNOME DE IDENTIFICAÇÃO\nNOTA FINAL\nPOSIÇÃO L. VAGA\n12345\nMaria Souza\n7,00\n1º'
        ranking += '\nANEXO I – Classificação Final (AMPLA CONCORRÊNCIA)'+table
        ranking += '\nANEXO II – Classificação Final (Vagas PcD)'+table
        self.assertTrue(self.read(ranking, title, opening))
        self.assertFalse(self.read(ranking, 'Publicação da classificação final', opening))
        self.assertFalse(self.read(ranking.replace('torna-se oficial','publica-se a minuta de'), title, opening))
        self.assertFalse(self.read(ranking.replace('Vagas PcD','Convocação'), title, opening))
        self.assertFalse(self.read(ranking, title, opening.replace('01 40 6.127,15',
            '01 40 6.127,15\nAdministrador\nCurso superior.\n01 40 6.127,15')))
