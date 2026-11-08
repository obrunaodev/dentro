"""Check authorization quantities against independently retained official text."""
import gzip
from pathlib import Path
import unittest

from collectors.document_html import DocumentHTML
from app.ingestion_authorization_quantity import authorization_quantity, authorization_quantities


class AuthorizationQuantityTest(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).parent / 'fixtures/c12-outside-cgu.html.gz'
        parser = DocumentHTML()
        parser.feed(gzip.decompress(fixture.read_bytes()).decode('utf-8'))
        self.text = ''.join(parser.parts)

    def test_official_institution_passage_proves_role_and_quantity(self):
        result = authorization_quantity(self.text, '5093/2026')
        self.assertEqual(result['total'], 60)
        self.assertIn('auditor federal de financas e controle', result['role'])
        self.assertIn('Portaria MGI', result['passage'])
        self.assertEqual(len(result['passage_sha256']), 64)

    def test_real_scoped_institution_page_exposes_claim_to_inspection(self):
        import hashlib
        from app.ingestion_inspection_cpu import inspect_page
        class HttpBody(bytes):
            pass
        fixture = Path(__file__).parent / 'fixtures/c12-outside-cgu.html.gz'
        body = HttpBody(gzip.decompress(fixture.read_bytes()))
        body.http_evidence = {'content_type': 'text/html; charset=utf-8', 'sha256': hashlib.sha256(body).hexdigest()}
        result = inspect_page(body, 'https://official.example.org/concursos', {'html_tag': 'main'})
        quantity, = authorization_quantities(result['text'])
        self.assertEqual((quantity['reference'], quantity['total']), ('5093/2026', 60))

    def test_different_number_and_role_are_read_dynamically(self):
        text = ('O concurso foi autorizado pela Portaria 29/2025. '
                'São 17 vagas para o cargo de Analista de Sistemas, sem outras informações.')
        result = authorization_quantity(text, '29/2025')
        self.assertEqual((result['total'], result['role']), (17, 'analista de sistemas'))

    def test_authorization_keeps_explicit_specialty_scope(self):
        text = ('O concurso foi autorizado pela Portaria 29/2025. '
                'São 1 vaga para o cargo de Analista de Sistemas - Especialidade: Redes.')
        result = authorization_quantity(text, '29/2025')
        self.assertEqual(result['role'], 'analista de sistemas - especialidade: redes')

    def test_missing_or_ambiguous_support_is_not_guessed(self):
        for text, reference in [
            (self.text, '5092/2026'),
            ('Concurso autorizado pela Portaria 29/2025.', '29/2025'),
            ('Concurso não autorizado pela Portaria 29/2025. São 17 vagas para o cargo de Analista de Sistemas.', '29/2025'),
            ('Concurso autorizado pela Portaria 29/2025. São 17 vagas para o cargo de Analista de Sistemas. '
             'São 3 vagas para o cargo de Técnico de Sistemas.', '29/2025'),
            ('Concurso autorizado pela Portaria 29/2025. São 17 vagas para o cargo de Analista de Sistemas, especialidade: Redes.', '29/2025'),
        ]:
            with self.subTest(text=text[:80]):
                self.assertIsNone(authorization_quantity(text, reference))


if __name__ == '__main__':
    unittest.main()
