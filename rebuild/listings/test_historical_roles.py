"""Verify historical archive comparability guards and the separate signed fact shape."""
from unittest import TestCase
from unittest.mock import patch

from rebuild.events.historical_it_evidence import validate_history_it
from rebuild.institutions.source import canonical
from rebuild.listings.range_bcb_history import _archive, classify_bcb_history
from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_rfb_history import _general_roles

AUTHORIZATION = {'lifecycle': 'authorized', 'published_on': '2026-07-03',
                 'source': {'url': 'https://www.in.gov.br/web/dou/-/authorization-123', 'document_digest': 'b' * 64}}
PAST = {'role_title': 'Cargo 2: Analista – Área: Tecnologia da Informação', 'exam_year': 2024,
        'source_url': 'https://www.bcb.gov.br/content/opening.pdf', 'document_digest': 'c' * 64, 'proof_id': '1' * 64}
RFB_ROLES = ['Analista Tributário da Receita Federal do Brasil', 'Auditor-Fiscal da Receita Federal do Brasil']
RFB = [
    'Concurso público para provimento de vagas nos quadros da carreira tributária e aduaneira da Receita Federal '
    'do Brasil, de 2022',
    '3.1. A remuneração inicial e o número de vagas estão estabelecidas abaixo:\n'
    '                                Diploma de conclusão de\n'
    '                                curso superior, em nível de\n'
    'Auditor-Fiscal da               graduação\n'
    'Receita Federal do Nível Superior R$21 230\n'
    'Brasil                          instituição\n'
    '                                Diploma de conclusão de\n'
    '                                curso superior, em nível de\n'
    'Analista-Tributário             graduação\n'
    'da Receita Federal Nível Superior R$11 469\n'
    'do Brasil                      instituição\n'
    '3.2. As atribuições de cada cargo.',
]


class HistoricalRoleTests(TestCase):
    def test_history_fact_rejects_unsafe_duplicate_or_untyped_input(self):
        self.assertEqual(validate_history_it([PAST]), [PAST])
        for candidate in ([PAST, PAST], [{**PAST, 'source_url': 'https://127.0.0.1/file'}],
                          [{**PAST, 'exam_year': True}], [{**PAST, 'it_status': 'eligible'}]):
            with self.assertRaises(ValueError):
                validate_history_it(candidate)

    def test_bcb_archive_needs_an_exact_current_authorization_backlink(self):
        content = ('<a href="' + AUTHORIZATION['source']['url'] + '">Portaria</a>'
                   "<bcb-accordion-page [card_header]=\"'Analista'\" [card_body]=\"'O concurso mais recente para o "
                   "cargo então denominado Analista foi regido pelo edital de abertura publicado em 2024. "
                   "[[bcb-cronologico-lista [identificador]=&quot;analista_anterior&quot;]]'\"></bcb-accordion-page>")
        for document, expected in ((content, ('analista', 2024, 'analista_anterior')),
                                   (content.replace('authorization-123', 'authorization-124'), None)):
            reply = canonical({'metatags': {'Titulo': 'Concursos públicos'}, 'conteudo': document})
            with patch('rebuild.listings.range_bcb_history._read', return_value=reply):
                if expected:
                    self.assertEqual(_archive(None, AUTHORIZATION)[:3], expected)
                else:
                    with self.assertRaisesRegex(SourceFailure, 'exact_authorization'):
                        _archive(None, AUTHORIZATION)

    def test_general_tax_roles_do_not_match_a_named_bank_specialty(self):
        self.assertEqual(classify_bcb_history(None, AUTHORIZATION, RFB_ROLES, 0), [])
        self.assertIn('curso superior', _general_roles(RFB, 2022, RFB_ROLES))
        with self.assertRaisesRegex(SourceFailure, 'comparable_role_scope'):
            _general_roles(RFB, 2022, ['Auditor do Banco Central do Brasil'])
