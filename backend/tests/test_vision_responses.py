import io
import json
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from app.document_stages import (
    VisionResponseError, VisionServiceUnavailable, decode_vision_response, request_vision_transcription,
)


class VisionResponseTest(unittest.TestCase):
    def test_valid_transcription_preserves_text_and_uncertainty(self):
        content = {'text': 'Remuneração: R$ 5.000,00', 'uncertain': False}
        body = json.dumps({'message': {'content': json.dumps(content)}}).encode()
        self.assertEqual(decode_vision_response(body), content)

    def test_malformed_or_truncated_responses_are_retryable(self):
        for result in (None, [], {}, {'message': None}, {'message': {'content': None}},
                       {'message': {'content': '{broken'}},
                       {'message': {'content': json.dumps({'text': 'Salary', 'uncertain': 'false'})}},
                       {'message': {'content': '{}'}, 'done_reason': 'length'}):
            with self.subTest(result=result), self.assertRaises(VisionResponseError):
                decode_vision_response(json.dumps(result).encode())
        for raw in (b'{broken', b'\xff'):
            with self.subTest(raw=raw), self.assertRaises(VisionResponseError):
                decode_vision_response(raw)

    def test_transient_http_statuses_defer_but_invalid_requests_do_not(self):
        for status in (408, 429, 500, 502, 503, 504):
            error = HTTPError('http://gateway.example', status, 'Unavailable', {}, None)
            with self.subTest(status=status), patch('app.document_stages.urlopen', side_effect=error):
                with self.assertRaisesRegex(VisionServiceUnavailable, f'HTTP {status}'):
                    request_vision_transcription('http://gateway.example', {})
        error = HTTPError('http://gateway.example', 400, 'Bad Request', {}, None)
        with patch('app.document_stages.urlopen', side_effect=error), self.assertRaises(HTTPError):
            request_vision_transcription('http://gateway.example', {})

    def test_network_diagnostics_preserve_errno_without_including_request_content(self):
        error = URLError(ConnectionRefusedError(111, 'Connection refused'))
        with patch('app.document_stages.urlopen', side_effect=error):
            with self.assertRaisesRegex(VisionServiceUnavailable, 'URLError; ConnectionRefusedError errno=111'):
                request_vision_transcription('http://gateway.example', {})

    def test_oversized_response_uses_the_bounded_response_retry_policy(self):
        with patch('app.document_stages.urlopen', return_value=io.BytesIO(b'x' * (512 * 1024 + 1))):
            with self.assertRaisesRegex(VisionResponseError, 'exceeds 512 KiB'):
                request_vision_transcription('http://gateway.example', {})
