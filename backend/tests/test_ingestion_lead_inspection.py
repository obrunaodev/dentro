"""Actual hierarchy discovery and supervised previews precede any owned PDF grant."""
import base64
import gzip
import hashlib
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from datetime import datetime, timedelta, timezone
import os
import unittest
import time
from pathlib import Path
from urllib.error import URLError
from unittest.mock import patch

from app.ingestion_record_context import evidence_context
from app.ingestion_authority import publisher_scope, qualified_definition
from app.bootstrap_discovery import initialize_discovery
from app.dispatcher import dispatch_discovery
from app.ingestion_listing import request_listing
from collectors.http_cache import _ResponseBody
from app.ingestion_lead_proof import verified_lead
from app.ingestion_permissions import _current_grant
from app.ingestion_resources import register_resource, record_version
from collectors.sources import archive_response
from test_ingestion_connected_merge import HeldSupervisor
from app.worker import process_job
from test_ingestion_gazette import edition_pdf
import test_ingestion_institution_hierarchy as hierarchy
from test_ingestion_institution_hierarchy import ROOT, page
import test_ingestion_contracts as contracts

HEADER = 'EDITAL N. 1 - INSTITUICAO FEDERAL, DE 10 DE OUTUBRO DE 2026'
PDF = 'https://official.example.org/files/opaque.pdf'


def opening_pdf(issuer='INSTITUICAO FEDERAL'):
    return edition_pdf([[HEADER, 'A ' + issuer + ', torna publica a realizacao de concurso publico.',
        'Para provimento de cargos efetivos, regidos por este edital.', 'Quadro de cargos e vagas.',
        'Cargo: Analista de informatica.', 'Regime estatutario.', 'Local de trabalho: AA.',
        'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])


class LeadInspectionAssertions:
    setUp = hierarchy.InstitutionHierarchyWorkerSqliteTest.setUp
    prepare = hierarchy.InstitutionHierarchyWorkerSqliteTest.prepare
    record = hierarchy.InstitutionHierarchyWorkerSqliteTest.record
    run_job = hierarchy.InstitutionHierarchyWorkerSqliteTest.run_job
    select = hierarchy.InstitutionHierarchyWorkerSqliteTest.select
    hierarchy_fixture = hierarchy.InstitutionHierarchyWorkerSqliteTest.hierarchy_fixture
    drain_listing = hierarchy.InstitutionHierarchyWorkerSqliteTest.drain_listing

    def test_hierarchy_page_retains_authorization_without_an_opening_pdf(self):
        from datetime import datetime, timezone
        from app.ingestion_authorization_claims import current_authorization_claims
        pages, fetch, _, _ = self.hierarchy_fixture()
        self.assertNotIn('retry', self.drain_listing(fetch), self.queue.list())
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('listing', 'waiting_inspection'))
        url = ROOT + 'staff/documents/'
        pages[url] = page('<p>O concurso foi autorizado pela Portaria 29/2025. '
                          'Sao 17 vagas para o cargo de Analista de Sistemas.</p>', 'Concursos Servidores')
        with patch('app.ingestion_lead_inspection.fetch', side_effect=lambda url, **kwargs: pages[url]):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        with self.repo.connection() as db:
            organization = db.execute('SELECT organization_id FROM ingestion_employer_names WHERE registry_id=?',
                                      (self.source,)).fetchone()[0]
        claims = current_authorization_claims(self.repo, organization, '29/2025', datetime.now(timezone.utc))
        self.assertEqual(claims['state'], 'available')
        self.assertEqual(claims['claims'][0]['quantity']['total'], 17)

    def pending_lead(self, body=None, low_storage=False, header=HEADER, published='11/10/2026'):
        pages, fetch, target, _ = self.hierarchy_fixture()
        outcomes = self.drain_listing(fetch)
        self.assertNotIn('retry', outcomes, self.queue.list())
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('listing', 'waiting_inspection'))
        url = ROOT + 'staff/documents/'
        pages[url] = page('<ul><li>' + published + ': ' + header + '<ul><li>'
            '<a href="' + PDF + '">Formato PDF</a></li></ul></li></ul>', 'Concursos Servidores')
        requests = []
        def network(url, **options):
            requests.append(url)
            self.assertEqual(options['permission'], {'roots': [], 'exact': [url]})
            return opening_pdf() if url == PDF and body is None else body if url == PDF else pages[url]
        with patch('app.ingestion_lead_inspection.fetch', side_effect=network):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'awaiting_lead_pdf')
            with self.repo.connection() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 0)
            if low_storage:
                with patch('app.ingestion_lead_inspection.shutil.disk_usage', return_value=SimpleNamespace(free=0)):
                    self.assertEqual(self.run_job(['ingestion_inspection']), 'waiting_storage')
            else:
                self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
        self.lead_pages, self.lead_listing_fetch = pages, fetch
        return target, requests

    def test_low_disk_reserve_defers_unowned_pdf_before_network_fetch(self):
        _, requests = self.pending_lead(low_storage=True)
        self.assertEqual(requests, [ROOT + 'staff/documents/'])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)

    def test_native_opening_identity_precedes_grant_and_preview_bytes_are_adopted_once(self):
        target, requests = self.pending_lead()
        self.assertEqual(requests, [ROOT + 'staff/documents/', PDF])
        outcome = self.run_job(['ingestion_inspection_cpu'])
        with self.repo.connection() as db:
            inspection = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
        self.assertEqual(outcome, 'inspection_verified', inspection.get('reason'))
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['notice_id'], '1/2026')
            self.assertFalse(workspace['institution_unconfirmed'])
            self.assertEqual(workspace['institution'], 'Instituição Federal')
            self.assertEqual(workspace['original_published_at'], '2026-10-11')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))
            raw = json.loads(db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchone()[0])
            self.assertIsNone(raw['institution'])
            self.assertEqual(raw['contest_metadata'], {})
            turns = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM processing_turns')]
            self.assertEqual(len(turns), 2)
            self.assertEqual(next(turn['input']['count'] for turn in turns if turn['input']['phase'] == 'pdf'), 2)
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        context = evidence_context(self.repo, target['id'], grant['record_key'], grant['record_revision'])
        with self.repo.connection() as db:
            self.assertEqual(verified_lead(db, context, workspace)['identity']['notice_id'], '1/2026')

    def test_wrong_operative_employer_stays_unowned_after_actual_native_preview(self):
        self.pending_lead(opening_pdf('OUTRA INSTITUIÇÃO'))
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 0)

    def test_outside_window_lead_requires_current_native_identity_before_exclusion(self):
        header = HEADER.replace('2026', '2020')
        old = edition_pdf([[header, 'A INSTITUICAO FEDERAL, torna publica a realizacao de concurso publico.']])
        self.pending_lead(old, header=header, published='11/10/2020')
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'exclude')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 0)

    def test_same_employer_different_dated_act_cannot_borrow_opening_row(self):
        # Generate native PDF bytes with the same issuer/date but a different act number.
        wrong = edition_pdf([['EDITAL N. 2 - INSTITUICAO FEDERAL, DE 10 DE OUTUBRO DE 2026',
            'A INSTITUICAO FEDERAL, torna publica a realizacao de concurso publico.']])
        self.pending_lead(wrong)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        with self.repo.connection() as db:
            payload = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            self.assertEqual(payload['reason'], 'lead_official_row_header_conflict')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)

    def changed_owned_pdf(self, body, published=False, materialize=True):
        from app.ingestion_fetch import request_fetch
        target, _ = self.pending_lead()
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        if published:
            from app.catalog_projection import dispatch_catalog
            from app.ingestion_hierarchy_invalidation import dispatch_hierarchy_invalidations
            from app.ingestion_projection import dispatch_workspace_projections
            for kind in ('ingestion_reconcile', 'ingestion_facts'):
                for _ in range(8):
                    task = self.queue.claim([kind])
                    if task is None:
                        break
                    self.assertIn(process_job(self.repo, self.queue, task, self.snapshot),
                                  ('succeeded', 'checkpointed', 'facts_complete', 'facts_continued'))
                else:
                    self.fail('Published lead fixture exceeded bounded processing turns')
            dispatch_hierarchy_invalidations(self.repo, {target['id']})
            dispatch_workspace_projections(self.repo, {target['id']})
            self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
            dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 60)
            self.assertEqual(self.run_job(['catalog_publish']), 'succeeded')
        with self.repo.connection() as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
            before = db.execute('SELECT desired_generation FROM contest_resources').fetchone()[0]
            if published:
                active = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
                self.assertEqual(active['catalog_decision']['inclusion'], 'active', active['catalog_decision'])
        request_fetch(self.repo, grant['resource_key'], target['id'], int(time.time()) + 5, force=True)
        with patch('app.ingestion_downloads.fetch', return_value=body) as network:
            self.assertEqual(self.run_job(['ingestion_fetch']), 'succeeded')
            self.assertEqual(network.call_count, 1)
        with self.repo.connection() as db:
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
        if published:
            from app.catalog_projection import request_snapshot
            self.assertTrue(request_snapshot(self.repo, self.snapshot)['catalog_pending'])
        if not materialize:
            return grant
        self.assertEqual(self.run_job(['ingestion_materialize']), 'materialized')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT desired_generation FROM contest_resources').fetchone()[0], before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM worker_jobs WHERE job_key LIKE ?', ('lead_current:%',)).fetchone()[0], 1)
            self.assertGreater(db.execute('SELECT desired_generation FROM ingestion_projection_requests').fetchone()[0], 0)
        self.assertEqual(self.run_job(['ingestion_admission']), 'awaiting_inspection_cpu')
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))
        return grant

    def test_changed_bytes_retract_catalog_without_waiting_for_native_requalification(self):
        from app.catalog_projection import dispatch_catalog, request_snapshot
        from app.ingestion_projection import dispatch_workspace_projections
        changed = edition_pdf([['EDITAL N. 2 - INSTITUICAO FEDERAL, DE 10 DE OUTUBRO DE 2026',
            'A INSTITUICAO FEDERAL, torna publica a realizacao de concurso publico.']])
        grant = self.changed_owned_pdf(changed, published=True)
        self.assertTrue(request_snapshot(self.repo, self.snapshot)['catalog_pending'])
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {grant['source_id']})), 1)
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 120)
        self.assertEqual(self.run_job(['catalog_publish']), 'succeeded')
        self.assertFalse(request_snapshot(self.repo, self.snapshot)['catalog_pending'])
        pending = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertIsNotNone(pending)
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertNotEqual(current['catalog_decision']['inclusion'], 'active')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 2)

    def test_same_url_new_act_cannot_materialize_into_previous_edition(self):
        changed = edition_pdf([['EDITAL N. 2 - INSTITUICAO FEDERAL, DE 10 DE OUTUBRO DE 2026',
            'A INSTITUICAO FEDERAL, torna publica a realizacao de concurso publico.']])
        grant = self.changed_owned_pdf(changed)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_incomplete')
        with self.repo.connection() as db:
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 2)
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['notice_id'], '1/2026')
            raw = json.loads(db.execute("SELECT payload FROM discovery_records WHERE kind='contest_candidate'").fetchone()[0])
            self.assertIsNone(raw['institution'])
            self.assertEqual(raw['contest_metadata'], {})

    def test_same_url_same_act_updated_bytes_requalify_without_duplicate_download(self):
        changed = edition_pdf([[HEADER, 'A INSTITUICAO FEDERAL, torna publica a realizacao de concurso publico.',
                               'Versao atualizada do mesmo edital.']])
        self.changed_owned_pdf(changed)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        with self.repo.connection() as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone())
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_removed_parent_fences_owned_pdf_and_retracts_published_active_catalog(self):
        from app.catalog_projection import catalog_items, dispatch_catalog
        from app.ingestion_account_status import account_ingestion_issues
        from app.ingestion_hierarchy_invalidation import dispatch_hierarchy_invalidations, hierarchy_publication_pending
        from app.ingestion_projection import dispatch_workspace_projections
        from app.snapshot import read_snapshot
        target, _ = self.pending_lead()
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        for kind in ('ingestion_reconcile', 'ingestion_facts'):
            for _ in range(8):
                job = self.queue.claim([kind])
                if job is None:
                    break
                self.assertIn(process_job(self.repo, self.queue, job, self.snapshot),
                              ('succeeded', 'checkpointed', 'facts_complete', 'facts_continued'))
            else:
                self.fail('Lead fixture exceeded bounded native/fact turns')
        dispatch_hierarchy_invalidations(self.repo, {target['id']})
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {target['id']})), 1)
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['catalog_decision']['inclusion'], 'active', workspace['catalog_decision'])
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 60)
        self.assertEqual(self.run_job(['catalog_publish']), 'succeeded')
        self.assertIn(workspace['id'], {row['id'] for row in read_snapshot(self.snapshot)['items']})
        original_root = self.lead_pages[ROOT]
        self.lead_pages[ROOT] = page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
        request_listing(self.repo, target['id'], target,
                        refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
        with patch('collectors.sources.fetch', side_effect=self.lead_listing_fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        with self.repo.connection() as db:
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertTrue(hierarchy_publication_pending(db))
        self.assertGreater(account_ingestion_issues(self.repo, [target])['hierarchy_invalidations']['total'], 0)
        dispatch_hierarchy_invalidations(self.repo, {target['id']})
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {target['id']})), 1)
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        with self.repo.connection() as db:
            current = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertNotEqual(current['catalog_decision']['inclusion'], 'active')
            self.assertEqual(current['catalog_decision']['reason'], 'official_identity_evidence_unavailable')
            self.assertFalse(hierarchy_publication_pending(db))
        self.assertNotIn(workspace['id'], {row['id'] for row in catalog_items(self.repo)})
        self.drain_listing(self.lead_listing_fetch)
        with self.repo.connection() as db:
            turns_before = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        self.lead_pages[ROOT] = original_root
        request_listing(self.repo, target['id'], target,
                        refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=2)).isoformat())
        with patch('collectors.sources.fetch', side_effect=self.lead_listing_fetch):
            self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
        dispatch_hierarchy_invalidations(self.repo, {target['id']})
        self.assertEqual(len(dispatch_workspace_projections(self.repo, {target['id']})), 1)
        self.assertEqual(self.run_job(['ingestion_project']), 'workspace_projected')
        with self.repo.connection() as db:
            restored = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(restored['catalog_decision']['inclusion'], 'active', restored['catalog_decision'])
            self.assertTrue(_current_grant(db, grant, {'ownership': 'container'}))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns_before)
            self.assertFalse(hierarchy_publication_pending(db))
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 120)
        self.assertEqual(self.run_job(['catalog_publish']), 'succeeded')
        self.assertIn(workspace['id'], {row['id'] for row in read_snapshot(self.snapshot)['items']})

    def test_original_trf6_three_html_pages_and_opening_pdf_verify_one_edition_only(self):
        directory = Path(__file__).resolve().parents[2] / 'docs/verification'
        html = json.loads((directory / 'ingestion-v2-trf6-canary.json').read_text())
        pdf = json.loads((directory / 'ingestion-v2-trf6-lead-pdf.json').read_text())['request']
        pages = {row['requested_url']: _ResponseBody(gzip.decompress(base64.b64decode(row['body'])), row['http_evidence'])
                 for row in html['requests']}
        original = gzip.decompress(base64.b64decode(pdf['body']))
        self.assertEqual(hashlib.sha256(original).hexdigest(), pdf['sha256'])
        self.assertEqual(len(original), pdf['bytes'])
        root = html['requests'][0]['requested_url']
        policy = Path(__file__).resolve().parents[1] / 'reference_data/discovery_policy.json'
        initialize_discovery(self.repo, policy)
        entry = self.registry.get(self.source)
        entry.update(url=root, kind='institution', definition=None, authority_status='approved', jurisdiction='federal',
                     branch='judiciary', geography={'jurisdiction': 'federal', 'state': None, 'municipality_id': None})
        entry.pop('reader_template', None)
        entry['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': root, 'verified_namespace': root,
            'verified_scope': publisher_scope(entry), 'verified_institution': 'Tribunal Regional Federal da 6ª Região'}
        self.registry.revise(entry, entry['revision'], 'isolated original TRF6 authority; no reader bootstrap')
        initialize_discovery(self.repo, policy)
        dispatch_discovery(self.repo, self.queue, int(time.time()))
        def fetch(url, **options):
            if url not in pages:
                raise URLError('unassessed original category outside bounded capture')
            return pages[url]
        with patch('app.source_validation.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        target = {**qualified_definition(self.registry.get(self.source)), 'id': self.source, 'registry_id': self.source}
        request_listing(self.repo, self.source, target)
        self.drain_listing(fetch)
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('listing', 'waiting_inspection'))
        fetched = []
        def preview(url, **options):
            fetched.append(url)
            self.assertEqual(options['permission'], {'roots': [], 'exact': [url]})
            return _ResponseBody(original, pdf['http_evidence']) if url == pdf['requested_url'] else pages[url]
        with patch('app.ingestion_lead_inspection.fetch', side_effect=preview):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'awaiting_lead_pdf')
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        self.assertEqual(fetched, [html['requests'][2]['requested_url'], pdf['requested_url']])
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(workspace['notice_id'], '1/2024')
            self.assertEqual(workspace['institution'], 'Tribunal Regional Federal da 6ª Região')
            self.assertEqual(workspace['original_published_at'], '2024-10-11')
            inspection = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            self.assertEqual(inspection['lead_pdf']['identity']['issued_on'], '2024-10-10')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)
            self.assertIn('current_registration_status', workspace['eligibility']['unknown_fields'])
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_newer_shared_raw_bytes_are_not_overwritten_by_an_older_preview(self):
        self.pending_lead()
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        newer = opening_pdf().replace(b'%PDF-1.3', b'%PDF-1.4')
        resource = register_resource(self.repo, self.source, PDF)
        digest = hashlib.sha256(newer).hexdigest()
        document = {'url': PDF, 'sha256': digest, 'archive_key': archive_response('current_pdf', newer, digest),
                    'media_type': 'application/pdf'}
        record_version(self.repo, resource, document)
        self.assertEqual(self.run_job(['ingestion_admission']), 'awaiting_inspection_cpu')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT digest FROM resource_versions WHERE resource_key=?', (resource,)).fetchone()[0], digest)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)

    def test_unknown_lead_policy_and_mutated_row_cannot_authorize_owned_processing(self):
        self.pending_lead()
        self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        with self.repo.connection() as db:
            granted = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
        context = evidence_context(self.repo, granted['source_id'], granted['record_key'], granted['record_revision'])
        from app.ingestion_routes import RouteChanged
        with self.repo.connection() as db:
            unrelated = {**context, 'publisher': {**context['publisher'], 'kind': 'organizer'}}
            with self.assertRaises(RouteChanged):
                verified_lead(db, unrelated)
        with self.repo.connection() as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
            original = json.loads(grant['payload'])
            invalid = json.loads(grant['payload'])
            invalid['evidence']['lead_pdf']['policy'] = 999
            db.execute('UPDATE ingestion_resource_grants SET payload=? WHERE id=?', (json.dumps(invalid), grant['id']))
            changed = dict(db.execute('SELECT * FROM ingestion_resource_grants').fetchone())
            self.assertFalse(_current_grant(db, changed, {'ownership': 'container'}))
            db.execute('UPDATE ingestion_resource_grants SET payload=? WHERE id=?', (json.dumps(original), grant['id']))
            inspection = json.loads(db.execute('SELECT payload FROM ingestion_inspection_evidence').fetchone()[0])
            turn_id = inspection['lead_pdf']['native']['turn_id']
            saved = db.execute('SELECT payload FROM processing_turns WHERE id=?', (turn_id,)).fetchone()[0]
            foreign = json.loads(saved)
            foreign['subject_payload']['record_key'] = 'another-record'
            db.execute('UPDATE processing_turns SET payload=? WHERE id=?', (json.dumps(foreign), turn_id))
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))
            db.execute('UPDATE processing_turns SET payload=? WHERE id=?', (saved, turn_id))
            inspection['lead_pdf']['link']['row_text'] = 'Unrelated original publication'
            db.execute('UPDATE ingestion_inspection_evidence SET payload=?', (json.dumps(inspection),))
            self.assertFalse(_current_grant(db, grant, {'ownership': 'container'}))

    def test_expired_native_preview_result_cannot_commit_or_create_a_grant(self):
        self.pending_lead()
        leased = self.queue.claim(['ingestion_inspection_cpu'])
        self.assertIsNotNone(leased)
        started, release, pinned = Event(), Event(), {}
        real_popen = subprocess.Popen
        def launch(command, **options):
            return HeldSupervisor(real_popen(command, **options), started, release, pinned, self.repo)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch('app.ingestion_controlled_process.subprocess.Popen', side_effect=launch):
                future = pool.submit(process_job, self.repo, self.queue, leased, self.snapshot)
                try:
                    self.assertTrue(started.wait(20))
                    with self.repo.connection() as db:
                        if hasattr(db, 'raw'):
                            self.assertNotEqual(db.execute('SELECT pg_backend_pid()').fetchone()[0], pinned['worker_connection_pid'])
                        db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (leased['id'],))
                    replacement = self.queue.claim(['ingestion_inspection_cpu'])
                    self.assertEqual(replacement['id'], leased['id'])
                    self.assertNotEqual(replacement['lease_token'], leased['lease_token'])
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=20), 'lease_lost')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_inspection_evidence').fetchone()[0], 'fetched')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 0)

    def test_parent_removed_while_native_preview_runs_rejects_old_result(self):
        target, _ = self.pending_lead()
        leased = self.queue.claim(['ingestion_inspection_cpu'])
        started, release, pinned = Event(), Event(), {}
        real_popen = subprocess.Popen
        def launch(command, **options):
            return HeldSupervisor(real_popen(command, **options), started, release, pinned, self.repo)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch('app.ingestion_controlled_process.subprocess.Popen', side_effect=launch):
                future = pool.submit(process_job, self.repo, self.queue, leased, self.snapshot)
                try:
                    self.assertTrue(started.wait(20))
                    self.lead_pages[ROOT] = page('<a id="trainees" href="trainees/"><h3>Estagiários</h3></a>')
                    request_listing(self.repo, target['id'], target,
                                    refresh_token=(datetime.now(timezone.utc) + timedelta(seconds=1)).isoformat())
                    with patch('collectors.sources.fetch', side_effect=self.lead_listing_fetch):
                        self.assertEqual(self.run_job(['ingestion_listing']), 'ready')
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=20), 'superseded')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT state FROM ingestion_inspection_evidence').fetchone()[0], 'fetched')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 0)


class LeadInspectionSqliteTest(LeadInspectionAssertions, unittest.TestCase):
    repository = staticmethod(hierarchy.InstitutionHierarchyWorkerSqliteTest.repository)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class LeadInspectionPostgresTest(LeadInspectionAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository

    def test_materialize_waiting_for_merge_pool_does_not_hold_grant_lock(self):
        changed = edition_pdf([[HEADER, 'A INSTITUICAO FEDERAL, torna publica a realizacao de concurso publico.',
                               'Versao atualizada do mesmo edital.']])
        grant = self.changed_owned_pdf(changed, materialize=False)
        task = self.queue.claim(['ingestion_materialize'])
        with ThreadPoolExecutor(max_workers=1) as pool, self.repo.connection() as blocker:
            blocker.execute('BEGIN')
            blocker.execute('SELECT pg_advisory_xact_lock(74201946)')
            future = pool.submit(process_job, self.repo, self.queue, task, self.snapshot)
            try:
                deadline, waiting = time.monotonic() + 10, None
                while time.monotonic() < deadline:
                    with self.repo.connection() as observer:
                        waiting = observer.execute('''SELECT pid FROM pg_stat_activity WHERE pid<>pg_backend_pid()
                            AND wait_event_type='Lock' AND query=?''', ('SELECT pg_advisory_xact_lock(74201946)',)).fetchone()
                    if waiting is not None:
                        break
                    time.sleep(0.01)
                self.assertIsNotNone(waiting, 'Actual handoff worker did not reach the held merge/admission pool')
                blocker.execute("SET LOCAL lock_timeout='2s'")
                blocker.execute('UPDATE ingestion_resource_grants SET active=active WHERE id=?', (grant['id'],))
            finally:
                blocker.execute('ROLLBACK')
            self.assertEqual(future.result(timeout=15), 'materialized')
