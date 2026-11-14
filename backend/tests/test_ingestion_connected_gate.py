"""Connected official-directory/reader/container fixture; cohort activation is explicit test setup."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import copy
import hashlib
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
import json
import os
import time
import unittest
from unittest.mock import patch

from app.catalog_projection import catalog_items, dispatch_catalog
from app.collection import configured_targets
from app.ingestion_authority import publisher_scope
from app.ingestion_dispatch import dispatch_source
from app.ingestion_listing import request_listing
from app.ingestion_fetch import request_fetch
from app.ingestion_fact_refresh import dispatch_fact_refreshes
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.research_workflow import request_research
from app.worker import process_job
from app.snapshot import read_snapshot
from app.workspace_views import preliminary_workspaces, workspace_documents
from test_ingestion_institution_acquisition import InstitutionAcquisitionAssertions, FIRST, SECOND
from test_ingestion_integrated_release import IntegratedReleaseAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


ROOT = 'https://new-institution.example.org/concursos'
BANK = 'https://organizer.example.org/edital/01'
BANK_PDF = 'https://files.example.org/edital-01.pdf'
EXTRA_PDF = 'https://extras.example.org/programa-01.pdf'
GAZETTE = 'https://gazette.example.org/journal'
EDITION = 'https://gazette.example.org/journal/edition.pdf'


class ConnectedGateAssertions:
    setUp = InstitutionAcquisitionAssertions.setUp
    prepare = InstitutionAcquisitionAssertions.prepare
    record = InstitutionAcquisitionAssertions.record
    run_job = InstitutionAcquisitionAssertions.run_job
    select = InstitutionAcquisitionAssertions.select
    enumerate = InstitutionAcquisitionAssertions.enumerate
    discover_unknown_institution = InstitutionAcquisitionAssertions.discover_unknown_institution
    validate_pages = InstitutionAcquisitionAssertions.validate_pages
    enumerate_acquired = InstitutionAcquisitionAssertions.enumerate_acquired

    def drain(self, kinds, permitted):
        outcomes = []
        for _ in range(64):
            job = self.queue.claim(kinds)
            if job is None:
                return outcomes
            outcome = process_job(self.repo, self.queue, job, self.snapshot)
            self.assertIn(outcome, permitted, (job['kind'], self.queue.get(job['job_key'])))
            outcomes.append(outcome)
        self.fail('Connected fixture exceeded its finite worker turn budget')

    def active_sources(self):
        request_research(self.repo, self.owner, force=True)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        sources = configured_targets(self.repo, self.owner)
        # R5 is deliberately visible: a verified reader still needs cohort activation.
        for source in sources:
            with self.repo.connection() as db:
                route = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', ('source:' + source['id'],)).fetchone()
            if route is not None and route['mode'] == 'v2':
                continue
            set_route(self.repo, 'source:' + source['id'], 'v2', 0 if route is None else route['epoch'],
                      {'reason': 'isolated connected-gate technical cohort activation'})
        return sources

    def bootstrap_gazette(self):
        base = self.registry.get(self.source)
        entry = {key: copy.deepcopy(base[key]) for key in ('label', 'kind', 'geography', 'jurisdiction', 'branch')}
        entry.update(id='connected_gazette', label='Fixture official gazette', kind='gazette', url=GAZETTE,
                     provenance_url='https://gazette.example.org/official', definition=None)
        self.assertTrue(self.registry.discover(entry))
        current = self.registry.get(entry['id'])
        current.update(authority_status='approved')
        current['authority_review'] = {'reviewer_id': self.owner, 'evidence_url': entry['provenance_url'],
            'verified_namespace': GAZETTE, 'verified_scope': publisher_scope(current)}
        current['definition'] = {'label': current['label'], 'url': GAZETTE, 'adapter': 'json', 'role': 'gazette',
            'jurisdiction': 'state', 'branch': 'executive', 'geography': current['geography'],
            'allowed_hosts': ['gazette.example.org'], 'path_prefix': '/journal', 'config': {
                'items_path': 'items', 'fields': {'title': 'title', 'url': 'url', 'published_at': 'date'},
                'record_mapping': {'id_path': 'id', 'kind': 'publication', 'end_path': 'end'},
                'act_boundary': {'start_pattern': r'^BEGIN (?P<id>[A-Z0-9]+) (?P<issuer>[^\n]+)$',
                                 'end_pattern': r'END (?P<id>[A-Z0-9]+)'}}}
        self.registry.revise(current, current['revision'], 'explicit preverified gazette fixture bootstrap')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(entry['id']),
                {'status': 'sample_validated', 'enumeration_verified': True})
        return entry['id']

    def block(self, host):
        with self.repo.connection() as db:
            db.execute('INSERT INTO ingestion_http_hosts(host,blocked_until) VALUES (?,?) ON CONFLICT(host) DO UPDATE SET blocked_until=excluded.blocked_until',
                       (host, time.time() + 120))

    def publish_all(self, sources):
        dispatch_workspace_projections(self.repo, {source['id'] for source in sources})
        self.drain(['ingestion_project'], {'workspace_projected'})
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 60)
        self.drain(['catalog_publish'], {'succeeded'})

    def test_directory_to_acquired_organizer_and_blocked_gazette_is_one_connected_workflow(self):
        candidate = self.discover_unknown_institution()
        institution = b'<span itemprop="hiringOrganization" class="employing-institution">Instituto Novo</span>'
        first = FIRST.replace(b'<article>', b'<article data-contest-id="first">').replace(b'</h2>', b'</h2>' + institution)
        duplicate = (b'<article data-contest-id="first-alias"><h2>Concurso publico Edital 01/2026</h2>'
            b'<a href="/concursos/01-alias">Concurso publico Edital 01/2026</a></article>')
        first = first.replace(b'<a rel="next"', duplicate + b'<a rel="next"')
        second = SECOND.replace(b'<article>', b'<article data-contest-id="second">').replace(b'</h2>', b'</h2>' + institution)
        second = second.replace(b'<p class="end-of-results">',
            b'<article data-contest-id="simplified"><h2>Processo seletivo simplificado Edital 07/2026</h2>' + institution +
            b'<a href="/concursos/07">Processo seletivo simplificado Edital 07/2026</a></article><p class="end-of-results">')
        acquired, _ = self.validate_pages(candidate, {ROOT: first, ROOT + '?page=2': second})
        self.assertEqual(acquired['reader']['state'], 'enumeration_ready')
        # Native IDs are explicit protocol bootstrap from the archived article attributes.
        acquired['definition']['config']['record_reader']['id_attribute'] = 'data-contest-id'
        acquired['reader_template'] = copy.deepcopy(acquired['definition'])
        self.registry.revise(acquired, acquired['revision'], 'connected fixture observed stable native article IDs')
        self.queue.enqueue('source_validation', 'connected-gate-native-ids:' + candidate, {'source_id': candidate})
        pages = {ROOT: first, ROOT + '?page=2': second}
        with patch('collectors.sources.fetch', side_effect=lambda url, **options: pages[url]), \
             patch('app.source_validation.fetch', side_effect=lambda url, **options: pages[url]):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        self.assertEqual(self.registry.get(candidate)['reader']['state'], 'enumeration_ready')
        self.bootstrap_gazette()
        self.block('gazette.example.org')
        self.block('extras.example.org')
        source, requests = self.enumerate_acquired(candidate, {ROOT: first, ROOT + '?page=2': second})
        self.assertEqual(requests, [ROOT, ROOT + '?page=2'])
        self.drain(['ingestion_admission'], {'admitted', 'waiting_inspection', 'exclude'})
        detail = {
            ROOT + '/01': ('<html><main><h1>Instituto Novo - Concurso publico Edital 01/2026</h1>'
                f'<a href="{BANK}">Banca organizadora do concurso publico Edital 01/2026</a></main></html>').encode(),
            ROOT + '/01-alias': (f'<html><main><h1>Concurso publico Edital 01/2026</h1>'
                f'<a href="{BANK_PDF}">Edital de abertura</a></main></html>').encode(),
            ROOT + '/02': ('<html><main><h1>Instituto Novo - Concurso publico Edital 02/2026</h1>'
                '<a href="https://files.example.org/edital-02.pdf">Edital de abertura</a></main></html>').encode(),
        }
        with patch('app.ingestion_inspection.fetch', side_effect=lambda url, **options: detail[url]):
            self.drain(['ingestion_inspection'], {'awaiting_inspection_cpu'})
        self.drain(['ingestion_inspection_cpu'], {'inspection_verified'})
        self.drain(['ingestion_admission'], {'admitted'})
        self.drain(['ingestion_container'], {'container_complete', 'container_continued'})
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_organizer_links').fetchone()[0], 1)

        bank_body = (f'<html><nav><a href="https://youtube.com/irrelevant">Outro</a></nav><main>'
            f'<h1>Concurso publico Edital 01/2026</h1><a href="{BANK_PDF}">Edital de abertura</a>'
            f'<a href="{EXTRA_PDF}">Conteudo programatico Edital 01/2026</a></main></html>').encode()
        with patch('app.ingestion_organizer_acquisition.fetch', return_value=bank_body):
            self.assertEqual(self.run_job(['ingestion_organizer_acquire']), 'organizer_reader_ready')
        sources = self.active_sources()
        organizer, = [item for item in sources if self.registry.get(item['registry_id'])['kind'] == 'organizer']
        gazette, = [item for item in sources if item['registry_id'] == 'connected_gazette']
        request_listing(self.repo, gazette['id'], gazette)
        with patch('collectors.deadline_fetch._fetch', side_effect=AssertionError('Blocked gazette must not reach HTTP')):
            self.assertEqual(self.run_job(['ingestion_listing']), 'waiting_publisher')
        request_listing(self.repo, organizer['id'], organizer)
        with patch('collectors.sources.fetch', return_value=bank_body):
            self.assertEqual(self.run_job(['ingestion_listing']), 'idle')
        self.drain(['ingestion_admission'], {'admitted'})
        with patch('app.ingestion_inspection.fetch', return_value=bank_body):
            self.drain(['ingestion_inspection'], {'awaiting_inspection_cpu'})
        self.drain(['ingestion_inspection_cpu'], {'inspection_verified'})
        self.drain(['ingestion_admission'], {'admitted'})
        self.drain(['ingestion_container'], {'container_complete', 'container_continued'})
        documents = {BANK_PDF: edition_pdf([self.opening('01/2026')]),
            'https://files.example.org/edital-02.pdf': edition_pdf([self.opening('02/2026', unknown=True)])}
        with patch('app.ingestion_downloads.fetch', side_effect=lambda url, **options: documents[url]):
            download_outcomes = self.drain(['ingestion_fetch'], {'succeeded', 'waiting_publisher'})
        self.assertIn('waiting_publisher', download_outcomes)
        self.drain(['ingestion_materialize'], {'materialized'})
        self.merge_duplicate_during_native(source, pages, duplicate, institution, documents[BANK_PDF])
        expired = self.queue.claim(['ingestion_reconcile'])
        self.assertIsNotNone(expired)
        with self.repo.connection() as db:
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (expired['id'],))
        replacement = self.queue.claim(['ingestion_reconcile'])
        self.assertIsNotNone(replacement)
        self.assertNotEqual(expired['lease_token'], replacement['lease_token'])
        self.assertEqual(process_job(self.repo, self.queue, expired, self.snapshot), 'lease_lost')
        self.assertIn(process_job(self.repo, self.queue, replacement, self.snapshot), {'succeeded', 'checkpointed'})
        self.drain(['ingestion_reconcile'], {'succeeded', 'checkpointed'})
        self.drain(['ingestion_facts'], {'facts_complete', 'facts_continued'})
        self.publish_all(sources)
        before = preliminary_workspaces(self.repo, self.repo.get_region_preferences(self.owner))['items']
        self.assertEqual({item['details']['notice_id'] for item in before}, {'1/2026', '2/2026'})
        with self.repo.connection() as db:
            blocked = db.execute("SELECT state,attempts,last_error FROM worker_jobs WHERE kind='ingestion_listing' AND state='queued'").fetchall()
            self.assertEqual(len(blocked), 1)
            self.assertEqual(blocked[0]['attempts'], 0)
            self.assertIn('gazette.example.org', blocked[0]['last_error'])
            db.execute("UPDATE ingestion_http_hosts SET blocked_until=0 WHERE host='gazette.example.org'")
            db.execute("UPDATE worker_jobs SET available_at=0 WHERE kind='ingestion_listing' AND state='queued'")
        listing = json.dumps({'items': [{'id': 'edition-20261104', 'title': 'Edicao oficial 04/11/2026',
            'url': EDITION, 'date': '2026-11-04'}], 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=listing):
            self.assertEqual(self.run_job(['ingestion_listing']), 'idle')
        self.drain(['ingestion_admission'], {'edition_inventoried'})
        acts = []
        for key, notice, lines in (
            ('A1', '01/2026', self.opening('01/2026')),
            ('A2', '02/2026', self.opening('02/2026', unknown=True)),
            ('A3', '03/2026', ['Homologo o resultado final do concurso publico regido pelo Edital 03/2026.']),
            ('A4', None, ['Portaria 9/2026 de 01/11/2026. Fica autorizado concurso publico para provimento de cargos efetivos.']),
            ('A5', '05/2026', self.opening('05/2026', opening='10/11/2026')),
            ('A6', '06/2026', [line.replace('20/11/2026', '25/10/2026') for line in self.opening('06/2026', opening='02/10/2026')])):
            acts.extend([f'BEGIN {key} Instituto Novo', *lines, f'END {key}'])
        with patch('app.ingestion_downloads.fetch', return_value=edition_pdf([acts])):
            self.assertEqual(self.run_job(['ingestion_fetch']), 'succeeded')
        self.drain(['ingestion_edition_ready'], {'edition_ready'})
        self.drain(['ingestion_materialize'], {'materialized'})
        self.drain(['ingestion_gazette'], {'complete', 'checkpointed', 'gazette_complete', 'indexed'})
        self.drain(['ingestion_admission'], {'admitted', 'exclude'})
        self.drain(['ingestion_reconcile'], {'succeeded', 'checkpointed'})
        self.drain(['ingestion_facts'], {'facts_complete', 'facts_continued'})
        self.publish_all(sources)
        with self.repo.connection() as db:
            rows = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM contest_workspaces WHERE canonical_id IS NULL')]
        by_notice = {row['notice_id']: row for row in rows}
        self.assertEqual({key: (row['id'], row['catalog_decision']['inclusion'], row['catalog_decision']['stage'])
            for key, row in by_notice.items()}, {
                '1/2026': ('discovered-75baec95c083abfdbf57a467', 'active', 'registration_open'),
                '2/2026': ('discovered-76733e02cb94107018bfda62', 'preliminary', 'unknown'),
                '3/2026': ('discovered-1492f52df51f4322be0fd45b', 'excluded', 'finalized'),
                None: ('discovered-8238664a2a94a4364682ab5d', 'active', 'authorized'),
                '5/2026': ('discovered-e524735c2d646618b6dcbe1b', 'active', 'published'),
                '6/2026': ('discovered-be81f9d12d078e07de94577c', 'excluded', 'registration_closed')})
        expected = {by_notice[key]['id'] for key in ('1/2026', '5/2026', None)}
        self.assertEqual({item['id'] for item in catalog_items(self.repo)}, expected)
        self.assertEqual({item['id'] for item in read_snapshot(self.snapshot)['items']}, expected)
        preliminary = preliminary_workspaces(self.repo, self.repo.get_region_preferences(self.owner))['items']
        self.assertEqual({item['id'] for item in preliminary}, {by_notice['2/2026']['id']})
        evidence = by_notice['1/2026']['catalog_decision']['evidence']
        self.assertNotIn(EXTRA_PDF, repr(evidence))
        self.assertNotIn('youtube.com', repr(rows))
        inventory = workspace_documents(self.repo, by_notice['1/2026']['id'], include_preview=True)
        self.assertEqual({item['url']: item['extraction_status'] for item in inventory},
                         {EDITION: 'extracted', BANK_PDF: 'extracted', EXTRA_PDF: 'pending'})
        self.assertEqual({proof['source_url'] for proof in evidence}, {BANK_PDF, EDITION})
        gazette_proof = [proof for proof in evidence if proof['source_url'] == EDITION]
        self.assertTrue(gazette_proof)
        self.assertEqual({(proof['page'], proof['first_line'], proof['last_line']) for proof in gazette_proof}, {(1, 1, 9)})
        self.assertEqual(len({proof['unit_key'] for proof in gazette_proof}), 1)
        with self.repo.connection() as db:
            coverage = db.execute('SELECT stage,state,payload FROM ingestion_coverage').fetchall()
            self.assertEqual(len(coverage), 4)
            self.assertEqual({(row['stage'], row['state']) for row in coverage},
                             {('listing_enumeration', 'bounded_complete')})
            self.assertEqual(sorted(json.loads(row['payload'])['chain']['pages'] for row in coverage), [1, 1, 1, 2])
            self.assertTrue(all(json.loads(row['payload'])['national_coverage_verified'] is False for row in coverage))
            waiting = db.execute("SELECT kind,state,attempts,last_error FROM worker_jobs WHERE kind='ingestion_fetch' AND state='queued'").fetchall()
            self.assertEqual([dict(row) for row in waiting], [{'kind': 'ingestion_fetch', 'state': 'queued',
                'attempts': 0, 'last_error': 'Publisher request waiting: extras.example.org'}])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE state='dead'").fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_organizer_links').fetchone()[0], 1)
            excluded = db.execute('SELECT outcome,workspace_id FROM discovery_records WHERE payload LIKE ?',
                                  ('%Processo seletivo simplificado%',)).fetchall()
            self.assertEqual([dict(row) for row in excluded],
                             [{'outcome': 'unsupported_selection_kind', 'workspace_id': None}])
        with self.assertRaises(self.main.HTTPException) as unavailable:
            self.main.chat(self.main.ChatRequest(question='Quais cargos?', opportunity_id=by_notice['1/2026']['id']), self.request)
        self.assertEqual(unavailable.exception.status_code, 503)
        self.refresh_owned_bank_pdf(organizer, sources, documents[BANK_PDF], expected)
        self.add_dated_amendment(organizer, sources, bank_body, by_notice['1/2026']['id'], expected)
        self.verify_merged_chat_privacy(by_notice['1/2026']['id'])

    def verify_merged_chat_privacy(self, workspace):
        other = self.repo.create_user('connected-gate-other', 'another-private-password')
        self.repo.set_profile(self.owner, 'CONNECTED_OWNER_PRIVATE_PROFILE')
        self.repo.set_profile(other, 'OTHER_ACCOUNT_PRIVATE_PROFILE')
        def answer(question, selected, **options):
            self.assertIn('CONNECTED_OWNER_PRIVATE_PROFILE', repr(selected))
            self.assertNotIn('OTHER_ACCOUNT_PRIVATE_PROFILE', repr(selected))
            official = next(item for item in selected if item['id'].startswith('workspace-'))
            self.assertTrue(any('Analista de informatica' in page['text'] for page in official['pages']))
            return {'answer': 'Resposta baseada no texto oficial armazenado',
                    'citations': [{'document_id': official['id'], 'page': 1}]}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), patch.object(self.main, 'answer_question', side_effect=answer):
            response = self.main.chat(self.main.ChatRequest(question='Quais cargos?', opportunity_id=workspace, include_profile=True), self.request)
        self.assertEqual(response['citations'][0]['source_url'], BANK_PDF)
        self.assertNotIn('PRIVATE_PROFILE', Path(self.snapshot).read_text())

    def merge_duplicate_during_native(self, source, pages, duplicate, issuer, original_pdf):
        from test_ingestion_connected_merge import HeldSupervisor
        from app.ingestion_controlled_process import controlled_receipt_directory
        from app.ingestion_supervisor import recover_exit_receipts
        with self.repo.connection() as db:
            rows = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM contest_workspaces')]
            alias, = [row for row in rows if row['notice_id'] == '1/2026' and row['identity_state'] == 'provisional']
            canonical, = [row for row in rows if row['notice_id'] == '1/2026' and row['identity_state'] == 'confirmed']
            association = db.execute('SELECT id FROM contest_resources WHERE workspace_id=?', (alias['id'],)).fetchone()[0]
        queued = self.queue.get('contest_resource:' + association)
        self.assertTrue(self.queue.promote(queued['job_key'], queued['payload']))
        leased = self.queue.claim(['ingestion_reconcile'])
        self.assertEqual(leased['payload']['association_id'], association)
        started, release, pinned = Event(), Event(), {}
        real_popen = subprocess.Popen
        def launch(command, **options):
            self.assertEqual(command[2], 'app.ingestion_supervisor')
            return HeldSupervisor(real_popen(command, **options), started, release, pinned, self.repo)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with patch('app.ingestion_controlled_process.subprocess.Popen', side_effect=launch):
                future = pool.submit(process_job, self.repo, self.queue, leased, self.snapshot)
                try:
                    self.assertTrue(started.wait(20), 'Native duplicate result did not reach its actual I/O barrier')
                    self.assertEqual(pinned['digest'], hashlib.sha256(original_pdf).hexdigest())
                    self.assertTrue(pinned['supervisor_result']['complete'])
                    self.assertIn('Analista de informatica', pinned['supervisor_result']['output'])
                    replacement = self.confirm_duplicate(source, pages, duplicate, issuer, alias, canonical, leased, pinned)
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=20), 'lease_lost')
        self.assertEqual(process_job(self.repo, self.queue, replacement, self.snapshot), 'lease_lost')
        self.assertEqual(self.queue.get(leased['job_key'])['state'], 'cancelled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', (alias['id'],)).fetchone()[0], canonical['id'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_executions WHERE association_id=? AND state='applied'", (association,)).fetchone()[0], 0)
            provenance = [json.loads(row['payload']) for row in db.execute('''SELECT payload FROM resource_provenance WHERE association_id IN
                (SELECT id FROM contest_resources WHERE workspace_id=?)''', (canonical['id'],))]
            self.assertIn(alias['identity_evidence']['record_key'], {item['record_key'] for item in provenance})
            self.assertNotIn(alias['id'], {item['id'] for item in catalog_items(self.repo)})
        recover_exit_receipts(self.repo, controlled_receipt_directory())

    def confirm_duplicate(self, source, pages, duplicate, issuer, alias, canonical, leased, pinned):
        with self.repo.connection() as db:
            if hasattr(db, 'raw'):
                self.assertNotEqual(db.execute('SELECT pg_backend_pid()').fetchone()[0], pinned['worker_connection_pid'])
            execution = json.loads(db.execute('SELECT input FROM ingestion_executions WHERE job_id=?', (leased['id'],)).fetchone()[0])
            self.assertEqual(execution['document']['sha256'], pinned['digest'])
            db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (leased['id'],))
        replacement = self.queue.claim(['ingestion_reconcile'])
        self.assertEqual(replacement['id'], leased['id'])
        self.assertNotEqual(replacement['lease_token'], leased['lease_token'])
        confirmed = duplicate.replace(b'</h2>', b'</h2>' + issuer)
        refreshed = {**pages, ROOT: pages[ROOT].replace(duplicate, confirmed)}
        request_listing(self.repo, source['id'], source, refresh_token='2026-11-04T14:00:00+00:00')
        with patch('collectors.sources.fetch', side_effect=lambda url, **options: refreshed[url]):
            self.drain(['ingestion_listing'], {'ready', 'idle', 'waiting_publisher'})
        self.drain(['ingestion_admission'], {'admitted'})
        merger = self.queue.claim(['ingestion_merge'])
        self.assertIsNotNone(merger)
        self.assertEqual(merger['payload']['alias_id'], alias['id'])
        self.assertEqual(merger['payload']['canonical_id'], canonical['id'])
        self.assertEqual(process_job(self.repo, self.queue, merger, self.snapshot), 'merged')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                (source['id'], alias['identity_evidence']['record_key'])).fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile' AND state IN ('queued','running')").fetchone()[0], 2)
        return replacement

    def refresh_owned_bank_pdf(self, organizer, sources, original, expected):
        with self.repo.connection() as db:
            resource = db.execute('SELECT resource_key FROM linked_resources WHERE url=?', (BANK_PDF,)).fetchone()[0]
            initial = dict(db.execute('SELECT raw_revision,semantic_generation FROM ingestion_resource_state WHERE resource_key=?',
                                      (resource,)).fetchone())
        amended = edition_pdf([[line.replace('Analista de informatica', 'Analista de tecnologia da informacao')
                               for line in self.opening('01/2026')]])
        for index, body in enumerate((original, amended, original)):
            request_fetch(self.repo, resource, organizer['id'], int(time.time()), force=True)
            with patch('app.ingestion_downloads.fetch', return_value=body):
                self.assertEqual(self.run_job(['ingestion_fetch']), 'succeeded')
            self.drain(['ingestion_materialize'], {'materialized'})
            self.drain(['ingestion_reconcile'], {'succeeded', 'checkpointed'})
            self.drain(['ingestion_facts'], {'facts_complete', 'facts_continued'})
            self.publish_all(sources)
            self.assertEqual({item['id'] for item in catalog_items(self.repo)}, expected)
            with self.repo.connection() as db:
                state = dict(db.execute('SELECT raw_revision,semantic_generation FROM ingestion_resource_state WHERE resource_key=?',
                                        (resource,)).fetchone())
            self.assertEqual(state, {key: value + index for key, value in initial.items()})
        with self.repo.connection() as db:
            versions = [row['digest'] for row in db.execute('SELECT digest FROM resource_versions WHERE resource_key=? ORDER BY revision',
                                                            (resource,))]
            self.assertEqual(len(versions), 3)
            self.assertEqual(versions[0], versions[2])
            self.assertNotEqual(versions[0], versions[1])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces WHERE canonical_id IS NULL').fetchone()[0], 6)

    def add_dated_amendment(self, organizer, sources, bank_body, workspace, expected):
        amendment_url = 'https://files.example.org/retificacao-01.pdf'
        updated = bank_body.replace(b'</main>',
            f'<a href="{amendment_url}">Retificacao do Edital 01/2026 de 03/11/2026</a></main>'.encode())
        request_listing(self.repo, organizer['id'], organizer, refresh_token='2026-11-05T18:01:00+00:00')
        with patch('collectors.sources.fetch', return_value=updated):
            self.assertEqual(self.run_job(['ingestion_listing']), 'idle')
        self.drain(['ingestion_admission'], {'admitted'})
        with patch('app.ingestion_inspection.fetch', return_value=updated):
            self.drain(['ingestion_inspection'], {'awaiting_inspection_cpu'})
        self.drain(['ingestion_inspection_cpu'], {'inspection_verified'})
        self.drain(['ingestion_admission'], {'admitted'})
        # The merged alias's pending revision scan must hand off to its current canonical scope.
        self.drain(['ingestion_container'], {'container_complete', 'container_continued', 'container_requalified'})
        amendment = edition_pdf([['Instituto Novo. Retificacao do Edital 01/2026, de 03/11/2026.',
            'Concurso publico para provimento de cargos efetivos.',
            'Prorroga-se o prazo de inscricoes para todos os cargos ate 22/11/2026.']])
        calls = []
        def fetch(url, **options):
            calls.append(url)
            self.assertEqual(url, amendment_url)
            return amendment
        with patch('app.ingestion_downloads.fetch', side_effect=fetch):
            self.assertEqual(self.run_job(['ingestion_fetch']), 'succeeded')
        self.assertEqual(calls, [amendment_url])
        self.drain(['ingestion_materialize'], {'materialized'})
        self.drain(['ingestion_reconcile'], {'succeeded', 'checkpointed'})
        self.drain(['ingestion_facts'], {'facts_complete', 'facts_continued'})
        self.publish_all(sources)
        # The generic organizer reader cannot prove attachment publication order from prose dates.
        # Conflicting official dates must stay visible as preliminary rather than guessed current.
        with self.repo.connection() as db:
            item = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0])
        self.assertEqual(item['catalog_decision']['reason'], 'conflicting_official_events')
        self.assertEqual(item['catalog_decision']['inclusion'], 'preliminary')
        self.assertEqual({item['id'] for item in catalog_items(self.repo)}, expected - {workspace})
        self.assertEqual({item['id'] for item in read_snapshot(self.snapshot)['items']}, expected - {workspace})
        preliminary = preliminary_workspaces(self.repo, self.repo.get_region_preferences(self.owner))['items']
        self.assertIn(workspace, {item['id'] for item in preliminary})
        inventory = workspace_documents(self.repo, workspace, include_preview=True)
        self.assertEqual({item['url'] for item in inventory}, {EDITION, BANK_PDF, EXTRA_PDF, amendment_url})
        self.assertEqual(next(item for item in inventory if item['url'] == amendment_url)['extraction_status'], 'extracted')
        self.replay_attachment_dates(organizer, sources, updated, workspace, expected, amendment_url)

    def replay_attachment_dates(self, organizer, sources, body, workspace, expected, amendment_url):
        original_link = f'<a href="{BANK_PDF}">Edital de abertura</a>'.encode()
        body = body.replace(original_link, b'<article>' + original_link +
            b'<time itemprop="datePublished" datetime="2026-10-01">01/10/2026</time></article>')
        amendment_link = f'<a href="{amendment_url}">Retificacao do Edital 01/2026 de 03/11/2026</a>'.encode()
        dated = b'<time itemprop="datePublished" datetime="2026-11-04T10:00:00-03:00">04/11/2026</time>'
        for index, metadata in enumerate((dated, dated.replace(b'datePublished', b'dateModified'), b'', dated + dated, dated, dated)):
            card = b'<article>' + amendment_link + metadata + b'</article>'
            if index == 4:
                card += b'<article>' + amendment_link + dated.replace(b'10:00:00', b'11:00:00') + b'</article>'
            updated = body.replace(amendment_link, card)
            request_listing(self.repo, organizer['id'], organizer, refresh_token=f'2026-11-05T18:0{index + 2}:00+00:00')
            with patch('collectors.sources.fetch', return_value=updated):
                self.assertEqual(self.run_job(['ingestion_listing']), 'idle')
            self.drain(['ingestion_admission'], {'admitted'})
            with patch('app.ingestion_inspection.fetch', return_value=updated):
                self.drain(['ingestion_inspection'], {'awaiting_inspection_cpu'})
            self.drain(['ingestion_inspection_cpu'], {'inspection_verified'})
            self.drain(['ingestion_admission'], {'admitted'})
            self.drain(['ingestion_container'], {'container_complete', 'container_continued', 'container_requalified'})
            self.drain(['ingestion_reconcile'], {'succeeded', 'checkpointed'})
            dispatch_fact_refreshes(self.repo, {source['id'] for source in sources})
            self.drain(['ingestion_facts'], {'facts_complete', 'facts_continued'})
            self.publish_all(sources)
            with self.repo.connection() as db:
                current = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (workspace,)).fetchone()[0])
            self.assertEqual(current['catalog_decision']['inclusion'], 'active' if index in (0, 5) else 'preliminary', current)
            self.assertEqual({item['id'] for item in catalog_items(self.repo)}, expected if index in (0, 5) else expected - {workspace})
            inventory = workspace_documents(self.repo, workspace)
            amendment = next(item for item in inventory if item['url'] == amendment_url)
            if index != 4:
                self.assertEqual(amendment['published_at'], '2026-11-04T10:00:00-03:00' if index in (0, 5) else None)
            if index == 4:
                from app.ingestion_fact_context import fact_context
                with self.repo.connection() as db:
                    association = dict(db.execute('''SELECT c.* FROM contest_resources c JOIN linked_resources r
                        ON r.resource_key=c.resource_key WHERE c.workspace_id=? AND r.url=?''', (workspace, amendment_url)).fetchone())
                    context = fact_context(db, association, json.loads(association['desired_input']))
                self.assertEqual(context['publication_state'], 'conflicting')
                self.assertEqual(len(context['publication_evidence']), 2)


    def opening(self, notice, unknown=False, opening='02/11/2026'):
        return [f'Concurso publico do Instituto Novo. Edital de abertura {notice}, de 01/10/2026.',
            'Estabelece as normas para a realizacao de concurso publico.',
            'Quadro de cargos e vagas.',
            'Cargos e especialidades serao divulgados em anexo.' if unknown else 'Cargo: Analista de informatica',
            'Regime estatutario.', 'Local de trabalho: AA.',
            f'As inscricoes para todos os cargos serao realizadas no periodo de {opening} a 20/11/2026.']


class ConnectedGateSqliteTest(ConnectedGateAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ConnectedGatePostgresTest(ConnectedGateAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
