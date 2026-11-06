"""Verify the read-only audit against an isolated PostgreSQL account."""
import json
import os
import unittest

from tools.audit_ingestion_coverage import snapshot
from test_ingestion_integrated_release import IntegratedReleaseSqliteTest
import test_ingestion_contracts as contracts


class CoverageAuditInputTest(unittest.TestCase):
    def test_invalid_account_is_rejected_before_database_access(self):
        for value in (0, -1, True, '1'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                snapshot(object(), value)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class CoverageAuditPostgresTest(IntegratedReleaseSqliteTest):
    repository = contracts.IngestionPostgresTest.repository

    def test_snapshot_is_read_only_and_omits_private_content(self):
        from psycopg.rows import dict_row
        from psycopg.errors import ReadOnlySqlTransaction
        self.select()
        self.repo.set_profile(self.owner, 'PRIVATE_PROFILE_NOT_FOR_COVERAGE')
        with self.repo.connection() as connection:
            connection.raw.row_factory = dict_row
            connection.raw.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
            receipt = snapshot(connection.raw, self.owner)
            self.assertEqual(connection.raw.execute('SHOW transaction_read_only').fetchone()['transaction_read_only'], 'on')
        self.assertEqual(receipt['summary']['selected_sources'], 1)
        self.assertFalse(receipt['coverage_verified'])
        self.assertNotIn('PRIVATE_PROFILE_NOT_FOR_COVERAGE', json.dumps(receipt))
        self.assertNotIn('role_terms', receipt['preferences'])
        self.assertNotIn('definition', receipt['sources'][0])
        with self.assertRaises(ReadOnlySqlTransaction), self.repo.connection() as connection:
            connection.raw.execute('SET TRANSACTION READ ONLY')
            connection.raw.execute("UPDATE users SET profile_text='' WHERE id=%s", (self.owner,))
