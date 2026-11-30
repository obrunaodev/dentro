import time
import unittest

from rebuild.events.transport import EventUnavailable, fetch

URL = 'https://www.in.gov.br/web/dou/-/edital-n-1-de-1-de-novembro-de-2026-1'
# The page the DOU site's firewall served on 2026-11-30, with HTTP 200 (support ID replaced).
REJECTED = (b"<html><head><title>Request Rejected</title></head><body>The requested URL was rejected. "
            b"Please consult with your administrator.<br><br>Your support ID is: 1234567890123456789<br><br>"
            b"<a href='javascript:history.back();'>[Go Back]</a></body></html>")


def serving(body, medium='text/html'):
    class Response:
        status, length = 200, 0

        def __init__(self):
            self.sent = False

        def getheader(self, name, default=None):
            return {'Content-Type': medium}.get(name, default)

        def read1(self, count):
            if self.sent:
                return b''
            self.sent = True
            return body

    class Connection:
        def __init__(self, host, timeout):
            pass

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass
    return Connection


class FirewallRejection(unittest.TestCase):
    def test_rejection_page_is_an_unavailable_source_with_its_support_id(self):
        with self.assertRaisesRegex(EventUnavailable, r'rejected the request \(support ID 1234567890123456789\)'):
            fetch(URL, [URL], time.monotonic() + 3, connection_factory=serving(REJECTED))

    def test_an_article_that_quotes_the_words_is_still_content(self):
        body = b'<html><head><title>Edital</title></head><body>Request Rejected</body></html>'
        self.assertEqual(fetch(URL, [URL], time.monotonic() + 3, connection_factory=serving(body))['raw'], body)

    def test_a_pdf_is_never_read_as_a_rejection_page(self):
        self.assertEqual(fetch(URL, [URL], time.monotonic() + 3,
                               connection_factory=serving(REJECTED, 'application/pdf'))['raw'], REJECTED)


if __name__ == '__main__':
    unittest.main()
