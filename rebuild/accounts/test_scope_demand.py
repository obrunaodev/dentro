"""Verify deduplicated public demand on the signed machine feed."""
import os
import unittest

import psycopg
from rebuild.delivery.contract import ContractError

from rebuild.accounts import private_transport, scope_feed, scope_demand
from rebuild.accounts.store import Denied


@unittest.skipUnless(os.getenv('DENTRO_TEST_SCOPE_VPS_DSN'), 'Fresh isolated VPS database required')
class ScopeDemandTests(unittest.TestCase):
    def test_scope_feed_excludes_private_data_and_binds_the_request(self):
        def connection():
            return psycopg.connect(os.environ['DENTRO_TEST_SCOPE_VPS_DSN'], autocommit=True)

        settings = {'scopes': [{'level': 'state', 'powers': ['executive']}],
                    'states': [{'uf': '31', 'cities': []}], 'careers': ['ti']}
        with connection() as db, db.transaction():
            scope_demand.remember(db, settings)
            scope_demand.remember(db, settings | {'careers': []})
        key = lambda: (1, b'k' * 32)
        raw = private_transport.sign(scope_feed.PATH, {'after': 0}, scope_feed._QUERY, key)
        reply = scope_feed._page(raw, connection, key)
        result = private_transport.verify(scope_feed.PATH, reply, scope_feed._RESPONSE, key, request=raw)
        self.assertEqual([row['scope'] for row in result['rows']], ['state:executive:31:-'])
        after = result['rows'][0]['sequence']
        newer = private_transport.sign(scope_feed.PATH, {'after': after}, scope_feed._QUERY, key)
        with self.assertRaises((Denied, ContractError)):
            private_transport.verify(scope_feed.PATH, reply, scope_feed._RESPONSE, key, request=newer)
        empty = scope_feed._page(newer, connection, key)
        self.assertEqual(private_transport.verify(scope_feed.PATH, empty, scope_feed._RESPONSE, key,
                                                   request=newer), {'rows': []})
