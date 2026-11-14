"""Connected merge gate with declared native HTML IDs and a real pinned CPU result."""
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import hashlib
from copy import deepcopy
import json
import os
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from app.catalog_projection import catalog_items
from app.ingestion_controlled_process import controlled_receipt_directory
from app.ingestion_listing import request_listing
from app.ingestion_supervisor import recover_exit_receipts
from app.snapshot import read_snapshot
from app.worker import process_job
from app.workspace_views import workspace_documents
from test_ingestion_connected_gate import ConnectedGateAssertions, ROOT
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts

PDF = 'https://files.example.org/connected-merge-01.pdf'
ISSUER = '<span itemprop="hiringOrganization">Instituto Novo</span>'
OPENING_DATE = '<time class="opening-date" datetime="2026-10-01">Edital de abertura publicado em 01/10/2026</time>'


class HeldSupervisor:
    def __init__(self, process, started, release, pinned, repo):
        self.process, self.started, self.release, self.pinned = process, started, release, pinned
        self.repo = repo

    def __getattr__(self, name):
        return getattr(self.process, name)

    def communicate(self, input=None, timeout=None):
        request = json.loads(input)
        path = request['command'][3]
        self.pinned.update(command=request['command'], digest=hashlib.sha256(Path(path).read_bytes()).hexdigest())
        result = self.process.communicate(input=input, timeout=timeout)
        self.pinned['supervisor_result'] = json.loads(result[0])
        with self.repo.connection() as connection:
            if hasattr(connection, 'raw'):
                self.pinned['worker_connection_pid'] = connection.execute('SELECT pg_backend_pid()').fetchone()[0]
            self.started.set()
            if not self.release.wait(30):
                raise TimeoutError('Connected merge fixture did not release the actual CPU result')
        return result


class ConnectedMergeAssertions:
    setUp = ConnectedGateAssertions.setUp
    prepare = ConnectedGateAssertions.prepare
    record = ConnectedGateAssertions.record
    run_job = ConnectedGateAssertions.run_job
    select = ConnectedGateAssertions.select
    enumerate = ConnectedGateAssertions.enumerate
    discover_unknown_institution = ConnectedGateAssertions.discover_unknown_institution
    validate_pages = ConnectedGateAssertions.validate_pages
    enumerate_acquired = ConnectedGateAssertions.enumerate_acquired
    active_sources = ConnectedGateAssertions.active_sources
    drain = ConnectedGateAssertions.drain
    publish_all = ConnectedGateAssertions.publish_all
    opening = ConnectedGateAssertions.opening

    def listing_pages(self, confirmed=False):
        issuer = ISSUER if confirmed else ''
        first = ('<html><main><h1>Concursos publicos do Instituto Novo</h1>'
            '<p>Publicacoes oficiais dos concursos publicos para cargos permanentes.</p>'
            f'<article data-contest-id="provisional"><h2>Concurso publico Edital 01/2026</h2>{issuer}{OPENING_DATE}'
            '<a href="/concursos/provisional">Concurso publico Edital 01/2026</a></article>'
            f'<article data-contest-id="confirmed"><h2>Concurso publico Edital 01/2026</h2>{ISSUER}{OPENING_DATE}'
            '<a href="/concursos/confirmed">Concurso publico Edital 01/2026</a></article>'
            '<a rel="next" href="/concursos?page=2">Proxima pagina</a></main></html>').encode()
        second = ('<html><main><h1>Concursos publicos do Instituto Novo</h1>'
            f'<article data-contest-id="confirmed"><h2>Concurso publico Edital 01/2026</h2>{ISSUER}{OPENING_DATE}'
            '<a href="/concursos/confirmed">Concurso publico Edital 01/2026</a></article>'
            '<p class="end-of-results">Fim dos resultados</p></main></html>').encode()
        return {ROOT: first, ROOT + '?page=2': second}

    def acquired_source(self):
        candidate = self.discover_unknown_institution()
        pages = self.listing_pages()
        acquired, _ = self.validate_pages(candidate, pages)
        # Native IDs and opening-date attributes are declared protocol bootstrap, not automatically inferred.
        acquired['definition']['config']['record_reader']['id_attribute'] = 'data-contest-id'
        acquired['definition']['config']['record_reader']['fields']['original_published_at'] = {
            'tag': 'time', 'class': 'opening-date', 'attribute': 'datetime'}
        acquired['reader_template'] = deepcopy(acquired['definition'])
        self.registry.revise(acquired, acquired['revision'], 'observed stable native article ID fixture protocol')
        self.queue.enqueue('source_validation', 'connected-merge-native-id:' + candidate, {'source_id': candidate})
        with patch('collectors.sources.fetch', side_effect=lambda url, **options: pages[url]), \
             patch('app.source_validation.fetch', side_effect=lambda url, **options: pages[url]):
            self.assertEqual(self.run_job(['source_validation']), 'succeeded')
        self.assertEqual(self.registry.get(candidate)['reader']['state'], 'enumeration_ready')
        source, _ = self.enumerate_acquired(candidate, pages)
        self.drain(['ingestion_admission'], {'admitted'})
        detail = (f'<html><main><h1>Concurso publico Edital 01/2026</h1>'
            f'<a href="{PDF}">Edital de abertura</a></main></html>').encode()
        with patch('app.ingestion_inspection.fetch', return_value=detail):
            self.drain(['ingestion_inspection'], {'awaiting_inspection_cpu'})
        self.drain(['ingestion_inspection_cpu'], {'inspection_verified'})
        self.drain(['ingestion_admission'], {'admitted'})
        self.drain(['ingestion_container'], {'container_complete', 'container_continued'})
        return candidate, source

    def ready_duplicate(self):
        candidate, source = self.acquired_source()
        body = edition_pdf([self.opening('01/2026')])
        with patch('app.ingestion_downloads.fetch', side_effect=lambda url, **options: body):
            self.drain(['ingestion_fetch'], {'succeeded'})
        self.drain(['ingestion_materialize'], {'materialized'})
        with self.repo.connection() as db:
            workspaces = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM contest_workspaces')]
            associations = [dict(row) for row in db.execute('SELECT id,workspace_id FROM contest_resources')]
        self.assertEqual(len(workspaces), 2)
        alias, = [item for item in workspaces if item['identity_state'] == 'provisional']
        canonical, = [item for item in workspaces if item['identity_state'] == 'confirmed']
        association, = [row for row in associations if row['workspace_id'] == alias['id']]
        job = self.queue.get('contest_resource:' + association['id'])
        self.assertTrue(self.queue.promote(job['job_key'], job['payload']))
        leased = self.queue.claim(['ingestion_reconcile'])
        self.assertEqual(leased['payload']['association_id'], association['id'])
        return candidate, source, body, alias, canonical, leased

    def confirm_alias_while_running(self, source, alias, canonical, leased, pinned):
        with self.repo.connection() as connection:
            if hasattr(connection, 'raw'):
                self.assertNotEqual(connection.execute('SELECT pg_backend_pid()').fetchone()[0], pinned['worker_connection_pid'])
            connection.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (leased['id'],))
        replacement = self.queue.claim(['ingestion_reconcile'])
        self.assertEqual(replacement['id'], leased['id'])
        self.assertNotEqual(replacement['lease_token'], leased['lease_token'])
        request_listing(self.repo, source['id'], source, refresh_token='2026-11-04T14:00:00+00:00')
        pages = self.listing_pages(confirmed=True)
        with patch('collectors.sources.fetch', side_effect=lambda url, **options: pages[url]):
            self.drain(['ingestion_listing'], {'ready', 'idle'})
        self.drain(['ingestion_admission'], {'admitted'})
        merger = self.queue.claim(['ingestion_merge'])
        self.assertIsNotNone(merger)
        self.assertEqual(merger['payload']['alias_id'], alias['id'])
        self.assertEqual(merger['payload']['canonical_id'], canonical['id'])
        self.assertEqual(process_job(self.repo, self.queue, merger, self.snapshot), 'merged')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT canonical_id FROM contest_workspaces WHERE id=?', (alias['id'],)).fetchone()[0], canonical['id'])
            row = db.execute('SELECT revision FROM discovery_records WHERE source_id=? AND record_key=?',
                (source['id'], alias['identity_evidence']['record_key'])).fetchone()
            self.assertEqual(row['revision'], 2)
            active = db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile' AND state IN ('queued','running')").fetchone()[0]
            self.assertEqual(active, 1)
        return replacement

    def test_account_directory_native_pdf_merge_fences_running_result_and_expired_lease(self):
        candidate, source, body, alias, canonical, leased = self.ready_duplicate()
        started, release, pinned = Event(), Event(), {}
        original_popen = subprocess.Popen
        def launch(command, **options):
            process = original_popen(command, **options)
            self.assertEqual(command[2], 'app.ingestion_supervisor')
            return HeldSupervisor(process, started, release, pinned, self.repo)
        with ThreadPoolExecutor(max_workers=1) as executor:
            with patch('app.ingestion_controlled_process.subprocess.Popen', side_effect=launch):
                future = executor.submit(process_job, self.repo, self.queue, leased, self.snapshot)
                try:
                    self.assertTrue(started.wait(20), 'Actual native CPU result did not reach its I/O barrier')
                    self.assertEqual(pinned['digest'], hashlib.sha256(body).hexdigest())
                    self.assertTrue(pinned['supervisor_result']['complete'])
                    self.assertIn('Analista de informatica', pinned['supervisor_result']['output'])
                    with self.repo.connection() as db:
                        execution = db.execute('SELECT input FROM ingestion_executions WHERE job_id=?', (leased['id'],)).fetchone()
                        self.assertEqual(json.loads(execution['input'])['document']['sha256'], pinned['digest'])
                    replacement = self.confirm_alias_while_running(source, alias, canonical, leased, pinned)
                finally:
                    release.set()
                self.assertEqual(future.result(timeout=20), 'lease_lost')
        self.assertEqual(process_job(self.repo, self.queue, replacement, self.snapshot), 'lease_lost')
        self.assertEqual(self.queue.get(leased['job_key'])['state'], 'cancelled')
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM document_page_versions').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT applied_generation FROM contest_resources WHERE workspace_id=?', (canonical['id'],)).fetchone()[0], 0)
        self.finish_canonical(source, alias, canonical)

    def finish_canonical(self, source, alias, canonical):
        recover_exit_receipts(self.repo, controlled_receipt_directory())
        self.drain(['ingestion_reconcile'], {'succeeded', 'checkpointed'})
        self.drain(['ingestion_facts'], {'facts_complete', 'facts_continued'})
        self.publish_all(self.active_sources())
        with self.repo.connection() as db:
            projected = json.loads(db.execute('SELECT payload FROM contest_workspaces WHERE id=?', (canonical['id'],)).fetchone()[0])
        self.assertEqual({item['id'] for item in catalog_items(self.repo)}, {canonical['id']}, projected.get('catalog_decision'))
        self.assertEqual({item['id'] for item in read_snapshot(self.snapshot)['items']}, {canonical['id']})
        documents = workspace_documents(self.repo, canonical['id'], include_preview=True)
        self.assertEqual({item['url'] for item in documents}, {PDF})
        with self.repo.connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM contest_resources WHERE state<>'suppressed'").fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM resource_versions').fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile' AND state IN ('queued','running')").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM ingestion_executions WHERE association_id IN (SELECT id FROM contest_resources WHERE workspace_id=?) AND state='applied'", (alias['id'],)).fetchone()[0], 0)
            self.assertEqual({row['workspace_id'] for row in db.execute('SELECT workspace_id FROM ingestion_resource_grants WHERE active=1')}, {canonical['id']})
            canonical_association = db.execute("SELECT id FROM contest_resources WHERE workspace_id=? AND state<>'suppressed'", (canonical['id'],)).fetchone()[0]
            provenance = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM resource_provenance WHERE association_id=?', (canonical_association,))]
            self.assertEqual({entry['record_key'] for entry in provenance}, {alias['identity_evidence']['record_key'], canonical['identity_evidence']['record_key']})
        self.verify_chat(canonical['id'])

    def verify_chat(self, workspace):
        other = self.repo.create_user('connected-merge-other', 'another-private-password')
        self.repo.set_profile(self.owner, 'MERGE_OWNER_PRIVATE_PROFILE')
        self.repo.set_profile(other, 'OTHER_ACCOUNT_PRIVATE_PROFILE')
        def answer(question, selected, **options):
            self.assertIn('MERGE_OWNER_PRIVATE_PROFILE', repr(selected))
            self.assertNotIn('OTHER_ACCOUNT_PRIVATE_PROFILE', repr(selected))
            official = next(item for item in selected if item['id'].startswith('workspace-'))
            self.assertTrue(any('Analista de informatica' in page['text'] for page in official['pages']))
            return {'answer': 'Resposta baseada no texto oficial armazenado', 'citations': [{'document_id': official['id'], 'page': 1}]}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), patch.object(self.main, 'answer_question', side_effect=answer):
            response = self.main.chat(self.main.ChatRequest(question='Quais cargos?', opportunity_id=workspace, include_profile=True), self.request)
        self.assertEqual(response['citations'][0]['source_url'], PDF)
        self.assertNotIn('PRIVATE_PROFILE', Path(self.snapshot).read_text())


class ConnectedMergeSqliteTest(ConnectedMergeAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class ConnectedMergePostgresTest(ConnectedMergeAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
