import unittest

from collectors.publication_links import publication_resources
from collectors.registry import validate_source
from collectors.protocols import parse_html


class PublicationResourceTest(unittest.TestCase):
    def test_reads_observed_hidden_pdf_and_query_urls_without_constructing_addresses(self):
        body = b'<input type="hidden" value="https://files.example.org/?id=edition.pdf"><iframe src="/view.pdf"></iframe><a href="/download?id=8">Baixar edicao</a>'
        result = publication_resources('https://publisher.example.org/', body)
        self.assertEqual([item['url'] for item in result], ['https://publisher.example.org/download?id=8',
            'https://files.example.org/?id=edition.pdf', 'https://publisher.example.org/view.pdf'])

    def test_excludes_manuals_xml_signatures_and_private_urls(self):
        body = b'<input value="https://files.example.org/?id=edition.pdf.xml"><a href="/guia.pdf">Pesquisa</a><a href="https://127.0.0.1/file.pdf">PDF</a><a href="/edicao.pdf">Edicao</a>'
        result = publication_resources('https://publisher.example.org/', body, ['guia'])
        self.assertEqual([item['url'] for item in result], ['https://publisher.example.org/edicao.pdf'])

    def test_collector_follows_hidden_resources_only_on_explicitly_allowed_hosts(self):
        source = validate_source({'label': 'Publications', 'url': 'https://publisher.example.org/', 'adapter': 'html',
            'jurisdiction': 'federal', 'branch': 'executive', 'role': 'gazette', 'geography': {'jurisdiction': 'federal'},
            'allowed_hosts': ['publisher.example.org', 'files.example.org'],
            'config': {'publication_links': True, 'include_root': False, 'exclude_terms': ['manual']}})
        body = b'<input value="https://files.example.org/?id=edition.pdf"><input value="https://other.example.org/file.pdf"><a href="/manual.pdf">Edicao manual</a><a href="/privacy">Diario</a>'
        observations, _ = parse_html(body, source, source['url'])
        self.assertEqual([item['url'] for item in observations], ['https://files.example.org/?id=edition.pdf'])

    def test_exclusion_words_do_not_reject_unrelated_place_names(self):
        body = b'<a href="/aguia/edition.pdf">Diario Oficial</a><a href="/guia_de_pesquisa.pdf">Ajuda</a>'
        result = publication_resources('https://publisher.example.org/', body, ['guia'])
        self.assertEqual([item['url'] for item in result], ['https://publisher.example.org/aguia/edition.pdf'])

    def test_placeholder_download_buttons_do_not_become_publication_requests(self):
        body = b'<a href="#">Baixar edicao PDF</a><a href="">Baixar diario PDF</a><input value="https://files.example.org/?i=edition.pdf">'
        result = publication_resources('https://publisher.example.org/', body)
        self.assertEqual([item['url'] for item in result], ['https://files.example.org/?i=edition.pdf'])
