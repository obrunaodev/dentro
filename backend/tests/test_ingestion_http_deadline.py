import json
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from http.cookiejar import Cookie, CookieJar
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from collectors.deadline_fetch import fetch


class HttpDeadlineTest(unittest.TestCase):
    def child(self, script, observed):
        launch = subprocess.Popen

        def start(command, **options):
            observed.append({'root': Path(command[-1]), 'environment': options['env']})
            process = launch([sys.executable, '-c', script, command[-1]], **options)
            observed[-1]['process'] = process
            return process
        return start

    def test_body_and_http_receipt_cross_the_process_boundary_without_private_credentials(self):
        observed = []
        script = ("import json,sys; from pathlib import Path; root=Path(sys.argv[1]); "
            "request=json.loads((root/'request.json').read_text()); "
            "(root/'body').write_bytes(b'bounded public bytes'); "
            "(root/'result.json').write_text(json.dumps({'kind':'success','http_evidence':"
            "{'status':200,'final_url':request['url']},'browser_evidence':{'url':request['url']}}))")
        with patch.dict(os.environ, {'DATABASE_URL': 'private-value', 'OPENAI_API_KEY': 'private-value',
                'DENTRO_BROWSER_URL': 'http://browser:8000', 'CUDA_VISIBLE_DEVICES': '0,1'}), patch(
                'collectors.deadline_fetch.subprocess.Popen', side_effect=self.child(script, observed)):
            body = fetch('https://publisher.example.org/edital.pdf', timeout=5)
        self.assertEqual(body, b'bounded public bytes')
        self.assertEqual(body.http_evidence['status'], 200)
        self.assertEqual(body.browser_evidence['url'], 'https://publisher.example.org/edital.pdf')
        self.assertNotIn('DATABASE_URL', observed[0]['environment'])
        self.assertNotIn('OPENAI_API_KEY', observed[0]['environment'])
        self.assertEqual(observed[0]['environment']['CUDA_VISIBLE_DEVICES'], '')
        self.assertEqual(observed[0]['environment']['DENTRO_BROWSER_URL'], 'http://browser:8000')
        self.assertFalse(observed[0]['root'].exists())

    def test_hung_request_is_killed_and_reaped_within_deadline_and_grace(self):
        observed = []
        script = 'import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); time.sleep(60)'
        started = time.monotonic()
        with patch('collectors.deadline_fetch.subprocess.Popen', side_effect=self.child(script, observed)):
            with self.assertRaisesRegex(URLError, 'total deadline'):
                fetch('https://publisher.example.org/edital.pdf', timeout=0.2)
        self.assertLess(time.monotonic() - started, 4)
        self.assertIsNotNone(observed[0]['process'].poll())
        self.assertFalse(observed[0]['root'].exists())

    def test_http_status_and_retry_headers_survive_without_becoming_a_successful_document(self):
        observed = []
        script = ("import json,sys; from pathlib import Path; "
            "(Path(sys.argv[1])/'result.json').write_text(json.dumps({'kind':'http_error',"
            "'code':429,'message':'Rate limited','headers':{'Retry-After':'60'}}))")
        with patch('collectors.deadline_fetch.subprocess.Popen', side_effect=self.child(script, observed)):
            with self.assertRaises(HTTPError) as error:
                fetch('https://publisher.example.org/edital.pdf', timeout=5)
        self.assertEqual(error.exception.code, 429)
        self.assertEqual(error.exception.headers['Retry-After'], '60')

    def test_missing_result_and_invalid_boundaries_are_rejected(self):
        observed = []
        with patch('collectors.deadline_fetch.subprocess.Popen', side_effect=self.child('pass', observed)):
            with self.assertRaisesRegex(URLError, 'metadata'):
                fetch('https://publisher.example.org/', timeout=5)
        for timeout in (0, True, float('nan'), 121):
            with self.assertRaises(ValueError):
                fetch('https://publisher.example.org/', timeout=timeout)

    def test_real_child_uses_the_public_transport_validation(self):
        with self.assertRaisesRegex(ValueError, 'not public HTTPS'):
            fetch('https://127.0.0.1/', timeout=5)

    def test_form_cookies_and_post_body_survive_two_bounded_requests(self):
        jar = CookieJar()
        jar.set_cookie(Cookie(0, 'session', '1', None, False, 'publisher.example.org', True, False,
                              '/', True, False, None, True, None, None, {}))
        observed = []
        script = ("import base64,json,sys; from pathlib import Path; root=Path(sys.argv[1]); "
            "request=json.loads((root/'request.json').read_text()); cookies=request['cookies']; "
            "cookies[0]['value']=str(int(cookies[0]['value'])+1); "
            "(root/'body').write_bytes(base64.b64decode(request['data'])); "
            "(root/'result.json').write_text(json.dumps({'kind':'success','http_evidence':{},'cookies':cookies}))")
        with patch('collectors.deadline_fetch.subprocess.Popen', side_effect=self.child(script, observed)):
            for _ in range(2):
                self.assertEqual(fetch('https://publisher.example.org/form', data=b'field=encoded%20value',
                                       cookie_jar=jar, timeout=5), b'field=encoded%20value')
        self.assertEqual([(cookie.name, cookie.value, cookie.domain) for cookie in jar],
                         [('session', '3', 'publisher.example.org')])

    def test_listing_transport_scope_uses_one_real_child_and_restores_its_context(self):
        from collectors.request_deadline import bounded_public_requests, bounded_transport
        from collectors.sources import fetch as source_fetch
        launch, processes = subprocess.Popen, []
        def start(*args, **options):
            child = launch(*args, **options)
            processes.append(child)
            return child
        with patch('collectors.deadline_fetch.subprocess.Popen', side_effect=start):
            with self.assertRaisesRegex(ValueError, 'not public HTTPS'), bounded_public_requests():
                source_fetch('https://127.0.0.1/', timeout=5)
        self.assertEqual(len(processes), 1)
        self.assertIsNotNone(processes[0].poll())
        self.assertFalse(bounded_transport.get())
