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

    def test_follows_one_explicit_same_host_pdf_with_the_html_as_parent(self):
        from rebuild.listings.clic_opening_documents import inspect
        from rebuild.listings.range_http import Response

        listing = 'https://portal.example.gov.br/concursos'
        opening = 'https://diario.example.gov.br/ato/123'
        pdf = 'https://diario.example.gov.br/documentos/123'
        first = 'Concursos nº 112233\nDocumento: 1234567\nPublicação: 20/01/2026\nEDITAL DE ABERTURA DE INSCRIÇÕES'
        inventory = {'index_url':listing,'leads':[{'opening_refs':[opening]}]}
        replies = {
            opening: Response(opening,b'<a href="/documentos/123">Baixar PDF</a>'
                              b'<a href="https://external.example.org/other">Baixar PDF</a>',
                              200,{'content-type':'text/html; charset=utf-8'}),
            pdf: Response(pdf,b'%PDF-fixture',200,{'content-type':'application/pdf'}),
        }
        requests = []

        def fetch(url, *, parent, limit):
            requests.append((url,parent))
            return replies[url]

        records,gaps = inspect(inventory,fetch,['diario.example.gov.br'],10,extract=lambda *_:[first])
        self.assertEqual(requests,[(opening,listing),(pdf,opening)])
        self.assertEqual(gaps,[])
        self.assertEqual(records[0]['document_number'],'1234567')
        replies[opening] = Response(opening,b'<a href="/one">Baixar PDF</a><a href="/two">Baixar PDF</a>',
                                    200,{'content-type':'text/html'})
        records,gaps = inspect(inventory,fetch,['diario.example.gov.br'],10,extract=lambda *_:[first])
        self.assertEqual(records,[])
        self.assertIn('unique same-host PDF',gaps[0]['reason'])
