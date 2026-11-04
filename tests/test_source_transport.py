import socket
import ssl
import os
import json
import hashlib
import tempfile
import unittest
from http.client import BadStatusLine, HTTPSConnection, IncompleteRead, InvalidURL
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import Request

from tests.collector_config import register_source

from backend.collectors.documents import enrich_observation
from backend.collectors.sources import fetch, SafeRedirect
from backend.collectors.transport import PublicHTTPSHandler, PublicHTTPSConnection, transport_url, public_connection


TRF1_PDF = ('https://www.trf1.jus.br/trf1/conteudo/DICAP/10.06.2025 - '
            'MODELO TERMO DE ADESÃO EDITAL OFERECIMENTO DE VAGAS.pdf')


class SourceTransportTest(unittest.TestCase):
    def setUp(self):
        self.source = register_source('https://www.trf1.jus.br/')['id']

    def test_same_host_legacy_redirect_is_retried_over_https(self):
        request = Request('https://publisher.org.br/')
        redirected = SafeRedirect().redirect_request(request, None, 302, 'Found', {},
                                                      'http://publisher.org.br/portal?q=edital')
        self.assertEqual(redirected.full_url, 'https://publisher.org.br/portal?q=edital')

    def test_http_redirect_cannot_change_host_or_use_a_custom_port(self):
        request = Request('https://publisher.org.br/')
        for target in ('http://another.org.br/portal', 'http://publisher.org.br:8080/portal'):
            with self.subTest(target=target), self.assertRaises(ValueError):
                SafeRedirect().redirect_request(request, None, 302, 'Found', {}, target)

    def test_scoped_redirect_cannot_enter_a_sibling_institution_or_tenant(self):
        permission = {'roots': ['https://publisher.org.br/orgao-a?entity=A'], 'exact': []}
        handler = SafeRedirect(permission)
        request = Request('https://publisher.org.br/orgao-a/list?entity=A')
        for target in ('https://publisher.org.br/orgao-b?entity=A', 'https://publisher.org.br/orgao-ab?entity=A',
                       'https://publisher.org.br/orgao-a?entity=B'):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, 'namespace'):
                handler.redirect_request(request, None, 302, 'Found', {}, target)
        redirected = handler.redirect_request(request, None, 302, 'Found', {},
                                               'https://publisher.org.br/orgao-a/next?entity=A')
        self.assertIn('/orgao-a/next', redirected.full_url)

    def test_cached_response_cannot_reuse_a_formerly_broad_redirect(self):
        permission = {'roots': ['https://publisher.org.br/orgao-a'], 'exact': []}
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.geturl.return_value = 'https://publisher.org.br/orgao-b'
        response.status, response.headers = 200, {'Cache-Control': 'no-store'}
        response.read.return_value = b'unrelated institution'
        with patch('backend.collectors.sources.build_opener', return_value=opener):
            with self.assertRaisesRegex(ValueError, 'Cached response'):
                fetch('https://publisher.org.br/orgao-a', permission=permission)

    def test_observed_trf1_path_encodes_spaces_and_utf8_once(self):
        encoded = transport_url(TRF1_PDF)
        self.assertEqual(encoded, 'https://www.trf1.jus.br/trf1/conteudo/DICAP/10.06.2025%20-%20MODELO%20TERMO%20DE%20ADES%C3%83O%20EDITAL%20OFERECIMENTO%20DE%20VAGAS.pdf')
        self.assertEqual(transport_url(encoded), encoded)

    def test_query_parameters_and_existing_escapes_keep_their_meaning(self):
        url = 'https://www.trf1.jus.br/a%2Fb%20c%25.pdf?tag=órgão a&tag=b+c&literal=%2B&empty=&percent=50%#page=2'
        encoded = transport_url(url)
        self.assertEqual(urlsplit(encoded).path, '/a%2Fb%20c%25.pdf')
        self.assertEqual(parse_qsl(urlsplit(encoded).query, keep_blank_values=True),
                         parse_qsl(urlsplit(url).query, keep_blank_values=True))
        self.assertIn('percent=50%25', encoded)
        self.assertEqual(urlsplit(encoded).fragment, '')
        self.assertEqual(transport_url(encoded), encoded)

    def test_malformed_authorities_and_controls_fail_before_network(self):
        urls = ['http://www.trf1.jus.br/a', 'https://user@www.trf1.jus.br/a',
                'https://www.trf1.jus.br:8443/a', 'https://www.trf1.jus.br /a',
                'https://www.trf1.jus.br/a\x00.pdf', 'https://www.trf1.jus.br/a\n.pdf',
                ' https://www.trf1.jus.br/a', 'https://www.trf1.jus.br%2Fevil/a']
        with patch('backend.collectors.sources.build_opener') as network:
            for url in urls:
                with self.subTest(url=url), self.assertRaises(ValueError):
                    fetch(url)
        network.assert_not_called()

    def test_http_protocol_failures_become_document_transport_errors(self):
        url = 'https://www.trf1.jus.br/edital.pdf'
        for error in (InvalidURL('bad target'), BadStatusLine('bad status')):
            with self.subTest(error=type(error).__name__):
                opener = MagicMock()
                opener.open.side_effect = error
                with patch('backend.collectors.sources.build_opener', return_value=opener):
                    with self.assertRaises(URLError) as raised:
                        fetch(url)
                self.assertIs(raised.exception.reason, error)
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.geturl.return_value = url
        response.status, response.headers = 200, {}
        response.read.side_effect = IncompleteRead(b'partial', 20)
        with patch('backend.collectors.sources.build_opener', return_value=opener):
            with self.assertRaises(URLError) as raised:
                fetch(url)
        self.assertIsInstance(raised.exception.reason, IncompleteRead)

    def test_http_status_is_preserved_for_existing_retry_policy(self):
        error = HTTPError('https://www.trf1.jus.br/edital.pdf', 403, 'Forbidden', {}, None)
        opener = MagicMock()
        opener.open.side_effect = error
        with patch('backend.collectors.sources.build_opener', return_value=opener):
            with self.assertRaises(HTTPError) as raised:
                fetch(error.url)
        self.assertIs(raised.exception, error)

    def test_default_request_identifies_the_crawler_with_a_complete_user_agent(self):
        opener = MagicMock()
        response = opener.open.return_value.__enter__.return_value
        response.geturl.return_value = 'https://publisher.org.br/'
        response.status, response.headers = 200, {}
        response.read.return_value = b'public page'
        with patch('backend.collectors.sources.build_opener', return_value=opener):
            fetch('https://publisher.org.br/')
        request = opener.open.call_args.args[0]
        self.assertEqual(request.get_header('User-agent'), 'Mozilla/5.0 (compatible; DentroCrawler/1.0)')

    def test_bad_link_does_not_stop_later_documents_or_erase_observed_url(self):
        parent = 'https://www.trf1.jus.br/concursos'
        malformed = 'https://www.trf1.jus.br/edital\x00.pdf'
        broken = 'https://www.trf1.jus.br/edital-broken.pdf'
        good = 'https://www.trf1.jus.br/edital-next.pdf'
        html = ('<p>Concurso Público</p>' + ''.join(f'<a href="{url}">Edital</a>'
                for url in (malformed, broken, TRF1_PDF, good))).encode()
        pdf = (Path(__file__).parent / 'fixtures/collectors/mg_two_pages.pdf').read_bytes()
        requested = []

        def open_response(request, timeout):
            requested.append(request.full_url)
            if request.full_url == broken:
                raise BadStatusLine('broken upstream HTTP')
            response = MagicMock()
            response.__enter__.return_value = response
            response.status, response.headers = 200, {}
            response.geturl.return_value = request.full_url
            response.read.return_value = html if request.full_url == parent else pdf
            return response

        opener = MagicMock()
        opener.open.side_effect = open_response
        with tempfile.TemporaryDirectory() as directory:
            with patch.dict(os.environ, {'DENTRO_SOURCE_ARCHIVE': directory}), patch('backend.collectors.sources.build_opener', return_value=opener):
                result = enrich_observation(self.source, {'url': parent})
        self.assertEqual(result['document_errors'], [{'url': malformed, 'error': 'ValueError'},
                                                      {'url': broken, 'error': 'URLError'}])
        self.assertEqual([doc['url'] for doc in result['documents']], [parent, TRF1_PDF, good])
        self.assertTrue(all(doc['status'] == 'extracted' for doc in result['documents']))
        self.assertIn(transport_url(TRF1_PDF), requested)
        self.assertNotIn(malformed, requested)

    def test_public_connection_keeps_original_tls_hostname(self):
        context = ssl.create_default_context()
        connection = PublicHTTPSConnection('arbitrary-publisher.org.br', context=context)
        records = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('8.8.8.8', 443))]
        sock = MagicMock()
        with patch('socket.getaddrinfo', return_value=records), patch('socket.create_connection', return_value=sock), patch.object(context, 'wrap_socket', return_value=sock) as tls:
            connection.connect()
        self.assertEqual(tls.call_args.kwargs['server_hostname'], 'arbitrary-publisher.org.br')
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)

    def test_arbitrary_hosts_use_one_verified_transport(self):
        handler = PublicHTTPSHandler()
        with patch('urllib.request.AbstractHTTPHandler.do_open', return_value='response') as http:
            self.assertEqual(handler.https_open(Request('https://arbitrary-publisher.org.br/test')), 'response')
        self.assertIs(http.call_args.args[0], PublicHTTPSConnection)

    def test_certificate_failures_are_never_bypassed(self):
        handler = PublicHTTPSHandler()
        with patch('urllib.request.AbstractHTTPHandler.do_open', side_effect=URLError(ssl.SSLCertVerificationError('untrusted'))) as http:
            with self.assertRaises(URLError):
                handler.https_open(Request('https://arbitrary-publisher.org.br/test'))
        self.assertEqual(http.call_count, 1)

    def test_intermediate_bundle_keeps_root_and_hostname_verification(self):
        handler = PublicHTTPSHandler()
        self.assertEqual(handler._context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(handler._context.check_hostname)
        self.assertFalse(handler._context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN)

    def test_supplemental_certificate_matches_published_fingerprint(self):
        policy = json.loads((Path(__file__).resolve().parents[1] / 'backend/reference_data/tls_provenance.json').read_text())
        fingerprints = {hashlib.sha256(cert).hexdigest() for cert in PublicHTTPSHandler()._context.get_ca_certs(binary_form=True)}
        for certificate in policy['supplemental_certificates']:
            self.assertIn(certificate['sha256_der'], fingerprints)

    def test_invalid_intermediate_bundle_fails_without_insecure_retry(self):
        with tempfile.NamedTemporaryFile() as bundle:
            bundle.write(b'not a certificate')
            bundle.flush()
            with patch.dict(os.environ, {'DENTRO_TLS_INTERMEDIATES': bundle.name}), self.assertRaises(ssl.SSLError):
                PublicHTTPSHandler()

    def test_private_dns_answers_and_mixed_public_private_records_never_connect(self):
        for addresses in ([('127.0.0.1', 443)], [('8.8.8.8', 443), ('169.254.169.254', 443)],
                          [('10.0.0.1', 443)], [('::1', 443)]):
            records = [(socket.AF_INET6 if ':' in host else socket.AF_INET, socket.SOCK_STREAM, 6, '', (host, port))
                       for host, port in addresses]
            with patch('socket.getaddrinfo', return_value=records), patch('socket.create_connection') as connection:
                with self.assertRaisesRegex(ValueError, 'non-public'):
                    public_connection(('unseen-bank.org.br', 443))
            connection.assert_not_called()


if __name__ == '__main__':
    unittest.main()
