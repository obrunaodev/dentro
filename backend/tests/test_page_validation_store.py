import os
import sqlite3
import uuid
import unittest

from app.page_validation_schema import SCHEMA
from app.page_validation_store import retain_candidate, retain_decision, retain_policy, resolve_page


class PageValidationStorageTest(unittest.TestCase):
    def setUp(self):
        self.integrity_error = sqlite3.IntegrityError
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('CREATE TABLE ingestion_schema_versions (version INTEGER PRIMARY KEY, description TEXT NOT NULL)')
        self.db.execute('''CREATE TABLE document_page_versions (digest TEXT, page INTEGER, stage TEXT,
            policy_version INTEGER, payload TEXT, validation TEXT, created_at INTEGER,
            PRIMARY KEY(digest,page,stage,policy_version))''')
        self.db.execute('INSERT INTO document_page_versions VALUES (?,?,?,?,?,?,?)',
                        ('a' * 64, 1, 'native', 1, '{"text":"old"}', '{"accepted":true}', 1))
        self.db.executescript(SCHEMA)
        self.digest = 'a' * 64
        self.policy = retain_policy(self.db, 'validator-1', 'b' * 64, 'dependencies-1')
        self.candidate = self.candidate_for()

    def candidate_for(self, page=1, text='example page', stage='native', config='c' * 64):
        return retain_candidate(self.db, self.digest, page, stage, {'page': page, 'text': text}, 'extractor-1', config)

    def decide(self, outcome='accepted', candidate=None, policy=None, reason='checked'):
        return retain_decision(self.db, candidate or self.candidate, policy or self.policy, [], outcome, reason, {})

    def select(self, decision, candidate=None, page=1, policy=None):
        self.db.execute('INSERT INTO page_validation_selections VALUES (?,?,?,?,?,?)',
                        (self.digest, page, policy or self.policy, 1, candidate or self.candidate, decision))

    def test_migration_is_additive_and_idempotent(self):
        self.db.executescript(SCHEMA)
        self.assertEqual(tuple(self.db.execute('SELECT * FROM document_page_versions').fetchone()),
                         ('a' * 64, 1, 'native', 1, '{"text":"old"}', '{"accepted":true}', 1))
        self.assertEqual(self.db.execute('SELECT count(*) FROM page_validation_candidates').fetchone()[0], 1)

    def test_identity_and_idempotence(self):
        self.assertEqual(self.candidate, self.candidate_for())
        self.assertNotEqual(self.candidate, self.candidate_for(text='changed'))
        self.assertNotEqual(self.candidate, self.candidate_for(stage='ocr'))
        self.assertNotEqual(self.candidate, self.candidate_for(config='d' * 64))
        first = self.decide()
        self.assertEqual(first, self.decide())
        self.assertEqual(self.db.execute('SELECT count(*) FROM page_validation_decisions').fetchone()[0], 1)
        with self.assertRaisesRegex(ValueError, 'Conflicting immutable'):
            self.decide('rejected')
        self.assertEqual(self.db.execute('SELECT outcome FROM page_validation_decisions').fetchone()[0], 'accepted')

    def test_different_policy_preserves_history(self):
        first = self.decide()
        second_policy = retain_policy(self.db, 'validator-2', 'b' * 64, 'dependencies-1')
        second = self.decide('rejected', policy=second_policy)
        self.assertNotEqual(first, second)
        self.assertEqual(self.db.execute('SELECT count(*) FROM page_validation_decisions').fetchone()[0], 2)

    def test_absent_and_wrong_page_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'does not exist'):
            self.decide(candidate='d' * 64)
        decision = self.decide()
        with self.assertRaises(self.integrity_error):
            self.select(decision, page=2)
        other = self.candidate_for(page=2)
        with self.assertRaises(self.integrity_error):
            self.select(decision, candidate=other)

    def test_resolver_distinguishes_states_and_policies(self):
        self.assertEqual(resolve_page(self.db, self.digest, 1, self.policy), {'state': 'missing'})
        for page, outcome in enumerate(('accepted', 'rejected', 'unresolved'), 1):
            candidate = self.candidate if page == 1 else self.candidate_for(page=page)
            decision = self.decide(outcome, candidate=candidate)
            self.select(decision, candidate, page)
            found = resolve_page(self.db, self.digest, page, self.policy)
            self.assertEqual(found['state'], outcome)
            self.assertEqual('candidate' in found, outcome == 'accepted')
        other_policy = retain_policy(self.db, 'different', 'b' * 64, 'dependencies-1')
        self.assertEqual(resolve_page(self.db, self.digest, 1, other_policy), {'state': 'missing'})

    def test_decimal_candidate_and_decision_round_trip(self):
        payload = {'page': 3, 'text': 'ocr output', 'ocr_confidence': 93.5, 'bounds': [1.25, -0.0]}
        candidate = retain_candidate(self.db, self.digest, 3, 'ocr', payload, 'extractor-1', 'c' * 64)
        self.assertEqual(candidate, retain_candidate(self.db, self.digest, 3, 'ocr', payload, 'extractor-1', 'c' * 64))
        changed = {**payload, 'ocr_confidence': 93.6}
        self.assertNotEqual(candidate, retain_candidate(self.db, self.digest, 3, 'ocr', changed, 'extractor-1', 'c' * 64))
        decision = retain_decision(self.db, candidate, self.policy, [], 'accepted', 'checked', {'confidence': 93.5})
        self.select(decision, candidate, page=3)
        resolved = resolve_page(self.db, self.digest, 3, self.policy)['candidate']
        self.assertEqual(resolved, payload)
        self.assertEqual(resolved['bounds'][1].hex(), (-0.0).hex())
        with self.assertRaises(ValueError):
            retain_decision(self.db, candidate, self.policy, [], 'accepted', 'checked', {'confidence': float('inf')})

    def test_untrusted_acceptance_claims_and_noncanonical_json_are_rejected(self):
        for value in ({'page': 1, 'text': 'x', 'validation': {'accepted': True}},
                      {'page': 1, 'text': 'x', 'independent_verification': True},
                      {'page': 1, 'text': 'x', 'value': float('nan')},
                      {'page': 1, 'text': 'x', '$dentro_float64': '0x1.8p+0'}):
            with self.subTest(value=value), self.assertRaises(ValueError):
                retain_candidate(self.db, self.digest, 1, 'vision', value, 'extractor', 'c' * 64)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class PageValidationPostgresTest(PageValidationStorageTest):
    def setUp(self):
        import psycopg
        from app.postgres import Connection, row_factory
        self.integrity_error = psycopg.IntegrityError
        raw = psycopg.connect(os.environ['DENTRO_TEST_DATABASE_URL'], autocommit=True, row_factory=row_factory)
        self.addCleanup(raw.close)
        schema = 'test_' + uuid.uuid4().hex
        raw.execute('CREATE SCHEMA "' + schema + '"')
        raw.execute('SET search_path TO "' + schema + '"')
        raw.execute('CREATE TABLE ingestion_schema_versions (version INTEGER PRIMARY KEY, description TEXT NOT NULL)')
        raw.execute('''CREATE TABLE document_page_versions (digest TEXT, page INTEGER, stage TEXT,
            policy_version INTEGER, payload TEXT, validation TEXT, created_at INTEGER,
            PRIMARY KEY(digest,page,stage,policy_version))''')
        raw.execute('INSERT INTO document_page_versions VALUES (%s,%s,%s,%s,%s,%s,%s)',
                    ('a' * 64, 1, 'native', 1, '{"text":"old"}', '{"accepted":true}', 1))
        raw.execute(SCHEMA)
        self.db = Connection(raw)
        self.digest = 'a' * 64
        self.policy = retain_policy(self.db, 'validator-1', 'b' * 64, 'dependencies-1')
        self.candidate = self.candidate_for()

    def test_migration_is_additive_and_idempotent(self):
        self.db.raw.execute(SCHEMA)
        row = self.db.execute('SELECT * FROM document_page_versions').fetchone()
        self.assertEqual(tuple(row.values()),
                         ('a' * 64, 1, 'native', 1, '{"text":"old"}', '{"accepted":true}', 1))
        self.assertEqual(self.db.execute('SELECT count(*) FROM page_validation_candidates').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
