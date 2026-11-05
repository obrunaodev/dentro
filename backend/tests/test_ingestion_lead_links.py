"""Opening selection uses archived own-row literals, not URL names or arbitrary lowest numbers."""
import base64
import gzip
import json
import unittest
from pathlib import Path

from app.ingestion_lead_links import opening_pdf_link
from collectors.html_encoding import encoding_evidence

URL = 'https://public.example.org/concursos/documents'
HEADER = '11/10/2024: EDITAL Nº 1 - ORGAO, DE 10 DE OUTUBRO DE 2024'


def inspect(body):
    return opening_pdf_link(body, URL, {'html_tag': 'main'}, encoding_evidence(body))


class LeadLinkTest(unittest.TestCase):
    def test_nested_or_inline_literal_opening_row_is_preserved(self):
        for template in ('<li>{header}<ul><li><a href="/opaque.pdf">PDF</a></li></ul></li>',
                         '<li>{header} - <a href="/opaque.pdf">PDF</a></li>'):
            body = ('<main><ul>' + template.format(header=HEADER) + '</ul></main>').encode()
            result = inspect(body)
            self.assertEqual(result['state'], 'pending')
            self.assertEqual(result['link']['url'], 'https://public.example.org/opaque.pdf')
            self.assertEqual(result['link']['row_text'], HEADER)
            self.assertEqual(result['link']['published_on'], '2024-10-11')

    def test_filename_and_amendment_and_multiple_openings_do_not_select_preview(self):
        cases = ['<li><a href="edital-1-2024-abertura.pdf">Documento</a></li>',
                 '<li>' + HEADER + ' (RETIFICACAO)<ul><li><a href="opaque.pdf">PDF</a></li></ul></li>',
                 '<li>Edital de abertura <a href="one.pdf">PDF</a><a href="two.pdf">PDF</a></li>']
        for row in cases:
            with self.subTest(row=row):
                self.assertEqual(inspect(('<main>' + row + '</main>').encode())['state'], 'unconfirmed')

    def test_daily_edition_label_or_heading_requires_isolated_act(self):
        for heading, label in (('', 'Diário Oficial'), ('<h2>Diário Oficial</h2>', 'PDF')):
            body = ('<main>' + heading + '<li>' + HEADER + '<a href="/opaque.pdf">' + label + '</a></li></main>').encode()
            self.assertEqual(inspect(body), {'state': 'unconfirmed', 'reason': 'gazette_unit_relationship_unconfirmed'})

    def test_real_trf6_html_selects_only_original_opening_from_sixteen_numbered_publications(self):
        artifact = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-trf6-canary.json'
        receipt = json.loads(artifact.read_text())['requests'][2]
        body = gzip.decompress(base64.b64decode(receipt['body']))
        result = opening_pdf_link(body, receipt['requested_url'],
            {'html_tag': 'div', 'html_class': 'ct-inner-content'}, encoding_evidence(body))
        self.assertEqual(result['state'], 'pending')
        self.assertEqual(result['link']['published_on'], '2024-10-11')
        self.assertTrue(result['link']['row_text'].startswith('11/10/2024: EDITAL Nº 1 '))
        self.assertEqual(result['link']['label'], 'Formato PDF')
        self.assertNotIn('HOMOLOGACAO', result['link']['literal'])
