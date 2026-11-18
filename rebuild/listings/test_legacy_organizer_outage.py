"""Keep interrupted organizer responses eligible for the edition worker's retry."""
from functools import partial
from http.client import HTTPResponse
from io import BytesIO
import shutil
from textwrap import wrap
import time
import unittest
from unittest.mock import Mock

from rebuild.catalog.test_legacy_edition_recovery import _OPENING, _ROLE
from rebuild.events.transport import EventUnavailable, fetch
from rebuild.institutions.source import digest
from rebuild.listings.daily_edition import _recover_existing
from rebuild.listings.test_daily_dou_continuation import DAY, PUBLICATION, TITLE, article, pdf, receipt


def event_server(headers, body):
    socket = Mock()
    socket.makefile.return_value = BytesIO(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n'
                                         + headers + b'\r\n\r\n' + body)
    response = HTTPResponse(socket)
    response.begin()
    connection = Mock()
    connection.return_value.getresponse.return_value = response
    connection.return_value.close.side_effect = response.close
    return partial(fetch, connection_factory=connection)


class OrganizerOutageTests(unittest.TestCase):
    def test_incomplete_transfers_are_retryable_and_oversized_bodies_are_rejected(self):
        url = 'https://apis.cebraspe.org.br/cebraspe/eventos/ORG_EXEMPLO_26'
        for headers, body in ((b'Content-Length: 100', b'{'), (b'Transfer-Encoding: chunked', b'3\r\n{}')):
            with self.subTest(headers=headers), self.assertRaises(EventUnavailable):
                event_server(headers, body)(url, [url], time.monotonic() + 5)
        with self.assertRaisesRegex(ValueError, 'byte limit exceeded') as caught:
            event_server(b'Content-Length: 2', b'{}')(url, [url], time.monotonic() + 5, max_bytes=1)
        self.assertNotIsInstance(caught.exception, EventUnavailable)

    @unittest.skipUnless(shutil.which('pdftotext') and shutil.which('pdfinfo'), 'Existing Poppler runtime required')
    def test_interrupted_organizer_does_not_fall_back_to_ordinary_capture(self):
        declaration = _OPENING.splitlines()[1]
        printed = pdf(38, [TITLE, *wrap(declaration, width=82)])
        body = article(TITLE + ' ' + _OPENING + ' Executado pelo Centro Brasileiro de Pesquisa. '
                       'http://www.cebraspe.org.br/concursos/ORG_EXEMPLO_26')
        reference = {'source': {'document_digest': digest(printed)}, 'offering': _ROLE,
                     'opening': {'proof': {'start': 0, 'stop': 90}}}
        work = {'day': DAY, 'candidate': {'publication': PUBLICATION}}
        organizer_requests = []

        def acquire(url, allowed, deadline, **options):
            if url == PUBLICATION['url']:
                return receipt(url, body, 'text/html')
            if url.startswith('https://pesquisa.in.gov.br/'):
                return receipt(url, printed, 'application/pdf')
            organizer_requests.append(url)
            return event_server(b'Content-Length: 200', b'{"eventoURL":')(url, allowed, deadline, **options)

        with self.assertRaises(EventUnavailable):
            _recover_existing(None, work, None, None, acquire, (1, reference, None, None, None))
        self.assertEqual(organizer_requests, ['https://apis.cebraspe.org.br/cebraspe/eventos/ORG_EXEMPLO_26'])
