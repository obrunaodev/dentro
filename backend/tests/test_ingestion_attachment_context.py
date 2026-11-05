"""Independent current ownership proofs cannot overwrite one another's dates."""
import json
import os
import unittest

from app.ingestion_discovery import retain_record
from app.ingestion_fact_context import fact_context
from app.ingestion_storage import encode
from test_ingestion_facts import FactsAssertions
import test_ingestion_contracts as contracts


class AttachmentContextAssertions:
    prepare = FactsAssertions.prepare
    record = FactsAssertions.record
    retain = FactsAssertions.retain
    job = FactsAssertions.job
    workspace = FactsAssertions.workspace
    pending = FactsAssertions.pending
    extracted = FactsAssertions.extracted

    def test_independent_current_dates_conflict_even_when_inventory_has_one_last_writer(self):
        self.extracted()
        with self.repo.connection() as db:
            association = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            target = json.loads(association['desired_input'])
            first = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
            proof = json.loads(first['payload'])
            proof['publications'] = [{'published_at': '2026-11-04', 'field_evidence': {'literal': '2026-11-04'}}]
            db.execute('UPDATE ingestion_resource_grants SET payload=? WHERE id=?', (encode(proof), first['id']))
            original = json.loads(db.execute('SELECT payload FROM discovery_records WHERE source_id=? AND record_key=?',
                                            (first['source_id'], first['record_key'])).fetchone()[0])
            original['record_key'] = 'independent-date-record'
            retain_record(db, first['source_id'], original)
            second = {**first, 'id': 'independent-date-grant', 'record_key': original['record_key'], 'record_revision': 1}
            second_proof = {**proof, 'record_key': original['record_key'], 'record_revision': 1,
                'publications': [{'published_at': '2026-11-05', 'field_evidence': {'literal': '2026-11-05'}}]}
            second['payload'] = encode(second_proof)
            columns = list(second)
            db.execute('INSERT INTO ingestion_resource_grants(' + ','.join(columns) + ') VALUES (' + ','.join('?' for _ in columns) + ')',
                       tuple(second[key] for key in columns))
            inventory = db.execute('SELECT workspace_id,url,metadata FROM workspace_documents').fetchone()
            metadata = json.loads(inventory['metadata'])
            metadata['units']['whole'].update(grant_id=second['id'], published_at='2026-11-05')
            db.execute('UPDATE workspace_documents SET metadata=? WHERE workspace_id=? AND url=?',
                       (encode(metadata), inventory['workspace_id'], inventory['url']))
            conflict = fact_context(db, association, target)
            self.assertEqual(conflict['publication_state'], 'conflicting')
            self.assertIsNone(conflict['published_at'])
            self.assertEqual({item['grant_id'] for item in conflict['publication_evidence']}, {first['id'], second['id']})
            db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE id=?', (second['id'],))
            self.assertEqual(fact_context(db, association, target)['published_at'], '2026-11-04')
            proof['publications'] = [{'published_at': None, 'field_evidence': {'reason': 'removed'}}]
            db.execute('UPDATE ingestion_resource_grants SET payload=? WHERE id=?', (encode(proof), first['id']))
            removed = fact_context(db, association, target)
            self.assertEqual(removed['publication_state'], 'unconfirmed')
            self.assertIsNone(removed['published_at'])


class AttachmentContextSqliteTest(AttachmentContextAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class AttachmentContextPostgresTest(AttachmentContextAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
