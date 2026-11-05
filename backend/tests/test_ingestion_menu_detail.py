"""Verify observed edition headings and opening rows without publisher identity inference."""
import unittest
import hashlib
import test_ingestion_cefet_canary as canary
from app.ingestion_menu_detail import qualify_menu_detail
from collectors.html_encoding import encoding_evidence
from app.ingestion_lead_links import opening_pdf_link
from app.ingestion_opening_header import dated_notice_header


class MenuDetailTest(unittest.TestCase):
    def test_current_menu_map_is_bounded_to_the_protocol_row_budget(self):
        from app.ingestion_menu_heads import menu_inputs
        from collectors.html_encoding import decoding_identity
        entry = {'semantic_digest': 'a' * 64, 'html_decoding': decoding_identity(b'<main>text</main>')}
        receipt = {'url': 'https://institution.gov.br/contest/', 'menu_map': {
            hashlib.sha256(str(index).encode()).hexdigest(): entry for index in range(500)}}
        self.assertEqual(len(menu_inputs(receipt, 1)), 500)
        receipt['menu_map'][hashlib.sha256(b'extra').hexdigest()] = entry
        with self.assertRaises(ValueError):
            menu_inputs(receipt, 1)

    def test_official_qualifier_does_not_admit_other_publication_types(self):
        literal = 'EDITAL GERAL DE CONCURSO PÚBLICO Nº 02, DE 04 DE SETEMBRO DE 2024'
        self.assertEqual(dated_notice_header(literal)['notice_id'], '2/2024')
        for prefix in ('RETIFICAÇÃO DO ', 'HOMOLOGAÇÃO DO ', 'EXTRATO DO ', 'AVISO SOBRE O '):
            self.assertIsNone(dated_notice_header(prefix + literal))

    def test_original_official_detail_observes_h2_and_exact_opening_row(self):
        fixture = canary.CefetCanarySqliteTest()
        artifact, pages = fixture.archives()
        candidate = artifact['expected_candidates'][0]
        body = pages[candidate['url']]
        selector = qualify_menu_detail(body, candidate['url'], candidate['title'], encoding_evidence(body))
        self.assertIsNotNone(selector)
        self.assertEqual(selector['title_tag'], 'h2')
        selected = opening_pdf_link(body, candidate['url'], selector, encoding_evidence(body))
        self.assertEqual(selected['state'], 'pending')
        self.assertIn('/2024/09/', selected['link']['url'])
        self.assertIsNone(qualify_menu_detail(body, candidate['url'], 'Outro concurso', encoding_evidence(body)))

    def test_scope_heading_or_opening_ambiguity_remains_unknown(self):
        url = 'https://institution.gov.br/contest/'
        title = 'Concurso Público Edital 2/2024'
        row = '<p>Edital de abertura <a href="opening.pdf">Arquivo</a></p>'
        good = f'<main><h2>{title}</h2>{row}</main>'.encode()
        self.assertIsNotNone(qualify_menu_detail(good, url, title, encoding_evidence(good)))
        for body in [good + good, good.replace(b'</main>', b'<h2>' + title.encode() + b'</h2></main>'),
                     good.replace(b'</main>', row.replace('opening.pdf', 'second.pdf').encode() + b'</main>'),
                     good.replace(b'<h2>', b'<div>').replace(b'</h2>', b'</div>')]:
            self.assertIsNone(qualify_menu_detail(body, url, title, encoding_evidence(body)))

    def test_sole_anchor_header_is_exact_and_does_not_inherit_nearby_date(self):
        url = 'https://institution.gov.br/contest/'
        header = 'EDITAL GERAL DE CONCURSO PÚBLICO Nº 2, DE 04 DE SETEMBRO DE 2024'
        body = ('<main><h2>Concurso Público Edital 2/2024</h2><p>Publicado em 09/09/2024</p>'
                '<ul><li><a href="Técnico.pdf">' + header + '</a></li></ul></main>').encode()
        selector = qualify_menu_detail(body, url, 'Concurso Público Edital 2/2024', encoding_evidence(body))
        self.assertIsNotNone(selector)
        selected = opening_pdf_link(body, url, selector, encoding_evidence(body))
        self.assertEqual(selected['link']['url'], url + 'T%C3%A9cnico.pdf')
        self.assertEqual(selected['link']['literal'], 'Técnico.pdf')
        self.assertIsNone(selected['link']['published_on'])
        for changed in [body.replace(header.encode(), ('RETIFICAÇÃO DO ' + header).encode()),
                        body.replace(header.encode(), header.replace('Nº 2', 'Nº 3').encode())]:
            self.assertIsNone(qualify_menu_detail(changed, url, 'Concurso Público Edital 2/2024', encoding_evidence(changed)))
