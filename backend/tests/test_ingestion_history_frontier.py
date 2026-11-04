import hashlib
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor

from app.ingestion_discovery import retain_record
from app.ingestion_gazette import register_edition, schedule_edition
from app.ingestion_history_frontier import dispatch_history_frontiers
from app.ingestion_resources import register_resource, record_version
from app.ingestion_storage import transaction
from app.job_queue import Acknowledged
from collectors.protocols import parse_json
from collectors.registry import validate_source
from collectors.sources import archive_response
from test_ingestion_gazette import GazetteAssertions, edition_pdf
import test_ingestion_contracts as contracts


class HistoryFrontierAssertions:
    prepare = GazetteAssertions.prepare
    act = GazetteAssertions.act

    def edition(self, native, partition, lane='historical'):
        url = 'https://publisher.example.org/' + native + '.pdf'
        body = json.dumps({'items': [{'id': native, 'title': 'Edicao oficial', 'url': url, 'date': '2026-10-01'}], 'end': True}).encode()
        digest = hashlib.sha256(body).hexdigest()
        archive = archive_response('history_listing', body, digest)
        rows, _ = parse_json(body, validate_source(self.entry['definition']), self.entry['definition']['url'])
        record = {**rows[0], 'listing_evidence': {'url': self.entry['definition']['url'], 'sha256': digest, 'archive_key': archive}}
        with transaction(self.repo) as db:
            retain_record(db, self.source, record)
        resource = register_resource(self.repo, self.source, url)
        pdf = edition_pdf([self.act(native)])
        digest = hashlib.sha256(pdf).hexdigest()
        archive = archive_response('history_pdf', pdf, digest)
        record_version(self.repo, resource, {'url': url, 'sha256': digest, 'archive_key': archive, 'media_type': 'application/pdf'})
        return register_edition(self.repo, self.source, record['record_key'], resource, 1, partition, lane=lane)

    def finish_index(self, index, state='complete'):
        with self.repo.connection() as db:
            db.execute('UPDATE gazette_indexing SET state=? WHERE id=?', (state, index))
            db.execute("UPDATE worker_jobs SET state='succeeded' WHERE job_key=?", ('gazette_index:' + index,))

    def test_only_one_historical_edition_and_partition_are_dispatched_per_source(self):
        self.prepare([self.act()])
        indices = [self.edition('a-' + str(index), 'partition-a') for index in range(4)]
        indices += [self.edition('b-' + str(index), 'partition-b') for index in range(4)]
        for index in indices:
            schedule_edition(self.repo, index)
        with self.repo.connection() as db:
            rows = db.execute("SELECT job_key FROM worker_jobs WHERE kind='ingestion_gazette'").fetchall()
            frontier = db.execute('SELECT * FROM ingestion_history_frontiers').fetchone()
            self.assertEqual(len(rows), 1)
            self.assertEqual(frontier['partition_key'], 'partition-a')
        self.finish_index(frontier['index_id'])
        self.assertEqual(len(dispatch_history_frontiers(self.repo)), 1)
        with self.repo.connection() as db:
            current = db.execute('SELECT * FROM ingestion_history_frontiers').fetchone()
            self.assertNotEqual(current['index_id'], frontier['index_id'])
            self.assertEqual(current['partition_key'], 'partition-a')

    def test_finished_or_blocked_partition_advances_without_resetting_failed_jobs(self):
        self.prepare([self.act()])
        first = self.edition('first', 'partition-a')
        second = self.edition('second', 'partition-b')
        schedule_edition(self.repo, first)
        self.finish_index(first, 'blocked')
        self.assertEqual(len(dispatch_history_frontiers(self.repo)), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT index_id FROM ingestion_history_frontiers').fetchone()[0], second)
            self.assertEqual(db.execute('SELECT state FROM gazette_indexing WHERE id=?', (first,)).fetchone()[0], 'blocked')

    def test_current_lane_is_not_held_behind_historical_frontier(self):
        self.prepare([self.act()])
        first = self.edition('first', 'partition-a')
        current = self.edition('current', 'current', lane='current')
        self.assertIsNotNone(schedule_edition(self.repo, first))
        self.assertIsNotNone(schedule_edition(self.repo, current))
        self.assertEqual(dispatch_history_frontiers(self.repo), [])

    def test_bounded_repair_rotates_past_sources_that_remain_pending(self):
        self.prepare([self.act()])
        for number in range(3):
            index = self.edition('edition-' + str(number), 'partition')
            with self.repo.connection() as db:
                db.execute('UPDATE gazette_index_lanes SET source_id=? WHERE index_id=?', ('source-' + str(number), index))
        from app.ingestion_history_frontier import _source_batch
        first = [row['source_id'] for row in _source_batch(self.repo, 2)]
        second = [row['source_id'] for row in _source_batch(self.repo, 2)]
        wrapped = [row['source_id'] for row in _source_batch(self.repo, 2)]
        self.assertEqual(first, ['source-0', 'source-1'])
        self.assertEqual(second, ['source-2'])
        self.assertEqual(wrapped, first)


class HistoryFrontierSqliteTest(HistoryFrontierAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class HistoryFrontierPostgresTest(HistoryFrontierSqliteTest):
    repository = contracts.IngestionPostgresTest.repository

    def test_concurrent_dispatch_keeps_one_historical_source_frontier(self):
        self.prepare([self.act()])
        indices = [self.edition('edition-' + str(index), 'partition-' + str(index % 2)) for index in range(8)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda index: schedule_edition(self.repo, index), indices))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_history_frontiers').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_gazette'").fetchone()[0], 1)
