"""Explicit operative identity is stronger than a publisher label, ordinal or filename."""
import unittest

from app.ingestion_opening_header import opening_preview_identity

ISSUER = 'Tribunal Regional Federal da 6ª Região'
FORMAL = 'Órgão: Poder Judiciário/Tribunal Regional Federal da 6ª Região'
HEADER = 'EDITAL Nº 1 - TRF DA 6ª REGIÃO, DE 10 DE OUTUBRO DE 2024'
OPENING = ('O PRESIDENTE DO TRIBUNAL REGIONAL FEDERAL DA 6ª REGIÃO, tendo em vista a legislação, '
           'torna pública a realização de concurso público para formação de cadastro de reserva.')


def pages(text):
    return [{'page': 1, 'text': text, 'validation': {'accepted': True}}]


class OpeningHeaderTest(unittest.TestCase):
    def test_issuer_between_number_and_date_retains_distinct_issue_and_publication_dates(self):
        result = opening_preview_identity(pages('Publicado em: 11/10/2024\n' + FORMAL + '\n' + HEADER + '\n' + OPENING), ISSUER)
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['notice_id'], '1/2024')
        self.assertEqual(result['issued_on'], '2024-10-10')
        self.assertEqual(result['published_on'], '2024-10-11')
        self.assertEqual(result['header']['literal'], HEADER)
        self.assertEqual(result['issuer']['name'], ISSUER)
        self.assertIn(result['issuer']['passage'], OPENING)

    def test_native_line_wrapping_keeps_literal_operative_citation(self):
        opening = OPENING.replace(' ', '  \n  ')
        result = opening_preview_identity(pages(FORMAL + '\n' + HEADER + '\n' + opening), ISSUER)
        self.assertEqual(result['state'], 'verified')
        self.assertIn(result['issuer']['passage'], opening)

    def test_issue_date_is_not_original_publication_date(self):
        result = opening_preview_identity(pages(FORMAL + '\n' + HEADER + '\n' + OPENING), ISSUER)
        self.assertEqual(result['state'], 'verified')
        self.assertIsNone(result['published_on'])

    def test_ordinal_references_metadata_and_wrong_employer_do_not_supply_identity(self):
        texts = ['1º Concurso Público. Edital no arquivo /1-2024.pdf\n' + OPENING,
                 HEADER + '\nÓrgão: ' + ISSUER,
                 HEADER + '\nO PRESIDENTE DO OUTRO TRIBUNAL, torna pública a realização de concurso público. ' + ISSUER,
                 HEADER + '\nO PRESIDENTE DO ' + ISSUER + ', homologa o resultado final do concurso público.']
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(opening_preview_identity(pages(text), ISSUER)['state'], 'unconfirmed')

    def test_conflicting_headers_and_metadata_publication_dates_stay_unconfirmed(self):
        cases = ['Publicado em: 11/10/2024\n' + FORMAL + '\n' + HEADER + '\n' + OPENING
                 + '\nEDITAL Nº 2 - TRF DA 6ª REGIÃO, DE 10 DE OUTUBRO DE 2024',
                 'Publicado em: 11/10/2024\nPublicado em: 12/10/2024\n' + FORMAL + '\n' + HEADER + '\n' + OPENING]
        for text in cases:
            self.assertEqual(opening_preview_identity(pages(text), ISSUER)['state'], 'unconfirmed')

    def test_headers_cannot_borrow_an_operative_issuer_from_prior_act_or_page(self):
        for text in (FORMAL + '\n' + OPENING + '\n' + HEADER,
                     FORMAL + '\n' + HEADER + '\nPORTARIA Nº 9 DE 2024\n' + OPENING,
                     FORMAL + '\nPORTARIA Nº 9 DE 2024\n' + HEADER + '\n' + OPENING,
                     FORMAL + '\n' + HEADER + '\nO PRESIDENTE DO OUTRO TRIBUNAL, torna pública a realização de concurso público.\n' + OPENING):
            self.assertEqual(opening_preview_identity(pages(text), ISSUER)['state'], 'unconfirmed')
        preview = pages(OPENING) + [{'page': 2, 'text': FORMAL + '\n' + HEADER, 'validation': {'accepted': True}}]
        self.assertEqual(opening_preview_identity(preview, ISSUER)['state'], 'unconfirmed')

    def test_full_conflicting_issuer_and_different_region_are_not_short_header_aliases(self):
        for issuer in ('TRIBUNAL REGIONAL FEDERAL DA 9ª REGIÃO', 'TRF DA 9ª REGIÃO'):
            text = FORMAL + '\n' + HEADER.replace('TRF DA 6ª REGIÃO', issuer) + '\n' + OPENING
            self.assertEqual(opening_preview_identity(pages(text), ISSUER)['state'], 'unconfirmed')
        self.assertEqual(opening_preview_identity(pages(HEADER + '\n' + OPENING), ISSUER)['state'], 'unconfirmed')

    def test_expected_name_in_prior_statement_cannot_borrow_another_declarant(self):
        for separator in ('.\n', '; ', ', e '):
            text = ('EDITAL Nº 4, DE 10 DE OUTUBRO DE 2026\n'
                    'A INSTITUICAO FEDERAL, citada no processo administrativo, comunica informacao'
                    + separator + 'A OUTRA INSTITUICAO, torna publica a realizacao de concurso publico.')
            self.assertEqual(opening_preview_identity(pages(text), 'INSTITUICAO FEDERAL')['state'], 'unconfirmed')
        bridged = ('EDITAL Nº 4, DE 10 DE OUTUBRO DE 2026\nA INSTITUICAO FEDERAL, '
                   'esclarece que o BANCO CENTRAL torna publica a realizacao de concurso publico.')
        self.assertEqual(opening_preview_identity(pages(bridged), 'INSTITUICAO FEDERAL')['state'], 'unconfirmed')

    def test_quoted_publication_date_after_opening_is_not_header_metadata(self):
        text = 'Publicado em: 11/10/2024\n' + FORMAL + '\n' + HEADER + '\n' + OPENING + '\nPublicado em: 12/10/2024'
        self.assertEqual(opening_preview_identity(pages(text), ISSUER)['published_on'], '2024-10-11')

    def test_unaccepted_nonsequential_and_more_than_two_pages_are_rejected(self):
        valid = pages(HEADER + '\n' + OPENING)
        for invalid in ([{**valid[0], 'validation': 'invalid'}], [{**valid[0], 'page': True}], [{**valid[0], 'validation': {'accepted': False}}], [{**valid[0], 'page': 2}], valid * 3):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                opening_preview_identity(invalid, ISSUER)
