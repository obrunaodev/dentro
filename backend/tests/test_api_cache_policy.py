from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import asyncio
import unittest

from fastapi import Request, Response

from app.ingestion_storage import IngestionContention
from app.main import ingestion_contention_response, reject_untrusted_origins


class ApiCachePolicyTest(unittest.TestCase):
    def test_transient_contention_is_retryable_and_not_cacheable(self):
        request = Request({'type': 'http', 'method': 'GET', 'path': '/api/catalog',
                           'headers': [], 'query_string': b'', 'scheme': 'http', 'server': ('test', 80)})
        response = asyncio.run(ingestion_contention_response(request, IngestionContention('busy')))
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers['Retry-After'], '1')
        self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_api_success_and_error_responses_are_not_cacheable(self):
        async def exercise(status):
            request = Request({'type': 'http', 'method': 'GET', 'path': '/api/catalog',
                               'headers': [], 'query_string': b'', 'scheme': 'http', 'server': ('test', 80)})

            async def respond(_request):
                return Response(status_code=status)

            return await reject_untrusted_origins(request, respond)

        for status in (200, 409, 503):
            response = asyncio.run(exercise(status))
            self.assertEqual(response.status_code, status)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')

    def test_rejected_unsafe_origin_is_not_cacheable(self):
        request = Request({'type': 'http', 'method': 'POST', 'path': '/api/admin/review',
                           'headers': [(b'origin', b'https://untrusted.invalid')], 'query_string': b'',
                           'scheme': 'http', 'server': ('test', 80)})

        async def unexpected(_request):
            self.fail('An untrusted origin reached the endpoint')

        response = asyncio.run(reject_untrusted_origins(request, unexpected))
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
