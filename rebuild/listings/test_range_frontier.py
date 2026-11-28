"""Exercise interrupted SIGPub observations against PostgreSQL and a paginated HTTP fixture."""

from datetime import date
from functools import partial
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import psycopg

from rebuild.listings.date_range import observe, run
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_sigpub import search_root
from rebuild.listings.source_sigpub import _search
from rebuild.listings.test_range_sigpub import ORIGINAL, ROUTE, listing, original_card


class Archive:
    def __init__(self, day, pages):
        self.day, self.pages, self.requests = day, pages, []
        self.articles_per_page = 1
        self.abort_at = self.fail_at = None

    def __call__(self, url, *args, **kwargs):
        page = parse_qs(urlsplit(url).query).get('busca_avancada[pagina]')
        status = 200
        if page:
            n = int(page[0])
            self.requests.append(n)
            if n == self.abort_at:
                raise KeyboardInterrupt()
            ids = range((n - 1) * self.articles_per_page + 1, n * self.articles_per_page + 1)
            row = ''.join(original_card(self.day).replace(ORIGINAL, ORIGINAL.rsplit('/', 1)[0] + f'/{i:08x}')
                          for i in ids)
            raw = listing(self.day, card=row).replace(b'[pagina]" value="1"', f'[pagina]" value="{n}"'.encode())
            if n < self.pages:
                next_url = _search(ROUTE, self.day.isoformat(), self.day.isoformat(), n + 1)
                raw += f'<a rel="next" href="{next_url.replace("&", "&amp;")}">Próxima</a>'.encode()
        elif '/materia/' in url:
            n = int(url.rsplit('/', 1)[-1], 16)
            if n == self.fail_at:
                status = 503
            title = 'Edital de concurso público' if n == 6 else 'Portaria de férias'
            raw = f'<p class="materia">{title}</p>'.encode()
        else:
            raw = b'<h1>Jornal</h1>'
        return Response(url, raw, status, {'content-type': 'text/html'})


@skipUnless(os.getenv('DENTRO_TEST_DISCOVERY_DSN'), 'isolated migrated database required')
class DurableListingTests(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work, self.day = Path(folder.name), date(2026, 11, 22)
        self.observation = f'restart-{uuid4().hex}'
        self.archive = Archive(self.day, 12)

    def scan(self, *, retry=False):
        profile = {'adapter': 'sigpub', 'hosts': [urlsplit(ROUTE['search_url']).hostname],
                   'entity_route': ROUTE, 'resume_public_pages': True}
        read = partial(observe, fetch_class=partial(OfficialFetch, network=self.archive))
        with psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as connection:
            return run(connection, [({'id': 'outside-pilot'}, search_root(ROUTE), profile)], (self.day, self.day),
                       self.observation, self.work, max_tasks=1, seconds=10, retry_gaps=retry, observer=read, blind=True)

    def test_two_restarts_reach_page_twelve_without_spending_a_retry(self):
        for last in (5, 10):
            result = self.scan()
            self.assertEqual(result['states'], {'pending': 1})
            self.assertEqual(result['new_checkpoints'], 0)
            self.assertEqual(result['retries_pending'], 0)
            self.assertEqual(self.archive.requests, list(range(1, last + 1)))
        self.assertEqual(self.scan()['states'], {'checked': 1})
        export = self.work / 'checkpoints.jsonl'
        before = export.read_bytes()
        result = json.loads(before)
        self.assertEqual(result['attempt'], 1)
        receipt = result['result']
        self.assertEqual(len(receipt['archive_coverage'][0]['pages']), 12)
        self.assertEqual(len(receipt['original_documents']), 12)
        self.assertEqual([item['url'].split('/')[-1] for item in receipt['publications']], ['00000006'])
        self.assertIsNone(receipt['archive_coverage'][0]['next_page'])
        self.assertEqual(self.scan(retry=True)['new_checkpoints'], 0)
        self.assertEqual(export.read_bytes(), before)
        self.assertEqual(self.archive.requests, list(range(1, 13)))

    def test_busy_editions_yield_at_the_transport_limit_without_skipping_originals(self):
        self.archive.pages, self.archive.articles_per_page = 6, 25
        first = self.scan()
        self.assertEqual((first['states'], first['retries_pending']), ({'pending': 1}, 0))
        self.assertLess(max(self.archive.requests), 6)
        self.assertEqual(self.scan()['states'], {'checked': 1})
        result = json.loads((self.work / 'checkpoints.jsonl').read_bytes())['result']
        self.assertEqual(len(result['archive_coverage'][0]['pages']), 6)
        self.assertEqual(len({row['url'] for row in result['original_documents']}), 150)
        self.assertEqual(result['gaps'], [])

    def test_aborted_worker_and_unread_original_resume_on_the_exact_page(self):
        self.archive.pages = 6
        self.archive.abort_at = 4
        with self.assertRaises(KeyboardInterrupt):
            self.scan()
        self.archive.abort_at, self.archive.fail_at = None, 5
        first = self.scan()
        self.assertEqual((first['states'], first['retries_pending']), ({'partial': 1}, 1))
        partial_receipt = json.loads((self.work / 'checkpoints.jsonl').read_bytes())['result']
        self.assertEqual(len(partial_receipt['original_documents']), 5)
        self.assertEqual([item['url'].split('/')[-1] for item in partial_receipt['publications']], ['00000006'])
        self.archive.fail_at = None
        self.assertEqual(self.scan(retry=True)['states'], {'pending': 1})
        self.assertEqual(self.scan(retry=True)['states'], {'checked': 1})
        self.assertEqual(self.archive.requests[:7], [1, 2, 3, 4, 4, 5, 6])
        final = json.loads((self.work / 'checkpoints.jsonl').read_bytes())
        self.assertEqual(final['attempt'], 2)
        self.assertEqual(len(final['result']['original_documents']), 6)
