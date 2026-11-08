import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from app.ingestion_fact_policy import fact_policy
from app.ingestion_fact_refresh import dispatch_fact_refreshes
from app.ingestion_facts import extract_page_facts
from app.ingestion_projection import _apply_projection, _merged_facts, _workspace_facts, dispatch_workspace_projections, project_workspace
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

    def test_scope_only_facts_are_available_to_projection(self):
        self.extracted(lines=['Quadro de cargos e vagas', 'Cargo: Arquiteto',
                              'Regime estatutario.', 'Local de trabalho: AA.'])
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        policy = fact_policy(self.repo)
        with self.repo.connection() as db:
            row = db.execute('SELECT workspace_id FROM contest_resources').fetchone()
        facts, _, blocked = _workspace_facts(self.repo, row['workspace_id'], policy['version'])
        self.assertFalse(blocked)
        self.assertEqual(len(facts), 1)
        self.assertEqual(facts[0]['roles'], [])
        self.assertTrue(any(role['title'] == 'Arquiteto' for role in facts[0]['scope_roles']))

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

    def test_changed_publication_metadata_reinterprets_cached_pages_without_extraction(self):
        self.extracted(9)
        while (job := self.queue.claim(['ingestion_facts'])) is not None:
            extract_page_facts(self.repo, job)
        with self.repo.connection() as db:
            before = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
            row = db.execute('SELECT workspace_id,url,metadata FROM workspace_documents').fetchone()
            metadata = json.loads(row['metadata'])
            metadata['units']['whole']['published_at'] = '2026-11-05'
            db.execute('UPDATE workspace_documents SET metadata=? WHERE workspace_id=? AND url=?',
                       (json.dumps(metadata), row['workspace_id'], row['url']))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        policy = fact_policy(self.repo)
        self.assertEqual(_workspace_facts(self.repo, before['workspace_id'], policy['version'])[0], [])
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_continued')
        partial, _, blocked = _workspace_facts(self.repo, before['workspace_id'], policy['version'])
        self.assertFalse(blocked)
        self.assertEqual(len(partial), 8)
        self.assertEqual({event['published_at'] for fact in partial for event in fact['events']}, {'2026-11-05'})
        self.assertEqual(extract_page_facts(self.repo, self.queue.claim(['ingestion_facts'])).outcome, 'facts_complete')
        with self.repo.connection() as db:
            facts = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_page_facts')]
            self.assertEqual(len(facts), 9)
            self.assertEqual({event['published_at'] for fact in facts for event in fact['events']}, {'2026-11-05'})
            self.assertEqual(dict(db.execute('SELECT * FROM contest_resources').fetchone()), before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])

    def test_irrelevant_inventory_changes_do_not_reparse_and_changed_context_revives_only_once(self):
        self.extracted()
        job = self.queue.claim(['ingestion_facts'])
        extract_page_facts(self.repo, job)
        with self.repo.connection() as db:
            row = db.execute('SELECT metadata FROM workspace_documents').fetchone()
            metadata = json.loads(row['metadata'])
            metadata['units']['whole']['title'] = 'A corrected display title'
            metadata['display_note'] = 'No publication-date change'
            db.execute('UPDATE workspace_documents SET metadata=?', (json.dumps(metadata),))
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (job['id'],))
            metadata['units']['whole']['published_at'] = '2026-11-05'
            db.execute('UPDATE workspace_documents SET metadata=?', (json.dumps(metadata),))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        fresh = self.queue.claim(['ingestion_facts'])
        self.assertEqual(fresh['attempts'], 1)
        extract_page_facts(self.repo, fresh)
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])
        with self.repo.connection() as db:
            db.execute("UPDATE worker_jobs SET state='dead',attempts=max_attempts WHERE id=?", (job['id'],))
            db.execute("UPDATE ingestion_page_facts SET payload='{}'")
        self.assertEqual(dispatch_fact_refreshes(self.repo, {self.source}), [])

    def test_revised_official_record_refreshes_dates_without_a_new_association_generation(self):
        from app.ingestion_admission import admit_record
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            before = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            dirty = db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0]
            versions = db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0]
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        corrected, = self.retain(self.record(document_url='https://cdn.example.net/783910.pdf', published_at='2026-11-05'))
        admit_record(self.repo, self.job(corrected))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            after = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            facts = json.loads(db.execute('SELECT payload FROM ingestion_page_facts').fetchone()[0])
            self.assertGreater(db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0], dirty)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], versions)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
        self.assertEqual(facts['fact_context']['publication_state'], 'confirmed')
        self.assertEqual({event['published_at'] for event in facts['events']}, {'2026-11-05'})
        for field in ('desired_generation', 'applied_generation', 'attempts', 'max_attempts', 'input_fingerprint'):
            self.assertEqual(after[field], before[field])
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        self.assertIsNone(self.queue.claim(['ingestion_reconcile']))

    def test_exact_file_aliases_keep_conflicting_publication_context_unconfirmed(self):
        from app.ingestion_admission import admit_record
        from app.ingestion_fact_context import fact_context
        self.prepare()
        records = self.retain(self.record(document_url='https://cdn.example.net/%7e-edital.pdf'),
            self.record('another', document_url='https://cdn.example.net/%7E-edital.pdf', published_at='2026-11-05'))
        for record in records:
            admit_record(self.repo, self.job(record))
        with self.repo.connection() as db:
            grants = db.execute('SELECT workspace_id,resource_key,unit_key FROM ingestion_resource_grants').fetchall()
            self.assertEqual(len(grants), 2)
            self.assertEqual(dict(grants[0]), dict(grants[1]))
            context = fact_context(db, dict(grants[0]), {'context': {'ownership': 'container'}})
        self.assertEqual(context['publication_state'], 'conflicting')
        self.assertIsNone(context['published_at'])
        self.assertEqual({item['document_url'] for item in context['publication_evidence']},
                         {'https://cdn.example.net/%7e-edital.pdf', 'https://cdn.example.net/%7E-edital.pdf'})


    def test_removed_identity_archive_projects_unknown_instead_of_retrying_forever(self):
        from pathlib import Path
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        dispatch_workspace_projections(self.repo, {self.source})
        job = self.queue.claim(['ingestion_project'])
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?',
                                           (job['payload']['workspace_id'],)).fetchone()[0])
            identity = payload['identity_evidence']
            record = json.loads(db.execute('SELECT payload FROM discovery_records WHERE source_id=? AND record_key=?',
                                           (identity['source_id'], identity['record_key'])).fetchone()[0])
        Path(os.environ['DENTRO_SOURCE_ARCHIVE'], record['listing_evidence']['archive_key']).unlink()
        self.assertEqual(project_workspace(self.repo, job).outcome, 'workspace_projected')
        with self.repo.connection() as db:
            result = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?',
                                           (job['payload']['workspace_id'],)).fetchone()[0])
        self.assertEqual(result['catalog_decision']['reason'], 'official_identity_evidence_unavailable')

    def test_removed_facts_between_projection_snapshot_and_commit_are_rejected(self):
        from app.ingestion_lifecycle import currentness
        from app.ingestion_record_context import evidence_context
        from app.ingestion_routes import RouteChanged
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        dispatch_workspace_projections(self.repo, {self.source})
        job = self.queue.claim(['ingestion_project'])
        workspace = job['payload']['workspace_id']
        policy = fact_policy(self.repo)
        with self.repo.connection() as db:
            previous = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0]
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?',
                                    (workspace,)).fetchone()[0]
        payload = json.loads(previous)
        identity = payload['identity_evidence']
        context = evidence_context(self.repo, identity['source_id'], identity['record_key'], identity['record_revision'])
        facts, inputs, blocked = _workspace_facts(self.repo, workspace, policy['version'])
        self.assertFalse(blocked)
        self.assertTrue(inputs[0]['fact_dependencies'])
        roles, events = _merged_facts(facts)
        clock = datetime.now().astimezone()
        decision = currentness(payload, roles, events, now=clock)
        with self.repo.connection() as db:
            db.execute('DELETE FROM ingestion_page_facts')
        with self.assertRaisesRegex(RouteChanged, 'Projection page facts changed'):
            _apply_projection(self.repo, job, previous, generation, context, inputs, roles, events,
                              decision, clock, policy, True, [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT payload FROM contest_workspaces WHERE id=?',
                                        (workspace,)).fetchone()[0], previous)

    def test_publication_change_between_projection_snapshot_and_commit_rejects_old_facts(self):
        from app.ingestion_lifecycle import currentness
        from app.ingestion_record_context import evidence_context
        from app.ingestion_routes import RouteChanged
        self.extracted()
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        dispatch_workspace_projections(self.repo, {self.source})
        job = self.queue.claim(['ingestion_project'])
        workspace = job['payload']['workspace_id']
        policy = fact_policy(self.repo)
        with self.repo.connection() as db:
            previous = db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0]
            generation = db.execute('SELECT desired_generation FROM ingestion_projection_requests WHERE workspace_id=?', (workspace,)).fetchone()[0]
        payload = json.loads(previous)
        identity = payload['identity_evidence']
        context = evidence_context(self.repo, identity['source_id'], identity['record_key'], identity['record_revision'])
        facts, inputs, blocked = _workspace_facts(self.repo, workspace, policy['version'])
        self.assertFalse(blocked)
        roles, events = _merged_facts(facts)
        clock = datetime.now().astimezone()
        decision = currentness(payload, roles, events, now=clock)
        with self.repo.connection() as db:
            metadata = json.loads(db.execute('SELECT metadata FROM workspace_documents').fetchone()[0])
            metadata['units']['whole']['published_at'] = None
            db.execute('UPDATE workspace_documents SET metadata=?', (json.dumps(metadata),))
        with self.assertRaisesRegex(RouteChanged, 'Publication context changed'):
            _apply_projection(self.repo, job, previous, generation, context, inputs, roles, events, decision, clock, policy, True, [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0], previous)
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            fresh = json.loads(db.execute('SELECT payload FROM ingestion_page_facts').fetchone()[0])
        self.assertEqual(fresh['fact_context']['publication_state'], 'unconfirmed')
        self.assertTrue(all(event['published_at'] is None for event in fresh['events']))

    def test_publication_change_during_fact_parsing_discards_the_stale_checkpoint(self):
        from app.ingestion_fact_context import fact_context
        from app.ingestion_facts import _commit_page_facts, _context, _page_facts, _pending_pages
        from app.ingestion_resources import immutable_input
        from app.ingestion_storage import transaction
        self.extracted()
        job = self.queue.claim(['ingestion_facts'])
        policy = fact_policy(self.repo)
        with transaction(self.repo) as db:
            association, target = _context(db, job, job['payload']['association_id'])
            document = immutable_input(db, association['resource_key'], target['semantic_generation'])['document']
            context = fact_context(db, dict(association), target)
            pages = _pending_pages(db, self.repo, association, document, policy['version'], context['fingerprint'])
        facts = [_page_facts(document, page, policy['reference'], policy['states'], context['published_at'],
                             association['unit_key']) for page in pages]
        job['payload'].update(fact_policy=policy['version'], fact_context=context['fingerprint'])
        with self.repo.connection() as db:
            metadata = json.loads(db.execute('SELECT metadata FROM workspace_documents').fetchone()[0])
            metadata['units']['whole']['published_at'] = None
            db.execute('UPDATE workspace_documents SET metadata=?', (json.dumps(metadata),))
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        result = _commit_page_facts(self.repo, job, association, document, policy, context, pages, facts)
        self.assertEqual(result.outcome, 'facts_continued')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 0)
        fresh = self.queue.claim(['ingestion_facts'])
        self.assertEqual(extract_page_facts(self.repo, fresh).outcome, 'facts_complete')
        with self.repo.connection() as db:
            packet = json.loads(db.execute('SELECT payload FROM ingestion_page_facts').fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
        self.assertTrue(all(event['published_at'] is None for event in packet['events']))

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

    def test_municipality_change_refreshes_workplace_from_saved_page(self):
        self.extracted(lines=['Quadro de cargos e vagas', 'Cargo: Analista de informatica',
                              'Regime estatutario.', 'Local de trabalho: Vale Azul.'])
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            before = json.loads(db.execute('SELECT payload FROM ingestion_page_facts').fetchone()[0])
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
            city = {'id': '1234567', 'name': 'Vale Azul', 'state': 'AA'}
            db.execute('INSERT INTO registry_territories VALUES (?,?,?,?)',
                       (city['id'], 'municipal', city['state'], json.dumps(city)))
        self.assertEqual(before['roles'][0]['workplaces'], [])
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM ingestion_page_facts ORDER BY policy_version').fetchall()
            after = json.loads(rows[-1]['payload'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
        self.assertEqual(after['roles'][0]['workplaces'][0]['state'], 'AA')
        self.assertEqual(after['roles'][0]['evidence']['workplaces'][0]['page'], 1)
        with self.repo.connection() as db:
            other = {'id': '1234568', 'name': 'Vale Azul', 'state': 'BB'}
            db.execute('INSERT INTO registry_territories VALUES (?,?,?,?)',
                       (other['id'], 'municipal', other['state'], json.dumps(other)))
        self.assertEqual(len(dispatch_fact_refreshes(self.repo, {self.source})), 1)
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            rows = db.execute('SELECT payload FROM ingestion_page_facts ORDER BY policy_version').fetchall()
            self.assertEqual(json.loads(rows[-1]['payload'])['roles'][0]['workplaces'], [])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)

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
