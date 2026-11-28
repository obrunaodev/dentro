"""Follow a resumed daily reader through signed HTTP delivery to the candidate catalog."""
import json
import os
from datetime import date
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch
from uuid import uuid4

import psycopg

from rebuild.catalog.act_intake import process_one
from rebuild.catalog.auth import verify_official_ack
from rebuild.catalog.delivery_outbox import commit_verified_ack
from rebuild.catalog.test_official_receiver import _deliver, _login, _request, _running_api
from rebuild.listings import date_range
from rebuild.listings.range_http import OfficialFetch
from rebuild.transport.http import Response
from rebuild.listings.range_sigpub import enroll, search_root
from rebuild.listings.source_url_registry import _record
from rebuild.listings.test_range_frontier import Archive
from rebuild.listings.test_range_sigpub import ROUTE
from rebuild.listings.test_reader_act_evidence import TEXT


class SixthPageOpening(Archive):
    def __call__(self, url, *args, **kwargs):
        response = super().__call__(url, *args, **kwargs)
        if url.endswith('/materia/00000006'):
            return Response(url, f'<article class="materia">{TEXT}</article>'.encode(), 200, response.headers)
        return response


@skipUnless(os.getenv('DENTRO_TEST_FRESH_READER_CATALOG_DSN'), 'Fresh isolated iaia and VPS pair required')
class ReaderCatalogDeliveryTests(TestCase):
    def test_interrupted_worker_reopens_its_cursor_and_replay_returns_one_contest(self):
        dsn = os.environ['DENTRO_TEST_FRESH_READER_CATALOG_DSN']
        day, scope = date(2026, 11, 23), 'municipal:executive:27:2704302'
        work = Path(self.enterContext(TemporaryDirectory()))
        archive = SixthPageOpening(day, 6)
        with psycopg.connect(dsn, autocommit=True) as connection:
            _record(connection, [scope], 'diario', 'fixture', day, search_root(ROUTE),
                    {**ROUTE, 'verification': 'sigpub_entity_and_dated_article'})
            key, = enroll(connection, scope, day, 1)
            target, = connection.execute('SELECT target FROM dentro_iaia_source_recheck_schedule '
                                         'WHERE schedule_key=%s', (key,)).fetchone()
        roots = [(target['root'], target['url'], target['profile'])]
        observer = partial(date_range.observe, fetch_class=partial(OfficialFetch, network=archive))
        run_id = uuid4().hex
        for states in ({'pending': 1}, {'checked': 1}, {'checked': 1}):
            with psycopg.connect(dsn, autocommit=True) as connection:
                result = date_range.run(connection, roots, (day, day), run_id, work, max_tasks=1,
                                        seconds=15, observer=observer, blind=True)
                self.assertEqual(result['states'], states)
                if 'pending' in states:
                    self.assertEqual(archive.requests, [1, 2, 3, 4, 5])
        self.assertEqual(archive.requests, [1, 2, 3, 4, 5, 6])
        with psycopg.connect(dsn, autocommit=True) as connection:
            outcome = process_one(connection, work / 'bodies')
            self.assertEqual(outcome['state'], 'delivered_to_outbox', outcome)
            self.assertEqual(process_one(connection, work / 'bodies'), {'state': 'idle'})
            receipt, = connection.execute('SELECT lifecycle_sequence FROM dentro_iaia_official_act_intake '
                                          'WHERE run_id=%s', (result['run_id'],)).fetchall()
            self.assertEqual(receipt, (outcome['sequence'],))
            transfers = connection.execute('SELECT envelope FROM dentro_iaia_official_act_outbox '
                                           'WHERE sequence<=%s ORDER BY sequence', (outcome['sequence'],)).fetchall()
            envelope = transfers[-1][0]
        token = work / 'transfer.json'
        token.write_text(json.dumps({'epoch': 1, 'key': uuid4().hex + uuid4().hex}))
        token.chmod(0o600)
        with patch.dict(os.environ, TRANSFER_TOKEN_FILE=str(token)), _running_api(
                work, token, enable=True, preview=True) as port:
            with psycopg.connect(dsn, autocommit=True) as connection:
                for message, in [*transfers, (envelope,)]:
                    status, raw, headers = _deliver(port, message)
                    self.assertEqual(status, 200, raw)
                    ack = verify_official_ack(raw, headers, message)
                    delivery = commit_verified_ack(connection, ack)
                self.assertEqual(delivery['status'], 'duplicate')
            session, _ = _login(port)
            status, raw, _ = _request(port, '/api/catalog/concursos', headers=session)
            self.assertEqual(status, 200)
            rows = [row for row in json.loads(raw)['items'] if row['contest_id'] == outcome['contest_id']]
            self.assertEqual([row['revision'] for row in rows], [1])
