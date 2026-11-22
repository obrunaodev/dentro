from unittest import TestCase

from rebuild.listings.clic_opening_documents import printed_opening


class ClicOpeningDocumentsTests(TestCase):
    def test_requires_exact_publication_header_and_excludes_rectifications(self):
        first = ('Concursos nº 112233\nDocumento: 1234567\nPublicação: 20/01/2026\n'
                 'SECRETARIA MUNICIPAL\nEDITAL DE ABERTURA DE INSCRIÇÕES')
        self.assertEqual(printed_opening([first]),{'document_number':'1234567','published_on':'2026-01-20'})
        for changed in (first.replace('Publicação','Validade'),first.replace(
                'SECRETARIA MUNICIPAL','RETIFICAÇÃO DO EDITAL')):
            with self.assertRaisesRegex(ValueError,'original'):
                printed_opening([changed])
