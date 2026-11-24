"""Check nationwide denominators and resumable registry demand on PostgreSQL."""
import os
from unittest import TestCase, skipUnless

from rebuild.listings.national_registry_batch import batch, scopes


class NationalRegistryBatchTests(TestCase):
    def test_geographic_denominator_excludes_special_municipalities(self):
        self.assertEqual(len(scopes()), 11250)
        self.assertEqual(len(scopes(uf='DF')), 4)
        self.assertFalse(any(key.endswith(':2605459') for key in scopes(uf='PE')))

    @skipUnless(os.environ.get('DENTRO_TEST_DISCOVERY_DSN'), 'Isolated PostgreSQL required')
    def test_repeated_batches_take_next_gap(self):
        import psycopg

        selected = scopes(uf='DF')
        with psycopg.connect(os.environ['DENTRO_TEST_DISCOVERY_DSN'], autocommit=True) as connection:
            with connection.transaction(force_rollback=True):
                first = batch(connection, selected, 3)
                second = batch(connection, selected, 3)
                third = batch(connection, selected, 3)
                self.assertEqual([len(x['enqueued']) for x in (first, second, third)], [3, 3, 2])
                self.assertEqual(batch(connection, selected, 3)['enqueued'], [])
