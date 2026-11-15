"""Verify provisioning cannot silently reopen storage-owner permissions."""
from pathlib import Path
import unittest

import test_observation_reads as reads
from app import postgres
from app.observation_storage import prepare_storage, store_observation


class ObservationRoleBoundariesTest(unittest.TestCase):
    payload = reads.ObservationReadsTest.payload
    add = reads.ObservationReadsTest.add

    def setUp(self):
        reads.ObservationReadsTest.setUp(self)
        self.repo = postgres.PostgresRepository(self.repo.database_url)
        self.observed, _ = self.add(normalized=True)
        self.roles = (Path(__file__).resolve().parents[2] / 'deploy/sql/page-validation-roles.sql').read_text()
        with self.repo.connection() as db:
            db.raw.execute(self.roles)

    def test_repeated_provisioning_cannot_grant_storage_mutation_or_control(self):
        tables = ('observation_text_blobs','observation_snapshots','observation_snapshot_strings',
                  'observation_storage_control','observation_storage_pins','observation_listing_keys',
                  'observation_write_receipts','observation_storage_conversions','observation_storage_reversals')
        with self.repo.connection() as db:
            db.raw.execute(self.roles)
            for role in ('dentro_application','dentro_page_validator'):
                for table in tables:
                    self.assertTrue(db.execute('SELECT has_table_privilege(?,?,?)',(role,table,'SELECT')).fetchone()[0])
                    for privilege in ('INSERT','UPDATE','DELETE','TRUNCATE','TRIGGER'):
                        allowed = role=='dentro_application' and table in ('observation_listing_keys','observation_write_receipts') and privilege=='INSERT'
                        self.assertEqual(db.execute('SELECT has_table_privilege(?,?,?)',(role,table,privilege)).fetchone()[0],allowed,(role,table,privilege))

    def test_real_application_and_validator_storage_mutations_are_denied(self):
        statements = ["UPDATE observation_storage_control SET mode='rollback_compatible',revision=revision+1",
            "UPDATE observation_text_blobs SET literal=literal",
            "UPDATE observation_storage_pins SET owner_id='forged'",
            "INSERT INTO observation_text_blobs SELECT * FROM observation_text_blobs ON CONFLICT DO NOTHING"]
        for role in ('dentro_application','dentro_page_validator'):
            for statement in statements:
                with self.subTest(role=role,statement=statement),self.assertRaises(Exception) as caught:
                    with self.repo.connection() as db:
                        db.execute('SET LOCAL ROLE '+role)
                        db.execute(statement)
                self.assertEqual(caught.exception.sqlstate,'42501')

    def test_storage_read_permission_does_not_grant_validation_authority(self):
        with self.repo.connection() as db:
            self.assertFalse(db.execute("SELECT has_table_privilege('dentro_application','page_validation_decisions','INSERT')").fetchone()[0])
            self.assertTrue(db.execute("SELECT has_table_privilege('dentro_page_validator','page_validation_decisions','INSERT')").fetchone()[0])
            self.assertFalse(db.execute("SELECT has_table_privilege('dentro_page_validator','observation_storage_control','UPDATE')").fetchone()[0])
            # This is an explicit remaining gate, not a claim of legacy-reader
            # fencing: raw application SELECT still exposes physical templates.
            db.execute('SET LOCAL ROLE dentro_application')
            payload = db.execute('SELECT payload FROM source_observations WHERE id=?',(self.observed,)).fetchone()[0]
            self.assertIn('null',payload)

    def test_canonical_inline_write_survives_restricted_provisioning(self):
        prepared=prepare_storage('{"url":"https://publisher.invalid/new","title":"small"}')
        with self.repo.connection() as db:
            db.execute('SET LOCAL ROLE dentro_application')
            run=db.execute("INSERT INTO source_runs(source_id,status,checked_at,result) VALUES('official','partial','2026-11-15','{}')").lastrowid
            stored=store_observation(db,prepared,run)
            self.assertEqual(stored.storage_version,1)
        self.assertEqual(self.repo.observation(stored.observation_id)['title'],'small')
