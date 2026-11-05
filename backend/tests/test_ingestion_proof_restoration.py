"""A finite permission pass retries restored membership on the next official refresh."""
import json
import os
import unittest

from app.ingestion_hierarchy_invalidation import hierarchy_publication_pending
from app.ingestion_permissions import _current_grant
from app.ingestion_proof_search import proof_generation
from app.worker import process_job
from test_ingestion_admission import AdmissionAssertions
from test_ingestion_resource_refresh import ResourceRefreshAssertions
from test_ingestion_section_lead import SectionLeadAssertions, body, group, publication
import test_ingestion_contracts as contracts


class ProofRestorationAssertions:
    setUp = SectionLeadAssertions.setUp
    prepare = SectionLeadAssertions.prepare
    initial = SectionLeadAssertions.initial
    run_kind = SectionLeadAssertions.run_kind
    preview_html = SectionLeadAssertions.preview_html
    owned_section = SectionLeadAssertions.owned_section
    refresh_root = SectionLeadAssertions.refresh_root
    project_owned = SectionLeadAssertions.project_owned
    request_scan = ResourceRefreshAssertions.request_scan

    def test_restored_membership_remains_pending_then_daily_and_forced_refresh_recheck_it(self):
        own = group('one', 'Analista', publication())
        sibling = group('two', 'Tecnico', '<p>Outra publicacao</p>')
        original = body(own + sibling)
        grant = self.owned_section(original)
        self.project_owned()
        with self.repo.connection() as db:
            generation = proof_generation(db, grant['resource_key'])
            # Explicit stale legacy-proof fixtures extend the finite search;
            # only the genuine native-verified section grant can authorize work.
            for index in range(32):
                stale = {**grant, 'id': 'zz-stale-' + str(index).zfill(3), 'record_revision': grant['record_revision'] + 1}
                db.execute('INSERT INTO ingestion_resource_grants VALUES (?,?,?,?,?,?,?,?,?,?,?)', tuple(stale.values()))
        self.refresh_root(body(sibling), 1)
        with self.repo.connection() as db:
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
        self.request_scan()
        first = self.queue.claim(['ingestion_resource_refresh'])
        self.assertEqual(process_job(self.repo, self.queue, first, self.snapshot), 'continued')
        self.refresh_root(original, 2)
        with self.repo.connection() as db:
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertEqual(proof_generation(db, grant['resource_key']), generation)
            self.assertTrue(hierarchy_publication_pending(db))
        second = self.queue.claim(['ingestion_resource_refresh'])
        self.assertIn(process_job(self.repo, self.queue, second, self.snapshot), ('continued', 'resource_refresh_scheduled'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT reason FROM ingestion_resource_refresh_gaps').fetchone()[0], 'current_permission_unavailable')
            self.assertTrue(hierarchy_publication_pending(db))
        # A pass makes no simultaneous-currentness claim during publisher churn.
        # Ordinary and forced refreshes each have a newer durable generation.
        for force in (False, True):
            self.request_scan(force=force)
            for _ in range(8):
                job = self.queue.claim(['ingestion_resource_refresh'])
                if job is None:
                    break
                self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('continued', 'resource_refresh_scheduled'))
            else:
                self.fail('Restored membership exceeded the bounded refresh continuation fixture')
        fetch = self.queue.claim(['ingestion_fetch'])
        self.assertIsNotNone(fetch)
        self.assertEqual(fetch['payload']['resource_key'], grant['resource_key'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM ingestion_resource_refresh_gaps').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM worker_jobs WHERE kind='ingestion_fetch' AND state IN ('queued','running')").fetchone()[0], 1)


class ProofRestorationSqliteTest(ProofRestorationAssertions, unittest.TestCase):
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ProofRestorationPostgresTest(ProofRestorationAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
