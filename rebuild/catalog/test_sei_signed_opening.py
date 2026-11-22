from unittest import TestCase

from rebuild.catalog.sei_signed_opening import prepare
from rebuild.institutions.source import digest


class SeiSignedOpeningTests(TestCase):
    def test_exact_document_and_signature_are_bound_to_the_review(self):
        raw = ('<html><title>SEI/PMSP - 1234567 - Edital de Concurso Público</title>'
               '<body>Secretaria Municipal de Administração<p>Edital de Abertura de Inscrições</p>'
               '<p>Em 19/01/2026, às 17:45.</p><p>código verificador <b>1234567</b></p></body></html>').encode()
        review = dict(sha256=digest(raw),encoding='utf-8',document_number='1234567',
                      issuer='Secretaria Municipal de Administração',signed_on='2026-01-19',
                      published_on='2026-01-20',it_status='unresolved',
                      publication_url='https://diario.example.gov.br/edital',
                      territory=dict(level='municipal',power='executive',
                                     jurisdiction_uf='35',jurisdiction_city='3550308'))
        self.assertEqual(prepare(raw,review)['identity']['identifier'],'SEI 1234567')
        for change in ({'document_number':'7654321'}, {'signed_on':'2026-01-18'}, {'sha256':'a'*64}):
            with self.assertRaises(ValueError):
                prepare(raw,review | change)
