import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from app.ingestion_fact_policy import fact_policy
from app.ingestion_fact_refresh import dispatch_fact_refreshes
from app.ingestion_facts import extract_page_facts
from app.ingestion_projection import dispatch_workspace_projections, project_workspace
from test_ingestion_facts import FactsAssertions
import test_ingestion_contracts as contracts


class FactRefreshAssertions:
    prepare = FactsAssertions.prepare
    record = FactsAssertions.record
    retain = FactsAssertions.retain
    job = FactsAssertions.job
    workspace = FactsAssertions.workspace
    pending = FactsAssertions.pending
    extracted = FactsAssertions.extracted

    def replace_terms(self, terms):
        with self.repo.connection() as db:
            reference = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='it_research.json'").fetchone()[0])
            reference['role_terms'] = terms
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='it_research.json'", (json.dumps(reference),))

    def test_changed_vocabulary_reuses_pages_and_reversion_reuses_prior_facts(self):
        self.extracted(9)
        while (job := self.queue.claim(['ingestion_facts'])) is not None:
            extract_page_facts(self.repo, job)
        original = fact_policy(self.repo)
        with self.repo.connection() as db:
            association = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 9)
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        self.replace_terms(['Criptografia experimental'])
        self.assertEqual(dispatch_fact_refreshes(self.repo, {'unselected'}), [])
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        while (job := self.queue.claim(['ingestion_facts'])) is not None:
            extract_page_facts(self.repo, job)
        revised = fact_policy(self.repo)
        self.assertNotEqual(revised['version'], original['version'])
        with self.repo.connection() as db:
            facts = db.execute('SELECT payload FROM ingestion_page_facts WHERE policy_version=?', (revised['version'],)).fetchall()
            self.assertEqual(len(facts), 9)
            self.assertTrue(all(json.loads(fact['payload'])['roles'] == [] for fact in facts))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 18)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            self.assertEqual(dict(db.execute('SELECT * FROM contest_resources').fetchone()), association)
        self.replace_terms(original['reference']['role_terms'])
        self.assertEqual(fact_policy(self.repo)['version'], original['version'])
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        self.assertIsNone(self.queue.claim(['ingestion_facts']))

    def test_projection_retracts_stale_vocabulary_and_recovers_cached_reversion(self):
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        original = fact_policy(self.repo)

        def project():
            self.assertEqual(len(dispatch_workspace_projections(self.repo, {self.source})), 1)
            project_workspace(self.repo, self.queue.claim(['ingestion_project']), datetime.now().astimezone())
            with self.repo.connection() as db:
                return json.loads(db.execute("SELECT payload FROM contest_workspaces WHERE id<>'workspace'").fetchone()[0])

        self.assertEqual(project()['catalog_decision']['inclusion'], 'active')
        self.replace_terms(['Criptografia experimental'])
        stale = project()
        self.assertEqual(stale['facts']['roles'], [])
        self.assertEqual(stale['catalog_decision']['inclusion'], 'preliminary')
        dispatch_fact_refreshes(self.repo, {self.source})
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        self.assertEqual(project()['catalog_decision']['inclusion'], 'preliminary')
        self.replace_terms(original['reference']['role_terms'])
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        self.assertEqual(project()['catalog_decision']['inclusion'], 'active')

    def test_dead_fact_job_is_not_revived_until_the_effective_policy_changes(self):
        self.extracted()
        job = self.queue.claim(['ingestion_facts'])
        extract_page_facts(self.repo, job)
        with self.repo.connection() as db:
            policy = db.execute('SELECT policy_version FROM ingestion_page_facts').fetchone()[0]
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (job['id'],))
            db.execute('UPDATE ingestion_page_facts SET policy_version=1')
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        self.assertEqual(self.queue.get(job['job_key'])['state'], 'dead')
        self.replace_terms(['Criptografia experimental'])
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        next_job = self.queue.claim(['ingestion_facts'])
        self.assertNotEqual(next_job['payload']['fact_policy'], policy)
        extract_page_facts(self.repo, next_job)
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])

    def test_reference_metadata_or_term_order_does_not_create_a_new_policy(self):
        self.prepare()
        original = fact_policy(self.repo)
        with self.repo.connection() as db:
            reference = json.loads(db.execute("SELECT payload FROM reference_datasets WHERE name='it_research.json'").fetchone()[0])
            reference.update(generated_at='Changed import metadata', role_terms=list(reversed(reference['role_terms'])))
            db.execute("UPDATE reference_datasets SET payload=? WHERE name='it_research.json'", (json.dumps(reference),))
        self.assertEqual(fact_policy(self.repo), original)

    def test_changed_territory_vocabulary_creates_a_distinct_fact_policy(self):
        self.prepare()
        original = fact_policy(self.repo)
        with self.repo.connection() as db:
            row = db.execute("SELECT id,payload FROM registry_territories WHERE kind='state' ORDER BY state LIMIT 1").fetchone()
            state = {**json.loads(row['payload']), 'nome': 'Revised official territory name'}
            db.execute('UPDATE registry_territories SET payload=? WHERE id=?', (json.dumps(state), row['id']))
        self.assertNotEqual(fact_policy(self.repo)['version'], original['version'])

    def test_new_owner_can_reclassify_cached_pages_but_old_worker_cannot_commit(self):
        from app.ingestion_routes import RouteChanged, set_route
        self.extracted(9)
        old = self.queue.claim(['ingestion_facts'])
        with self.repo.connection() as db:
            association = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        set_route(self.repo, 'source:' + self.source, 'paused', 1, {'reason': 'fixture cutover'})
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        set_route(self.repo, 'source:' + self.source, 'v2', 2, {'reason': 'validated owner resume'})
        with self.assertRaises(RouteChanged):
            extract_page_facts(self.repo, old)
        self.queue.cancel_superseded(old, 'fixture stale owner')
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        for outcome in ('facts_continued', 'facts_complete'):
            fresh = self.queue.claim(['ingestion_facts'])
            self.assertEqual(fresh['payload']['_ingestion_fence']['routes']['source:' + self.source], 3)
            self.assertEqual(extract_page_facts(self.repo, fresh).outcome, outcome)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 9)
            self.assertEqual(dict(db.execute('SELECT * FROM contest_resources').fetchone()), association)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)

    def test_bounded_refresh_cursor_advances_past_revoked_associations(self):
        from unittest.mock import patch
        from app.ingestion_admission import admit_record
        from app.ingestion_downloads import download_owned_resource
        from app.ingestion_extraction import reconcile_pdf
        from app.ingestion_resource_handoffs import materialize_resource
        from test_ingestion_gazette import edition_pdf
        self.prepare()
        records = self.retain(*(self.record(str(index), notice=f'{index}/2026',
            document_url='https://cdn.example.net/783910.pdf') for index in range(1, 4)))
        for record in records:
            admit_record(self.repo, self.job(record))
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([['Quadro de cargos e vagas', 'Cargo: Analista de informatica']])):
            download_owned_resource(self.repo, self.queue.claim(['ingestion_fetch']))
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        while (job := self.queue.claim(['ingestion_reconcile'])) is not None:
            reconcile_pdf(self.repo, job)
        with self.repo.connection() as db:
            associations = db.execute('SELECT id,workspace_id FROM contest_resources ORDER BY id').fetchall()
            db.execute("UPDATE worker_jobs SET state='cancelled' WHERE kind='ingestion_facts'")
            for association in associations[:2]:
                db.execute('UPDATE ingestion_resource_grants SET active=0 WHERE workspace_id=?', (association['workspace_id'],))
        for association in associations:
            jobs = dispatch_fact_refreshes(self.repo, {self.source}, limit=1)
            self.assertEqual(len(jobs), int(association['id'] == associations[-1]['id']))
            with self.repo.connection() as db:
                self.assertEqual(db.execute("SELECT cursor FROM ingestion_repair_cursors WHERE kind='facts'").fetchone()[0], association['id'])


class FactRefreshSqliteTest(FactRefreshAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class FactRefreshPostgresTest(FactRefreshAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository

    def test_concurrent_policy_registration_has_one_version(self):
        self.prepare()
        with ThreadPoolExecutor(max_workers=8) as executor:
            policies = list(executor.map(lambda _: fact_policy(self.repo), range(8)))
        self.assertEqual(len({policy['version'] for policy in policies}), 1)
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_fact_policies').fetchone()[0], 1)
