"""Synthetic release-chain fixtures; these results do not certify live source coverage."""
from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
from postgres_fixtures import PostgreSQLFixture as LocalRepository
import json
import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from app.catalog_projection import catalog_items, dispatch_catalog
from app.collection import configured_targets
from app.ingestion_dispatch import dispatch_source
from app.ingestion_projection import dispatch_workspace_projections
from app.ingestion_registry import validate_reader_result
from app.ingestion_routes import set_route
from app.ingestion_storage import transaction
from app.job_queue import JobQueue
from app.regions import IBGEDirectory
from app.snapshot import read_snapshot
from app.worker import process_job
from app.workspace_views import preliminary_workspaces, workspace_documents
from starlette.requests import Request
from test_ingestion_admission import AdmissionAssertions
import test_ingestion_contracts as contracts
from test_ingestion_gazette import edition_pdf


class FrozenClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromisoformat('2026-11-04T12:00:00-03:00').astimezone(tz)


class IntegratedReleaseAssertions:
    prepare = AdmissionAssertions.prepare
    record = AdmissionAssertions.record

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.repo = self.repository(Path(self.folder.name) / 'release.db')
        self.queue = JobQueue(self.repo)
        self.snapshot = str(Path(self.folder.name) / 'catalog.json')
        environment = patch.dict('os.environ', {'DENTRO_DATA_DIR': self.folder.name,
            'DENTRO_AGENT_ENABLED': '0', 'DENTRO_PROGRESSIVE_EXTRACTION': '0',
            'DENTRO_INCREMENTAL_CATALOG': '1','DENTRO_PAGE_VALIDATION_MODE':'legacy'})
        environment.start()
        self.addCleanup(environment.stop)
        clock = patch('app.ingestion_projection.datetime', FrozenClock)
        clock.start()
        self.addCleanup(clock.stop)
        set_route(self.repo, 'shared-resources', 'v2', 0, {'reason': 'isolated release fixture'})
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated release fixture'})
        self.prepare()
        self.owner = self.repo.create_user('release-owner', 'private-test-password')
        token = self.repo.login('release-owner', 'private-test-password')
        self.request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        from app import main
        self.main = main
        cache = Path(self.folder.name) / 'ibge'
        cache.mkdir()
        (cache / 'states.json').write_text(json.dumps({'fetched_at': time.time(),
            'items': [{'id': 11, 'sigla': 'AA', 'nome': 'Fixture state'}]}))
        for name, value in [('REPO', self.repo), ('REGION_DIRECTORY', IBGEDirectory(cache)),
                            ('SNAPSHOT_PATH', self.snapshot)]:
            replacement = patch.object(main, name, value)
            replacement.start()
            self.addCleanup(replacement.stop)

    def run_job(self, kinds):
        job = self.queue.claim(kinds)
        self.assertIsNotNone(job, kinds)
        outcome = process_job(self.repo, self.queue, job, self.snapshot)
        if outcome in ('retry', 'dead'):
            self.fail(self.queue.get(job['job_key'])['last_error'])
        return outcome

    def select(self, owner=None, state_code='AA', state_name='Fixture state'):
        if owner is None:
            saved = self.main.update_region_preferences(self.main.RegionPreferences(
                scopes=['state'], branches=['executive'], states=[{'code': state_code, 'cities': []}]), self.request)
            self.assertEqual(saved['states'], [{'code': state_code, 'name': state_name, 'cities': []}])
        else:
            from app.research_workflow import request_research
            self.repo.set_region_preferences(owner, self.repo.get_region_preferences(self.owner))
            request_research(self.repo, owner, force=True)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        sources = configured_targets(self.repo, self.owner if owner is None else owner)
        self.assertEqual(len(sources), 1)
        source, = sources
        if owner is None:
            set_route(self.repo, 'source:' + source['id'], 'v2', 0, {'reason': 'isolated selected fixture'})
        return source

    def enumerate(self, source, records, token=None):
        dispatch_source(self.repo, source['id'], source, token)
        body = json.dumps({'items': records, 'end': True}).encode()
        with patch('collectors.sources.fetch', return_value=body):
            while (job := self.queue.claim(['ingestion_listing'])) is not None:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'idle')
        while (job := self.queue.claim(['ingestion_admission'])) is not None:
            self.assertIn(process_job(self.repo, self.queue, job, self.snapshot), ('admitted', 'exclude', 'directory_approved', 'directory_pending'))

    def process_pdfs(self, documents, expire_first=False):
        for _ in range(64):
            refresh = self.queue.claim(['ingestion_resource_refresh'])
            if refresh is None:
                break
            self.assertIn(process_job(self.repo, self.queue, refresh, self.snapshot),
                          ('continued', 'resource_refresh_scheduled'))
        else:
            self.fail('Fixture exceeded source refresh turns')
        def fetch(url, **options):
            self.assertIn(url, documents)
            self.assertIn(url, options['permission']['exact'])
            return documents[url]
        with patch('app.ingestion_downloads.fetch', side_effect=fetch):
            while (job := self.queue.claim(['ingestion_fetch'])) is not None:
                self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'succeeded')
        for kinds in (['ingestion_materialize'], ['ingestion_reconcile'], ['ingestion_facts']):
            if expire_first and kinds == ['ingestion_reconcile']:
                old = self.queue.claim(kinds)
                self.assertIsNotNone(old)
                with self.repo.connection() as db:
                    db.execute('UPDATE worker_jobs SET lease_until=0 WHERE id=?', (old['id'],))
                replacement = self.queue.claim(kinds)
                self.assertNotEqual(old['lease_token'], replacement['lease_token'])
                self.assertEqual(process_job(self.repo, self.queue, old, self.snapshot), 'lease_lost')
                self.assertNotIn(process_job(self.repo, self.queue, replacement, self.snapshot),
                                 ('retry', 'dead', 'superseded'))
            for _ in range(64):
                job = self.queue.claim(kinds)
                if job is None:
                    break
                outcome = process_job(self.repo, self.queue, job, self.snapshot)
                self.assertNotIn(outcome, ('retry', 'dead', 'superseded'), self.queue.get(job['job_key']))
            else:
                self.fail('Fixture exceeded bounded processing turns: ' + repr(kinds))

    def publish(self, source):
        dispatch_workspace_projections(self.repo, {source['id']})
        while (job := self.queue.claim(['ingestion_project'])) is not None:
            self.assertEqual(process_job(self.repo, self.queue, job, self.snapshot), 'workspace_projected')
        dispatch_catalog(self.repo, self.snapshot, int(time.time()) + 60)
        self.assertEqual(self.run_job(['catalog_publish']), 'succeeded')

    def test_account_institution_acquires_organizer_and_only_its_owned_pdf(self):
        from app.ingestion_authority import authority_current
        from app.ingestion_listing import request_listing
        from app.research_workflow import request_research
        entry = self.registry.get(self.source)
        entry['definition']['config']['document'] = {'html_tag': 'main'}
        self.registry.revise(entry, entry['revision'], 'synthetic container reader')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        source = self.select()
        self.enumerate(source, [self.record()])
        target = 'https://organizer.example.org/concursos/one'
        institution = ('<html><main><h1>Concurso publico Edital 01/2026</h1>'
                       f'<a href="{target}">Banca organizadora</a></main></html>').encode()
        with patch('app.ingestion_inspection.fetch', return_value=institution):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
        for kind, outcome in (('ingestion_inspection_cpu', 'inspection_verified'),
                              ('ingestion_admission', 'admitted'), ('ingestion_container', 'container_complete')):
            self.assertEqual(self.run_job([kind]), outcome)
        bank = (b'<html><nav><a href="/other.pdf">Outro concurso</a></nav>'
                b'<main><h1>Concurso publico Edital 01/2026</h1>'
                b'<a href="https://files.example.org/banca.pdf">Edital de abertura</a></main></html>')
        with patch('app.ingestion_organizer_acquisition.fetch', return_value=bank):
            self.assertEqual(self.run_job(['ingestion_organizer_acquire']), 'organizer_reader_ready')
        with self.repo.connection() as db:
            row = db.execute("SELECT id FROM registry_sources WHERE " + self.repo._json_field(db, 'payload', 'kind') + "=?", ('organizer',)).fetchone()
            organizer_id = row['id']
        self.assertTrue(authority_current(self.repo, organizer_id))
        request_research(self.repo, self.owner, force=True)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        selections = configured_targets(self.repo, self.owner)
        self.assertEqual(len(selections), 2)
        organizer, = [item for item in selections if item['registry_id'] == organizer_id]
        set_route(self.repo, 'source:' + organizer['id'], 'v2', 0, {'reason': 'isolated acquired reader cohort'})
        request_listing(self.repo, organizer['id'], organizer)
        with patch('collectors.sources.fetch', return_value=bank):
            self.assertEqual(self.run_job(['ingestion_listing']), 'idle')
        for kind in ('ingestion_admission', 'ingestion_inspection', 'ingestion_inspection_cpu',
                     'ingestion_admission', 'ingestion_container'):
            self.assertNotIn(self.run_job([kind]), ('retry', 'dead', 'superseded'))
        self.process_pdfs({'https://files.example.org/banca.pdf': edition_pdf([[
            'Concurso publico. Instituto de Pesquisa. Edital 01/2026.', 'Quadro de cargos e vagas.',
            'Cargo: Analista de informatica', 'Regime estatutario.', 'Local de trabalho: AA.',
            'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])})
        with self.repo.connection() as db:
            workspace = json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 1)
        self.publish({'id': workspace['identity_evidence']['source_id']})
        self.assertEqual(len(catalog_items(self.repo)), 1)
        self.assertEqual([item['url'] for item in workspace_documents(self.repo, workspace['id'])],
                         ['https://files.example.org/banca.pdf'])

    def test_renamed_hosts_institution_state_and_notice_follow_the_same_pipeline(self):
        from app.ingestion_authority import publisher_scope
        entry = self.registry.get(self.source)
        entry['url'] = 'https://portal-renamed.example.net/concursos'
        entry['geography']['state'] = 'ZZ'
        entry['definition'].update(url=entry['url'], path_prefix='/concursos')
        entry['definition']['geography']['state'] = 'ZZ'
        entry['authority_review'].update(verified_namespace=entry['url'], evidence_url=entry['url'],
            verified_institution='Fundacao Aurora', verified_scope=publisher_scope(entry))
        self.registry.revise(entry, entry['revision'], 'renamed synthetic release fixture')
        with transaction(self.repo) as db:
            db.execute("UPDATE registry_territories SET state=?,payload=? WHERE kind='state'",
                       ('ZZ', json.dumps({'id': 11, 'sigla': 'ZZ', 'nome': 'Territorio Sintetico'})))
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        cache = Path(self.folder.name) / 'ibge' / 'states.json'
        cache.write_text(json.dumps({'fetched_at': time.time(),
            'items': [{'id': 11, 'sigla': 'ZZ', 'nome': 'Territorio Sintetico'}]}))
        source = self.select(state_code='ZZ', state_name='Territorio Sintetico')
        url = 'https://docs-renamed.example.net/09315.pdf'
        records = [self.record('renamed', '47/2026', institution='Fundacao Aurora',
            url=entry['url'] + '/edicao/47', document_url=url)]
        self.enumerate(source, records)
        self.process_pdfs({url: edition_pdf([['Concurso publico. Fundacao Aurora. Edital 47/2026.',
            'Quadro de cargos e vagas.', 'Cargo: Analista de informatica', 'Regime estatutario.',
            'Local de trabalho: ZZ.',
            'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])})
        self.publish(source)
        item, = catalog_items(self.repo)
        self.assertEqual(item['institution'], 'Fundacao Aurora')
        self.assertEqual(item['details']['notice_id'], '47/2026')
        self.assertEqual(item['details']['geography']['state'], 'ZZ')
        self.assertEqual([document['url'] for document in workspace_documents(self.repo, item['id'])], [url])
        self.assertNotIn('publisher.example.org', Path(self.snapshot).read_text())
        self.assertNotIn('Instituto de Pesquisa', Path(self.snapshot).read_text())

    def test_authorization_and_publisher_wait_keep_unknown_roles_and_retries_explicit(self):
        entry = self.registry.get(self.source)
        entry['definition']['role'] = 'authorization'
        self.registry.revise(entry, entry['revision'], 'synthetic authorization feed')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        source = self.select()
        records = [self.record('authorization', title='Portaria 9/2026. Fica autorizado concurso publico para provimento de cargos.',
            original_published_at=None)]
        self.enumerate(source, records)
        self.publish(source)
        item, = catalog_items(self.repo)
        self.assertEqual(item['status'], 'authorized')
        self.assertEqual(item['role_status'], 'unconfirmed')
        self.assertEqual(item['lifecycle']['roles'], [])
        with self.repo.connection() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 0)
            db.execute('INSERT INTO ingestion_http_hosts(host,blocked_until) VALUES (?,?)',
                       ('publisher.example.org', time.time() + 120))
        dispatch_source(self.repo, source['id'], source, '2026-11-04T12:03:00+00:00')
        with patch('collectors.deadline_fetch._fetch', side_effect=AssertionError('Publisher cooldown must prevent HTTP')):
            self.assertEqual(self.run_job(['ingestion_listing']), 'waiting_publisher')
        with self.repo.connection() as db:
            waiting = db.execute("SELECT state,attempts,last_error FROM worker_jobs WHERE kind='ingestion_listing' AND state='queued'").fetchall()
            self.assertEqual(len(waiting), 1)
            self.assertEqual((waiting[0]['state'], waiting[0]['attempts']), ('queued', 0))
            self.assertIn('Publisher request waiting', waiting[0]['last_error'])
        self.assertEqual([row['id'] for row in read_snapshot(self.snapshot)['items']], [item['id']])

    def test_refresh_reversion_and_expired_worker_keep_one_current_association(self):
        source = self.select()
        url = 'https://files.example.org/one.pdf'
        records = [self.record(document_url=url)]
        def document(title):
            return edition_pdf([['Concurso publico. Instituto de Pesquisa. Edital 01/2026.',
                'Quadro de cargos e vagas.', 'Cargo: ' + title,
                'Regime estatutario.', 'Local de trabalho: AA.',
                'As inscricoes para todos os cargos serao realizadas no periodo de 02/11/2026 a 20/11/2026.']])
        original = document('Analista de informatica')
        amended = document('Analista de tecnologia da informacao')
        self.enumerate(source, records)
        self.process_pdfs({url: original}, expire_first=True)
        self.publish(source)
        identity = catalog_items(self.repo)[0]['id']
        for minute, body in ((1, amended), (2, original)):
            self.enumerate(source, records, token=f'2026-11-04T12:0{minute}:00+00:00')
            self.process_pdfs({url: body})
            self.publish(source)
            self.assertEqual(catalog_items(self.repo)[0]['id'], identity)
            with self.repo.connection() as db:
                association = db.execute('SELECT desired_generation,applied_generation FROM contest_resources').fetchall()
                self.assertEqual([(row['desired_generation'], row['applied_generation']) for row in association],
                                 [(minute + 1, minute + 1)])
                self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 1)
        with self.repo.connection() as db:
            versions = [json.loads(row['payload'])['sha256'] for row in db.execute('SELECT payload FROM resource_versions ORDER BY revision').fetchall()]
            self.assertEqual(len(versions), 3)
            self.assertEqual(versions[0], versions[2])
            self.assertNotEqual(versions[0], versions[1])
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile' AND state IN ('queued','running')").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM worker_jobs WHERE kind='ingestion_reconcile'").fetchone()[0], 1)
        self.assertEqual(catalog_items(self.repo)[0]['lifecycle']['roles'][0]['title'], 'Analista de informatica')

    def test_account_scope_discovers_institutions_and_keeps_missing_readers_visible(self):
        from app.ingestion_authority import authority_current
        from app.research_workflow import research_status, request_research
        entry = self.registry.get(self.source)
        entry['definition']['config'] = {'items_path': 'items', 'authority_directory': True,
            'record_mapping': {'id_path': 'id', 'kind': 'unresolved', 'end_path': 'end'},
            'fields': {name: name for name in ('title', 'url', 'institution', 'institution_id',
                'jurisdiction', 'branch', 'state', 'municipality_id', 'publisher_role')}}
        self.registry.revise(entry, entry['revision'], 'synthetic official institution directory')
        with transaction(self.repo) as db:
            validate_reader_result(db, self.registry.get(self.source),
                {'status': 'sample_validated', 'enumeration_verified': True})
        source = self.select()
        base = {'jurisdiction': 'state', 'branch': 'executive', 'state': 'AA',
                'municipality_id': None, 'publisher_role': 'institution'}
        records = [{**base, 'id': 'missing', 'title': 'Institution without a website',
                    'institution': 'Institution without a website', 'institution_id': 'native-missing', 'url': None},
                   {**base, 'id': 'new', 'title': 'Instituto Novo', 'institution': 'Instituto Novo',
                    'institution_id': 'native-new', 'url': 'https://new-institution.example.org/'}]
        with patch('urllib.request.urlopen', side_effect=AssertionError('No network/model outside the listing transport')):
            self.enumerate(source, records)
        with self.repo.connection() as db:
            decisions = [json.loads(row['payload']) for row in db.execute('SELECT payload FROM ingestion_directory_decisions').fetchall()]
            self.assertCountEqual([item['state'] for item in decisions], ['pending', 'approved'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_workspaces').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_resource_grants').fetchone()[0], 0)
        institution_id = next(item['candidate_id'] for item in decisions if item['state'] == 'approved')
        self.assertTrue(authority_current(self.repo, institution_id))
        self.assertEqual(self.registry.get(institution_id)['reader']['state'], 'unconfigured')
        request_research(self.repo, self.owner, force=True)
        self.assertEqual(self.run_job(['research']), 'succeeded')
        status = research_status(self.repo, self.owner)
        self.assertEqual(status['unreadable_sources'], 1)
        self.assertEqual(status['source_count'], 1)
        self.assertIsNone(self.queue.claim(['ingestion_fetch']))

    def test_account_selection_to_stored_pdf_catalog_and_private_chat(self):
        source = self.select()
        first_selection = self.repo.get_region_preferences(self.owner)
        other = self.repo.create_user('release-other', 'other-private-password')
        self.assertEqual(self.select(other)['id'], source['id'])
        self.assertEqual(self.repo.get_region_preferences(self.owner), first_selection)
        records, documents = [], {}
        schedules = {
            'open': ('01/2026', '02/11/2026', '20/11/2026'),
            'upcoming': ('02/2026', '10/11/2026', '20/11/2026'),
            'closed': ('03/2026', '02/09/2026', '20/09/2026'),
            'unknown': ('04/2026', '02/11/2026', '20/11/2026'),
            'finalized': ('05/2026', '02/11/2026', '20/11/2026'),
        }
        for name, (notice, opening, closing) in schedules.items():
            url = f'https://files.example.org/{name}.pdf'
            records.append(self.record(name, notice, document_url=url))
            lines = [f'Concurso publico. Instituto de Pesquisa. Edital {notice}.',
                'Quadro de cargos e vagas.', 'Cargo: Analista de informatica' if name != 'unknown' else 'Cargos e requisitos serao divulgados em anexo.',
                'Regime estatutario.', 'Local de trabalho: AA.',
                f'As inscricoes para todos os cargos serao realizadas no periodo de {opening} a {closing}.']
            if name == 'finalized':
                lines = [f'Homologo o resultado final do concurso publico regido pelo Edital {notice}.']
            documents[url] = edition_pdf([lines])
        records.append(self.record('unrelated', title='Processo seletivo simplificado para contratacao temporaria'))
        self.enumerate(source, records)
        self.process_pdfs(documents)
        self.publish(source)
        with self.repo.connection() as db:
            workspaces = {json.loads(row['payload'])['notice_id']: json.loads(row['payload'])
                for row in db.execute('SELECT payload FROM contest_workspaces').fetchall()}
            self.assertEqual(len(workspaces), 5)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM contest_resources').fetchone()[0], 5)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ingestion_page_facts').fetchone()[0], 5)
            self.assertEqual(db.execute("SELECT outcome FROM discovery_records WHERE payload LIKE ?", ('%Processo seletivo%',)).fetchone()[0], 'temporary_selection')
        self.assertEqual(workspaces['1/2026']['catalog_decision']['stage'], 'registration_open')
        self.assertEqual(workspaces['2/2026']['catalog_decision']['inclusion'], 'active')
        self.assertEqual(workspaces['3/2026']['catalog_decision']['stage'], 'registration_closed', workspaces['3/2026'])
        self.assertEqual(workspaces['4/2026']['catalog_decision']['inclusion'], 'preliminary')
        self.assertEqual(workspaces['5/2026']['catalog_decision']['stage'], 'finalized')
        expected = {workspaces[key]['id'] for key in ('1/2026', '2/2026')}
        self.assertEqual({item['id'] for item in catalog_items(self.repo)}, expected)
        self.assertEqual({item['id'] for item in read_snapshot(self.snapshot)['items']}, expected)
        preliminary = preliminary_workspaces(self.repo, first_selection)['items']
        self.assertEqual({item['id'] for item in preliminary}, {workspaces['4/2026']['id']})
        open_id = workspaces['1/2026']['id']
        inventory = workspace_documents(self.repo, open_id, include_preview=True)
        self.assertEqual([item['url'] for item in inventory], ['https://files.example.org/open.pdf'])
        with self.assertRaises(self.main.HTTPException) as unavailable:
            self.main.chat(self.main.ChatRequest(question='Quais cargos?', opportunity_id=open_id), self.request)
        self.assertEqual(unavailable.exception.status_code, 503)
        self.repo.set_profile(self.owner, 'ONLY_OWNER_PRIVATE_PROFILE')
        self.repo.set_profile(other, 'OTHER_ACCOUNT_PRIVATE_PROFILE')
        def answer(question, selected, **options):
            self.assertTrue(any('Analista de informatica' in page['text'] for item in selected for page in item['pages']))
            self.assertIn('ONLY_OWNER_PRIVATE_PROFILE', repr(selected))
            self.assertNotIn('OTHER_ACCOUNT_PRIVATE_PROFILE', repr(selected))
            self.assertNotIn('closed.pdf', repr(selected))
            document = next(item for item in selected if item['id'].startswith('workspace-'))
            return {'answer': 'Fixture response from stored evidence', 'citations': [{'document_id': document['id'], 'page': 1}]}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), patch.object(self.main, 'answer_question', side_effect=answer):
            reply = self.main.chat(self.main.ChatRequest(question='Quais cargos de TI?', opportunity_id=open_id,
                include_profile=True), self.request)
        self.assertEqual(reply['citations'][0]['source_url'], 'https://files.example.org/open.pdf')
        self.assertNotIn('ONLY_OWNER_PRIVATE_PROFILE', Path(self.snapshot).read_text())
        self.assertNotIn('OTHER_ACCOUNT_PRIVATE_PROFILE', Path(self.snapshot).read_text())
        with self.repo.connection() as db:
            before = {table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0]
                for table in ('contest_resources', 'resource_versions', 'ingestion_page_facts', 'processing_turns')}
        self.enumerate(source, records, token='2026-11-04T12:01:00+00:00')
        self.process_pdfs(documents)
        with self.repo.connection() as db:
            self.assertEqual({table: db.execute('SELECT COUNT(*) FROM ' + table).fetchone()[0] for table in before}, before)
            duplicates = db.execute("SELECT job_key,COUNT(*) FROM worker_jobs WHERE state IN ('queued','running') GROUP BY job_key HAVING COUNT(*)>1").fetchall()
            self.assertEqual(duplicates, [])


class IntegratedReleaseSqliteTest(IntegratedReleaseAssertions, unittest.TestCase):
    repository = staticmethod(lambda path: LocalRepository(str(path)))


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class IntegratedReleasePostgresTest(IntegratedReleaseAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository
