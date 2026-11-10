import unittest

from app.notice_details import canonical_notice_id, notice_identifier


class NoticeIdentifierTest(unittest.TestCase):
    def read(self, text):
        return notice_identifier({'pages': [{'page': 1, 'text': text}]})

    def test_grouped_brazilian_number_in_a_dated_header(self):
        self.assertEqual(self.read('EDITAL Nº 1.077, DE 6 DE OUTUBRO DE 2026'), '1077/2026')

    def test_agency_prefix_in_a_dated_header(self):
        self.assertEqual(self.read('EDITAL XYZ Nº 1, DE 8 DE OUTUBRO DE 2026'), '1/2026')

    def test_agency_after_number_in_dated_header(self):
        self.assertEqual(self.read('EDITAL Nº1- ABC/DE, DE 8 DE SETEMBRO DE 2025'), '1/2025')
        self.assertEqual(self.read('EDITAL Nº 12 – XYZ, DE 2 DE MARÇO DE 2024'), '12/2024')

    def test_agency_suffix_without_full_date_stays_unknown(self):
        for text in ('EDITAL Nº 1 - ABC/DE, DE SETEMBRO DE 2025',
                     'EDITAL Nº 1 - ABC/DE, DE 8 DE SETEMBRO',
                     'EDITAL Nº 1 - ABC/DE. PUBLICADO EM 8 DE SETEMBRO DE 2025'):
            with self.subTest(text=text):
                self.assertIsNone(self.read(text))

    def test_grouped_slash_header_joins_the_ungrouped_identity(self):
        grouped = self.read('EDITAL XYZ Nº 12.345/2026')
        plain = self.read('EDITAL XYZ Nº 12345/2026')
        self.assertEqual(grouped, '12345/2026')
        self.assertEqual(canonical_notice_id(grouped), canonical_notice_id(plain))

    def test_existing_leading_zero_and_date_headers_remain_supported(self):
        self.assertEqual(self.read('Edital 001/2026'), '001/2026')
        self.assertEqual(self.read('EDITAL Nº 1077 DE 06 DE OUTUBRO DE 2026'), '1077/2026')

    def test_malformed_grouping_and_non_notice_numbers_stay_unknown(self):
        for text in ('Edital 1.07/2026', 'Edital 1.077.1/2026', 'Edital 1.077A/2026',
                     'Processo 1.077/2026', 'Edital 1.077', 'Edital nº 1.077, de 2026'):
            with self.subTest(text=text):
                self.assertIsNone(self.read(text))
