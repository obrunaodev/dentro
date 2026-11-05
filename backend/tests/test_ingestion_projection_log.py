"""Projection storage preserves chronology without extending a running frontier."""
import json
import os
import unittest

from app.ingestion_projection_log import (retain_fact_changes, fact_version, change_highwater,
    change_page, bootstrap_highwater, bootstrap_page)
from app.ingestion_storage import transaction
import test_ingestion_contracts as contracts


class ProjectionLogAssertions:
    setUp = contracts.IngestionContractsTest.setUp
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate
    row = contracts.IngestionContractsTest.row

    def packet(self, page=1, text='A', generation=1):
        return {'association_id': 'fact-association', 'generation': generation, 'page': page,
            'stage': 'native', 'policy_version': 2, 'fact': {'roles': [], 'events': [], 'fixture_text': text}}

    def append(self, *packets):
        with transaction(self.repo) as db:
            return retain_fact_changes(db, 'workspace', list(packets))

    def test_current_duplicates_coalesce_but_same_generation_byte_reversion_has_new_chronology(self):
        self.assertEqual(self.append(self.packet()), 1)
        self.assertEqual(self.append(self.packet()), 1)
        self.assertEqual(self.append(self.packet(text='B')), 2)
        self.assertEqual(self.append(self.packet()), 3)
        with self.repo.connection() as db:
            rows = change_page(db, 'workspace', 3)
            self.assertEqual([row['generation'] for row in rows], [1, 2, 3])
            self.assertEqual(rows[0]['fingerprint'], rows[2]['fingerprint'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_projection_fact_versions').fetchone()[0], 2)
        self.assertEqual(self.append(self.packet(generation=2)), 4)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_projection_fact_versions').fetchone()[0], 3)

    def test_exact_version_does_not_follow_mutated_current_page_facts(self):
        self.append(self.packet())
        with self.repo.connection() as db:
            fingerprint = change_page(db, 'workspace', 1)[0]['fingerprint']
            db.execute('INSERT INTO ingestion_page_facts VALUES (?,?,?,?,?,?)',
                ('fact-association', 1, 1, 'native', 2, json.dumps({'fixture_text': 'mutated'})))
            self.assertEqual(fact_version(db, fingerprint)['fact']['fixture_text'], 'A')
            db.execute("UPDATE ingestion_projection_fact_versions SET payload='{}' WHERE fingerprint=?", (fingerprint,))
            with self.assertRaisesRegex(ValueError, 'Immutable projection fact version changed'):
                fact_version(db, fingerprint)

    def test_fixed_frontier_finishes_under_continuous_later_arrivals(self):
        self.append(*(self.packet(page=index) for index in range(1, 33)))
        self.append(*(self.packet(page=index) for index in range(33, 65)))
        self.append(self.packet(page=65))
        with self.repo.connection() as db:
            highwater = change_highwater(db, 'workspace')
        cursor, observed = (0, -1), []
        for turn in range(4):
            self.append(self.packet(page=100 + turn))
            with self.repo.connection() as db:
                rows = change_page(db, 'workspace', highwater, cursor)
            self.assertLessEqual(len(rows), 32)
            if not rows:
                break
            observed.extend(rows)
            cursor = rows[-1]['generation'], rows[-1]['ordinal']
        self.assertEqual(len(observed), 65)
        self.assertEqual({row['generation'] for row in observed}, {1, 2, 3})

    def test_update_to_earlier_page_is_an_event_after_the_completed_old_frontier(self):
        self.append(*(self.packet(page=index) for index in range(1, 33)))
        with self.repo.connection() as db:
            old = change_page(db, 'workspace', change_highwater(db, 'workspace'))
        self.append(self.packet(page=1, text='new earlier page'))
        with self.repo.connection() as db:
            self.assertEqual(change_page(db, 'workspace', 1, (1, 31)), [])
            later = change_page(db, 'workspace', 2, (1, 31))
            self.assertEqual(len(later), 1)
            self.assertEqual(fact_version(db, later[0]['fingerprint'])['fact']['fixture_text'], 'new earlier page')
            self.assertEqual(later[0]['input_key'], old[0]['input_key'])

    def test_unrelated_request_generation_gaps_do_not_hide_events(self):
        self.append(self.packet())
        with self.repo.connection() as db:
            db.execute("UPDATE ingestion_projection_requests SET desired_generation=100 WHERE workspace_id='workspace'")
        self.assertEqual(self.append(self.packet(text='B')), 101)
        with self.repo.connection() as db:
            self.assertEqual([row['generation'] for row in change_page(db, 'workspace', 101)], [1, 101])

    def test_one_valid_three_hundred_kilobyte_fact_is_not_split_or_dropped(self):
        self.append(self.packet(text='x' * 300000))
        with self.repo.connection() as db:
            event = change_page(db, 'workspace', 1)[0]
            self.assertEqual(len(fact_version(db, event['fingerprint'])['fact']['fixture_text']), 300000)

    def test_bootstrap_pages_existing_fact_inputs_in_bounded_order(self):
        self.version('A')
        association = self.associate()
        with self.repo.connection() as db:
            for page in range(1, 66):
                db.execute('INSERT INTO ingestion_page_facts VALUES (?,?,?,?,?,?)',
                    (association, 1, page, 'native', 2, json.dumps({'roles': [], 'events': []})))
            upper = bootstrap_highwater(db, 'workspace')
        cursor, seen = ('', 0, ''), []
        while True:
            with self.repo.connection() as db:
                rows = bootstrap_page(db, 'workspace', upper, 2, cursor)
            self.assertLessEqual(len(rows), 32)
            if not rows:
                break
            seen.extend(row['page'] for row in rows)
            last = rows[-1]
            cursor = last['association_id'], last['page'], last['stage']
        self.assertEqual(seen, list(range(1, 66)))

    def test_schema_reapplication_preserves_versions_and_change_chronology(self):
        from app.ingestion_schema import SCHEMA
        self.append(self.packet())
        with self.repo.connection() as db:
            for _ in range(2):
                if hasattr(db, 'raw'):
                    db.raw.execute(SCHEMA)
                else:
                    db.executescript(SCHEMA)
            self.assertEqual(change_highwater(db, 'workspace'), 1)
            self.assertEqual(len(change_page(db, 'workspace', 1)), 1)
            self.assertEqual(db.execute('SELECT MAX(version) FROM ingestion_schema_versions').fetchone()[0], 39)

    def test_invalid_persisted_frontier_and_batch_are_rejected(self):
        with self.repo.connection() as db:
            for cursor in ((0, 'bad'), (-1, 0), (3, 0), (False, -1), (1, 32)):
                with self.assertRaises(ValueError):
                    change_page(db, 'workspace', 2, cursor)
            with self.assertRaises(ValueError):
                change_page(db, 'workspace', 2 ** 64)
            with self.assertRaises(ValueError):
                bootstrap_page(db, 'workspace', 'z', 2, ('a', 2 ** 64, 'native'))
            with self.assertRaises(ValueError):
                bootstrap_page(db, 'workspace', 'z', 2 ** 64)
            with self.assertRaises(ValueError):
                retain_fact_changes(db, 'workspace', [self.packet(generation=2 ** 64)])
            with self.assertRaises(ValueError):
                retain_fact_changes(db, 'workspace', [self.packet()] * 33)
            with self.assertRaises(ValueError):
                retain_fact_changes(db, 'workspace', [self.packet()] * 2)


class ProjectionLogSqliteTest(ProjectionLogAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository

    def test_change_reader_uses_the_compound_workspace_sequence_index(self):
        self.append(self.packet())
        with self.repo.connection() as db:
            plan = db.execute('''EXPLAIN QUERY PLAN SELECT * FROM ingestion_projection_changes
                WHERE workspace_id=? AND generation<=? AND (generation>? OR (generation=? AND ordinal>?))
                ORDER BY generation,ordinal LIMIT 32''', ('workspace', 2, 0, 0, -1)).fetchall()
        self.assertTrue(any('INDEX' in row[3] and 'workspace_id=?' in row[3] for row in plan), plan)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ProjectionLogPostgresTest(ProjectionLogAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
