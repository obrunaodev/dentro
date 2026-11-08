"""Reversible numeric decisions and bounded, selection-independent rechecks."""
import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor

from app.ingestion_admission import admit_record
from app.ingestion_allocation_rechecks import dispatch_allocation_rechecks
from app.ingestion_authorizations import retain_authorization_links
from app.ingestion_authorization_projection import reconcile_owned_authorizations
from app.ingestion_storage import transaction
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts


class AllocationRecheckAssertions:
    prepare = AdmissionAssertions.prepare
    retain = AdmissionAssertions.retain
    record = AdmissionAssertions.record
    job = AdmissionAssertions.job
    workspace = AdmissionAssertions.workspace

    def allocation(self):
        self.prepare(role='authorization')
        authorization, opening = self.retain(
            self.record('authorization', title='Portaria 29/2025. Fica autorizado concurso publico.'), self.record())
        for record in (authorization, opening):
            self.assertEqual(admit_record(self.repo, self.job(record)).outcome, 'admitted')
        self.authorization = json.loads(self.workspace(authorization)['payload'])
        workspace = json.loads(self.workspace(opening)['payload'])
        claim = {'organization_id': workspace['institution_id'],
                 'quantity': {'reference': '29/2025', 'total': 17, 'role': 'Técnico de Informática'}}
        table = {'source_url': opening['url'], 'document_sha256': 'a' * 64, 'total': 17,
                 'rows': [{'row': 1, 'role': 'Cargo 8: Técnico de Informática - Especialidade: Redes', 'count': 17}]}
        document = {'url': opening['url'], 'sha256': 'a' * 64, 'allocation_tables': [table],
                    'pages': [{'page': 1, 'text': 'Edital 01/2026. Concurso autorizado pela Portaria 29/2025.',
                               'validation': {'accepted': True}}]}
        return workspace, document, claim

    def decision(self):
        with self.repo.connection() as db:
            return json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?',
                                         (self.authorization['id'],)).fetchone()[0])

    def test_numeric_equality_is_reversible_and_idempotent(self):
        workspace, document, claim = self.allocation()
        with transaction(self.repo) as db:
            retain_authorization_links(db, workspace, document, [claim])
        self.assertTrue(self.decision()['allocation_complete'])
        with self.repo.connection() as db:
            before = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                (self.authorization['id'],)).fetchone()[0]
        with transaction(self.repo) as db:
            retain_authorization_links(db, workspace, document, [claim])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                        (self.authorization['id'],)).fetchone()[0], before)
        for claims in ([], [{**claim, 'quantity': {**claim['quantity'], 'total': 18}}],
                       [claim, {**claim, 'quantity': {**claim['quantity'], 'total': 16}}]):
            with self.subTest(claims=claims), transaction(self.repo) as db:
                retain_authorization_links(db, workspace, document, claims)
            self.assertFalse(self.decision()['allocation_complete'])
            self.assertIsNone(self.decision()['allocation_evidence'])
        with transaction(self.repo) as db:
            retain_authorization_links(db, workspace, document, [claim])
        self.assertTrue(self.decision()['allocation_complete'])

    def test_multiple_documents_are_not_added_or_overwritten_as_one_scope(self):
        workspace, document, claim = self.allocation()
        with transaction(self.repo) as db:
            retain_authorization_links(db, workspace, document, [claim])
            second = {**document, 'sha256': 'b' * 64, 'allocation_tables': []}
            retain_authorization_links(db, workspace, second, [claim])
        self.assertFalse(self.decision()['allocation_complete'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_editions').fetchone()[0], 2)

    def test_removed_evidence_retracts_links_and_rollback_preserves_prior_decision(self):
        workspace, document, claim = self.allocation()
        with transaction(self.repo) as db:
            retain_authorization_links(db, workspace, document, [claim])
        with self.assertRaisesRegex(RuntimeError, 'simulated transaction failure'):
            with transaction(self.repo) as db:
                reconcile_owned_authorizations(db, workspace, [])
                raise RuntimeError('simulated transaction failure')
        self.assertTrue(self.decision()['allocation_complete'])
        with transaction(self.repo) as db:
            reconcile_owned_authorizations(db, workspace, [], eligible=False)
        self.assertFalse(self.decision()['allocation_complete'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM authorization_editions').fetchone()[0], 0)

    def test_watch_batches_rotate_and_do_not_enqueue_again_before_due(self):
        workspace, document, claim = self.allocation()
        with transaction(self.repo) as db:
            retain_authorization_links(db, workspace, document, [claim])
        first = dispatch_allocation_rechecks(self.repo, now=1000, limit=1)
        second = dispatch_allocation_rechecks(self.repo, now=1000, limit=1)
        self.assertEqual((len(first), len(second)), (1, 1))
        self.assertNotEqual(first[0], second[0])
        self.assertEqual(dispatch_allocation_rechecks(self.repo, now=1059, limit=1), [])
        with self.repo.connection() as db:
            db.execute('DELETE FROM authorization_allocation_watches WHERE workspace_id=?', (workspace['id'],))
        dispatch_allocation_rechecks(self.repo, now=1059, limit=1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT next_check_at FROM authorization_allocation_watches WHERE workspace_id=?',
                                       (workspace['id'],)).fetchone()[0], 1119)
        self.assertEqual(dispatch_allocation_rechecks(self.repo, now=1059, limit=1), [])
        for value in (0, 101, True):
            with self.assertRaises(ValueError):
                dispatch_allocation_rechecks(self.repo, limit=value)


class AllocationRecheckSqliteTest(AllocationRecheckAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class AllocationRecheckPostgresTest(AllocationRecheckAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_concurrent_dispatchers_claim_distinct_due_watches(self):
        workspace, document, claim = self.allocation()
        with transaction(self.repo) as db:
            retain_authorization_links(db, workspace, document, [claim])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: dispatch_allocation_rechecks(self.repo, now=1000, limit=1), range(2)))
        self.assertEqual(sum(len(result) for result in results), 2)
        self.assertEqual(dispatch_allocation_rechecks(self.repo, now=1059), [])
