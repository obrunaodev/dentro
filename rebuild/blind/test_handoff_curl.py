"""Verified system-curl transport boundaries without external test network requests."""
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from rebuild.blind.handoff_curl import _bounded_process, curl_hop
from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.blind.test_handoff_directory import BANK, POLICY, ROOT

PUBLIC = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('93.184.216.34', 443))]


class CurlTests(unittest.TestCase):
    def test_scoped_pinned_verified_redirect_preserves_budget_and_arguments(self):
        calls = []
        def process(arguments, deadline, max_bytes, error_path):
            calls.append((arguments, max_bytes))
            url = arguments[-1]
            headers = Path(arguments[arguments.index('--dump-header') + 1])
            if url.endswith('/old'):
                headers.write_bytes(b'HTTP/2 301\r\nLocation: /final\r\nContent-Type: text/html\r\n\r\n')
                return b'redirect'
            headers.write_bytes(b'HTTP/2 200\r\nContent-Type: text/html; charset=utf-8\r\n\r\n')
            return b'<p>Official</p>'
        with patch('rebuild.blind.handoff_curl.socket.getaddrinfo', return_value=PUBLIC), \
             patch('rebuild.blind.handoff_curl.shutil.which', return_value='/usr/bin/curl'), \
             patch('rebuild.blind.handoff_curl._bounded_process', side_effect=process):
            boundary = scoped_fetcher(POLICY, hop_fetcher=curl_hop)
            result = boundary(BANK + 'old', [BANK + 'old'], time.monotonic() + 10, max_bytes=1000)
            self.assertEqual(result['transport_bytes'], len(b'redirect<p>Official</p>'))
            self.assertEqual([value for _, value in calls], [1000, 992])
            for arguments, _ in calls:
                self.assertEqual(arguments[1], '--disable')
                self.assertIn('--globoff', arguments)
                self.assertEqual(arguments[arguments.index('--resolve') + 1], 'organizer.org.br:443:93.184.216.34')
                self.assertEqual(arguments[arguments.index('--noproxy') + 1], '*')
                self.assertEqual(arguments[arguments.index('--proto') + 1], '=https')
                self.assertTrue(all(flag not in arguments for flag in ('-L', '--location', '-k', '--insecure')))
            calls.clear()
            with self.assertRaises(ValueError):
                boundary('https://evil.org.br/', ['https://evil.org.br/'], time.monotonic() + 10, max_bytes=1000)
            self.assertEqual(calls, [])

    def test_nonpublic_dns_and_invalid_inputs_fail_before_process(self):
        private = PUBLIC + [(socket.AF_INET, socket.SOCK_STREAM, 6, '', ('127.0.0.1', 443))]
        with patch('rebuild.blind.handoff_curl.socket.getaddrinfo', return_value=private), \
             patch('rebuild.blind.handoff_curl._bounded_process') as process:
            with self.assertRaisesRegex(ValueError, 'Nonpublic'):
                curl_hop(ROOT, time.monotonic() + 10, max_bytes=1000)
            for url in ['http://university.edu.br/', 'https://u:p@university.edu.br/', 'https://university.edu.br:444/']:
                with self.assertRaises(ValueError):
                    curl_hop(url, time.monotonic() + 10, max_bytes=1000)
            for deadline, size in [(float('nan'), 1000), (float('inf'), 1000), (time.monotonic() + 10, 0)]:
                with self.assertRaises(ValueError):
                    curl_hop(ROOT, deadline, max_bytes=size)
            process.assert_not_called()

    def test_actual_process_output_is_bounded_before_collection(self):
        with tempfile.TemporaryDirectory() as scratch:
            errors = Path(scratch) / 'errors'
            with self.assertRaisesRegex(ValueError, 'byte limit'):
                _bounded_process([sys.executable, '-c', 'import sys; sys.stdout.write("x" * 10000)'],
                                 time.monotonic() + 10, 100, errors)


if __name__ == '__main__':
    unittest.main()
