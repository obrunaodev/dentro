import json
import os
from pathlib import Path
import tempfile
import unittest
import uuid
from contextlib import contextmanager

import psycopg
from psycopg.conninfo import make_conninfo
from tools.database_integrity import unreadable_ranges
from tools.recover_database import replace_observation, compact_observations


class FailingReader:
    def __init__(self, failures):
        self.failures = failures
        self.reads = []

    @contextmanager
    def transaction(self):
        yield self

    def execute(self, query, params):
        self.reads.append(params)
        if any(params[0] <= identity <= params[1] for identity in self.failures):
            raise psycopg.errors.DataCorrupted('Unreadable test boundary')
        return self

    def fetchone(self):
        return (1,)


class IntegrityBisectionTest(unittest.TestCase):
    def test_bisection_finds_distinct_unreadable_rows(self):
        reader = FailingReader({7, 54})
        failures = unreadable_ranges(reader, 'observations', 'payload', lower=1, upper=64)
        self.assertEqual([item['id'] for item in failures], [7, 54])
        self.assertLess(len(reader.reads), 35)

    def test_readable_range_needs_one_check_and_identifiers_are_validated(self):
        reader = FailingReader(set())
        self.assertEqual(unreadable_ranges(reader, 'observations', 'payload', lower=1, upper=64), [])
        self.assertEqual(len(reader.reads), 1)
        with self.assertRaises(ValueError):
            unreadable_ranges(reader, 'observations; SELECT 1', 'payload')


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class RecoveryCopyTest(unittest.TestCase):
    def setUp(self):
        schema = 'recovery_' + uuid.uuid4().hex
        base = os.environ['DENTRO_TEST_DATABASE_URL']
        with psycopg.connect(base, autocommit=True) as db:
            db.execute(f'CREATE SCHEMA {schema}')
        self.db = psycopg.connect(make_conninfo(base, options=f'-csearch_path={schema}'), autocommit=True)
        self.addCleanup(self.db.close)
        self.db.execute('CREATE TABLE source_runs(id int PRIMARY KEY,source_id text)')
        self.db.execute('CREATE TABLE source_observations(id int PRIMARY KEY,run_id int,payload text)')
        self.db.execute("INSERT INTO source_runs VALUES(1,'publisher'),(2,'publisher'),(3,'other')")
        self.url = 'https://official.example/notice.pdf'
        self.body = {'url': self.url, 'source_authorities': [{'evidence': 'official'}, {'evidence': 'official'}],
                     'documents': [{'pages': [{'page': 1, 'text': 'Salary 5000'}]}]}
        for identity in (1, 2, 3):
            self.db.execute('INSERT INTO source_observations VALUES(%s,%s,%s)', (identity, identity, json.dumps(self.body)))
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.receipt = str(Path(folder.name) / 'receipt.json')

    def test_recovery_retains_identity_and_records_provenance(self):
        audit = replace_observation(self.db, 2, 1, self.receipt, self.url)
        payload = json.loads(self.db.execute('SELECT payload FROM source_observations WHERE id=2').fetchone()[0])
        self.assertEqual(payload['database_recovery']['replacement_observation_id'], 1)
        self.assertEqual(payload['documents'], self.body['documents'])
        self.assertEqual(json.loads(Path(self.receipt).read_text()), audit)

    def test_wrong_source_or_publication_cannot_replace_a_row(self):
        with self.assertRaisesRegex(ValueError, 'same source'):
            replace_observation(self.db, 3, 1, self.receipt, self.url)
        with self.assertRaisesRegex(ValueError, 'independently recovered URL'):
            replace_observation(self.db, 2, 1, self.receipt, self.url + '.other')
        self.assertFalse(Path(self.receipt).exists())

    def test_compaction_keeps_text_and_receipt_failure_prevents_replacement(self):
        compact_observations(self.db, self.receipt)
        payload = json.loads(self.db.execute('SELECT payload FROM source_observations WHERE id=1').fetchone()[0])
        self.assertEqual(len(payload['source_authorities']), 1)
        self.assertEqual(payload['documents'], self.body['documents'])
        with self.assertRaises(FileExistsError):
            replace_observation(self.db, 2, 1, self.receipt, self.url)
