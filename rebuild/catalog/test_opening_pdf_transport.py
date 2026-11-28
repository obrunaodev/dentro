"""Exercise the opening downloader against the same transfer boundary as the daily worker."""
from io import BytesIO
from time import monotonic
from unittest import TestCase
from unittest.mock import Mock

from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.test_handoff_directory import BANK, POLICY, SCHOOL
from rebuild.catalog.daily_notice_delivery import _opening_pdf
from rebuild.transport.spool import MAX_PUBLIC_PDF_BYTES, ResponseLimit


class OpeningPdfTransportTests(TestCase):
    def fetch(self, host, raw, *, advertised=None):
        headers = {'Content-Type': 'application/pdf', 'Content-Length': str(advertised or len(raw))}
        response = Mock(status=200, length=None)
        response.getheader.side_effect = headers.get
        response.read1.side_effect = BytesIO(raw).read1
        connection = Mock(sock=None)
        connection.getresponse.return_value = response
        boundary = scoped_fetcher(POLICY, connection_factory=Mock(return_value=connection))
        return _opening_pdf({'listing_url': SCHOOL}, host + 'edital.pdf', POLICY, boundary, monotonic()+5)

    def test_organizer_opening_uses_public_allowance(self):
        raw = b'%PDF-1.7\n%%EOF'
        self.assertEqual(self.fetch(BANK, raw), raw)
        with self.assertRaises(ResponseLimit):
            self.fetch(BANK, raw, advertised=MAX_PUBLIC_PDF_BYTES+1)

    def test_reviewed_institution_preserves_larger_allowance(self):
        raw = b'%PDF-1.7' + b' ' * MAX_PUBLIC_PDF_BYTES + b'\n%%EOF'
        self.assertEqual(self.fetch(SCHOOL, raw), raw)
