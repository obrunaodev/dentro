"""Prove same-act employer names from explicit registration announcements only."""
import base64
import gzip
import json
import tempfile
import unittest
from pathlib import Path

from app.pdf_text import native_pdf_page
from app.ingestion_opening_header import opening_preview_identity

ARTIFACT = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-cefet-opening-canary.json'
HEADER = 'EDITAL GERAL DE CONCURSO PÚBLICO Nº 2, DE 04 DE SETEMBRO DE 2024'
SUBJECT = 'A Diretora-Geral do Instituto Federal de Educação Exemplo (IFEE), Professora Maria Silva, '
QUALIFIER = ('no uso de suas atribuições legais e considerando os termos das Leis nº 12.990/14 e 13.146/15, '
             'dos Decretos nº 8.260/14, 9.508/18 e 9.739/19, da Instrução Normativa MGI nº 23/2023, ')
OPERATION = 'torna público que serão recebidas inscrições ao Concurso Público de provas para provimento de cargos efetivos.'


def pages(text):
    return [{'page': 1, 'text': text, 'validation': {'accepted': True}}]


class RegistrationIssuerTest(unittest.TestCase):
    def test_native_original_proves_explicit_full_name_and_same_act_acronym(self):
        receipt = json.loads(ARTIFACT.read_text())
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'opening.pdf'
            path.write_bytes(gzip.decompress(base64.b64decode(receipt['body'])))
            preview = [{**native_pdf_page(str(path), number), 'validation': {'accepted': True}} for number in (1, 2)]
        result = opening_preview_identity(preview, 'CEFET-MG')
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['notice_id'], '2/2024')
        self.assertEqual(result['issuer']['name'], 'CEFET-MG')
        self.assertEqual(result['issuer']['operative_name'], 'Centro Federal de Educação Tecnológica de Minas Gerais')
        self.assertEqual(result['issuer']['same_act_alias']['alias'], 'CEFET-MG')
        self.assertIn(result['issuer']['passage'], preview[0]['text'])
        self.assertIsNone(result['published_on'])

    def test_finite_registration_qualifier_accepts_literal_local_alias_only(self):
        result = opening_preview_identity(pages(HEADER + '\n' + SUBJECT + QUALIFIER + OPERATION), 'IFEE')
        self.assertEqual(result['state'], 'verified')
        self.assertEqual(result['issuer']['operative_name'], 'Instituto Federal de Educação Exemplo')
        full = opening_preview_identity(pages(HEADER + '\n' + SUBJECT + QUALIFIER + OPERATION),
            'Instituto Federal de Educação Exemplo')
        self.assertEqual(full['state'], 'verified')
        self.assertEqual(full['issuer']['name'], 'Instituto Federal de Educação Exemplo')
        self.assertEqual(opening_preview_identity(pages(HEADER + '\n' + SUBJECT + QUALIFIER + OPERATION),
            'OUTRO INSTITUTO')['state'], 'unconfirmed')

    def test_second_subject_quoted_act_and_nonopening_announcements_stay_unknown(self):
        statement = SUBJECT + QUALIFIER + OPERATION
        variants = [
            statement.replace(QUALIFIER, 'esclarece que o Banco Central, '),
            statement.replace(QUALIFIER, QUALIFIER + 'A OUTRA INSTITUIÇÃO '),
            'Segundo o edital citado, ' + statement,
            'Transcreve-se o seguinte ato:\n' + statement,
            '"' + statement + '"',
            '"\n' + statement + '\n"',
            "'\n" + statement + "\n'",
            'CONFORME A PUBLICAÇÃO ANTERIOR:\n' + statement,
            'CONFORME O EDITAL ANTERIOR\n' + statement,
            statement.replace('Instituto Federal de Educação Exemplo', 'Instituto que esclarece que o Banco Central'),
            statement.replace(OPERATION, 'homologa o resultado final do Concurso Público.'),
            statement.replace(OPERATION, 'retifica o edital do Concurso Público.'),
            statement.replace('ao Concurso Público', 'ao Processo Seletivo Simplificado'),
            'A OUTRA INSTITUIÇÃO, torna pública a realização de concurso público.\n' + statement,
            SUBJECT.replace('(IFEE)', '(OUTRO)') + QUALIFIER + OPERATION,
        ]
        for text in variants:
            with self.subTest(text=text):
                self.assertEqual(opening_preview_identity(pages(HEADER + '\n' + text), 'IFEE')['state'], 'unconfirmed')
