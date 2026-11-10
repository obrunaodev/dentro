"""Recheck current native identity before exposing stored preview text or cached chat facts."""
import json
import hashlib
import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException
import test_ingestion_native_requalification as retained
import test_ingestion_contracts as contracts
from app.ingestion_routes import RouteChanged
from app.ingestion_storage import encode
from app.ingestion_workspace_text import verify_workspace_evidence, workspace_chat_documents


class NativeChatAssertions:
    setUp = retained.NativeRequalificationAssertions.setUp
    prepare = retained.NativeRequalificationAssertions.prepare
    record = retained.NativeRequalificationAssertions.record
    run_job = retained.NativeRequalificationAssertions.run_job
    archives = retained.NativeRequalificationAssertions.archives
    fixture = retained.NativeRequalificationAssertions.fixture
    native_pipeline = retained.NativeRequalificationAssertions.native_pipeline

    def admitted(self):
        retained.menus.MenuHeadSqliteTest.test_original_pdf_proves_its_local_alias_before_any_owned_grant(self)
        with self.repo.connection() as db:
            return json.loads(db.execute('SELECT payload FROM contest_workspaces').fetchone()[0])

    def change_issuer(self):
        entry = self.registry.get(self.source)
        entry['authority_review']['verified_institution'] = 'Other approved employer'
        with self.repo.connection() as db:
            db.execute('UPDATE registry_sources SET payload=? WHERE id=?', (encode(entry), self.source))

    def cached_catalog(self, workspace):
        # A prepared snapshot deliberately retains its old fields until safe
        # reprojection; the chat reader must not treat that cache as new authority.
        item = {**workspace, 'role_status': 'confirmed', 'salary': 'STALE_CACHED_SALARY',
            'details': {**workspace['details'], 'ingestion_version': 2, 'workspace_id': workspace['id']}}
        with self.repo.connection() as db:
            db.execute("INSERT INTO opportunities VALUES (?,?,'confirmed')", (item['id'], encode(item)))
            db.execute('INSERT INTO catalog_records VALUES (?,1,?,0)', (item['id'], encode(item)))
        self.repo.save(self.owner, item['id'])
        return item

    def test_changed_issuer_removes_native_inspection_text_from_chat_reader(self):
        workspace = self.admitted()
        self.change_issuer()
        documents = workspace_chat_documents(self.repo, workspace['id'])
        self.assertEqual(documents['documents'], [])
        self.assertTrue(documents['partial'])

    def test_changed_issuer_rejects_native_workspace_identity(self):
        workspace = self.admitted()
        self.change_issuer()
        with self.assertRaises(RouteChanged):
            verify_workspace_evidence(self.repo, workspace)

    def test_actual_chat_rejects_stale_cached_facts_before_model_request(self):
        workspace = self.admitted()
        self.cached_catalog(workspace)
        self.change_issuer()
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), patch.object(self.main, 'answer_question') as model:
            with self.assertRaises(HTTPException) as failure:
                self.main.chat(self.main.ChatRequest(question='Qual salário?', opportunity_id=workspace['id']), self.request)
        self.assertEqual(failure.exception.status_code, 409)
        model.assert_not_called()

    def test_valid_native_preliminary_chat_keeps_unconfirmed_labels(self):
        workspace = self.admitted()
        self.repo.set_region_preferences(self.owner, {'scopes': ['federal'], 'branches': ['executive'],
            'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}], 'search_terms': ['concurso público'], 'role_terms': ['Tecnologia da Informação']})
        def answer(question, selected, **options):
            self.assertTrue(any('Diretora-Geral' in page['text'] for document in selected for page in document['pages']))
            self.assertEqual(options['contest_facts']['role_status'], 'unconfirmed')
            return {'answer': 'Only verified native text.', 'citations': []}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), patch.object(self.main, 'answer_question', side_effect=answer):
            result = self.main.chat(self.main.ChatRequest(question='Qual é o edital?', workspace_id=workspace['id']), self.request)
        self.assertIn('em verificação', result['context_notice'])

    def test_replay_completes_after_final_evidence_check_discards_direct_workspace_reply(self):
        workspace = self.admitted()
        self.repo.set_region_preferences(self.owner, {'scopes': ['federal'], 'branches': ['executive'],
            'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}], 'search_terms': ['concurso público'], 'role_terms': ['Tecnologia da Informação']})
        from app import ingestion_workspace_text
        original = ingestion_workspace_text.workspace_documents_current
        def evidence_then_replay(repo, workspace_id, documents):
            result = original(repo, workspace_id, documents)
            # A full replay may start and complete between this evidence check and the final guard.
            with repo.connection() as db:
                db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
            return result
        def answer(question, selected, **options):
            return {'answer': 'A stale answer.', 'citations': []}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), \
                patch.object(self.main, 'answer_question', side_effect=answer), \
                patch.object(ingestion_workspace_text, 'workspace_documents_current', side_effect=evidence_then_replay):
            with self.assertRaises(HTTPException) as failure:
                self.main.chat(self.main.ChatRequest(question='Qual é o edital?', workspace_id=workspace['id']), self.request)
        self.assertEqual(failure.exception.status_code, 409)

    def test_catalog_fact_change_during_model_request_discards_cached_response(self):
        workspace = self.admitted()
        item = self.cached_catalog(workspace)
        def answer(question, selected, **options):
            changed = {**item, 'salary': 'UPDATED_SALARY'}
            with self.repo.connection() as db:
                db.execute('UPDATE catalog_records SET payload=? WHERE opportunity_id=?', (encode(changed), item['id']))
            return {'answer': 'Stale answer must not be returned.', 'citations': []}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1', 'DENTRO_INCREMENTAL_CATALOG': '1'}), patch.object(self.main, 'answer_question', side_effect=answer):
            with self.assertRaises(HTTPException) as failure:
                self.main.chat(self.main.ChatRequest(question='Qual salário?', opportunity_id=workspace['id']), self.request)
        self.assertEqual(failure.exception.status_code, 409)

    def test_changed_issuer_during_model_request_discards_cached_response(self):
        workspace = self.admitted()
        self.cached_catalog(workspace)
        def answer(question, selected, **options):
            self.change_issuer()
            return {'answer': 'Stale answer must not be returned.', 'citations': []}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), patch.object(self.main, 'answer_question', side_effect=answer):
            with self.assertRaises(HTTPException) as failure:
                self.main.chat(self.main.ChatRequest(question='Qual salário?', opportunity_id=workspace['id']), self.request)
        self.assertEqual(failure.exception.status_code, 409)

    def test_stored_verified_state_does_not_replace_native_identity_replay(self):
        workspace = self.admitted()
        with self.repo.connection() as db:
            row = db.execute("SELECT source_id,record_key,record_revision,payload FROM ingestion_inspection_evidence WHERE state='verified'").fetchone()
            stale = json.loads(row['payload'])
            stale['lead_pdf']['identity']['issuer']['name'] = 'Wrong stored employer'
            db.execute('UPDATE ingestion_inspection_evidence SET payload=? WHERE source_id=? AND record_key=? AND record_revision=?',
                (encode(stale), row['source_id'], row['record_key'], row['record_revision']))
        self.assertEqual(workspace_chat_documents(self.repo, workspace['id'])['documents'], [])
        with self.assertRaises(RouteChanged):
            verify_workspace_evidence(self.repo, workspace)


    def test_new_same_url_bytes_hide_old_native_preview_before_handoff(self):
        import time
        from app.ingestion_fetch import request_fetch
        from test_ingestion_gazette import edition_pdf
        workspace = self.admitted()
        with self.repo.connection() as db:
            grant = dict(db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone())
        request_fetch(self.repo, grant['resource_key'], self.source, int(time.time()) + 5, force=True)
        newer = edition_pdf([['EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A OUTRA INSTITUICAO, torna publica a realizacao de concurso publico.', 'Different official bytes.']])
        with patch('app.ingestion_downloads.fetch', return_value=newer):
            self.assertEqual(self.run_job(['ingestion_fetch']), 'succeeded')
        self.assertEqual(workspace_chat_documents(self.repo, workspace['id'])['documents'], [])
        with self.assertRaises(RouteChanged):
            verify_workspace_evidence(self.repo, workspace)

    def test_revoked_owned_file_does_not_leak_through_native_inspection_preview(self):
        workspace = self.admitted()
        with self.repo.connection() as db:
            db.execute('UPDATE ingestion_resource_grants SET active=0')
        self.assertEqual(workspace_chat_documents(self.repo, workspace['id'])['documents'], [])
        with self.assertRaises(RouteChanged):
            verify_workspace_evidence(self.repo, workspace)


    def test_independent_current_grant_cannot_lend_its_new_bytes_to_old_native_preview(self):
        import re
        import time
        from app.ingestion_fetch import request_fetch
        from app.ingestion_permissions import _current_grant
        from test_ingestion_gazette import edition_pdf
        workspace = self.admitted()
        artifact, pages = self.archives()
        with self.repo.connection() as db:
            old = dict(db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1').fetchone())
            record = json.loads(db.execute('SELECT payload FROM discovery_records WHERE source_id=? AND record_key=?',
                (self.source, old['record_key'])).fetchone()[0])
        newer = edition_pdf([['EDITAL N. 2, DE 04 DE SETEMBRO DE 2024',
            'A CEFET-MG, torna publica a realizacao de concurso publico.', 'Independent current publication.']])
        request_fetch(self.repo, old['resource_key'], self.source, int(time.time()) + 5, force=True)
        with patch('app.ingestion_downloads.fetch', return_value=newer):
            self.assertEqual(self.run_job(['ingestion_fetch']), 'succeeded')
        root = pages[artifact['requests'][0]['requested_url']]
        native_id = record['field_evidence']['menu_row']['native_id']
        leaf = re.search(rb'<li\b[^>]*\bid="' + re.escape(native_id.encode()) + rb'"[^>]*>.*?</li>', bytes(root), re.S)
        self.assertIsNotNone(leaf)
        alternative = record['url'].rstrip('/') + '-independent/'
        copied = leaf[0].replace(native_id.encode(), (native_id + '-independent').encode()).replace(record['url'].encode(), alternative.encode())
        changed_root = bytes(root[:leaf.end()]) + copied + bytes(root[leaf.end():])
        wrapped = retained.canary._ResponseBody(changed_root, {**root.http_evidence, 'sha256': hashlib.sha256(changed_root).hexdigest()})
        retained.menus.MenuHeadSqliteTest.refresh(self, wrapped)
        with self.repo.connection() as db:
            candidates = [dict(row) for row in db.execute('SELECT * FROM discovery_records WHERE source_id=?', (self.source,))]
            selected = next(item for item in candidates if json.loads(item['payload'])['url'] == alternative)
            task = dict(db.execute('SELECT * FROM worker_jobs WHERE job_key=?',
                ('admission:' + self.source + ':' + selected['record_key'],)).fetchone())
        self.assertTrue(self.queue.promote(task['job_key'], json.loads(task['payload'])))
        self.assertEqual(self.run_job(['ingestion_admission']), 'waiting_inspection')
        pdf_url = json.loads(old['payload'])['url']
        def network(url, **options):
            if url == alternative:
                return pages[record['url']]
            self.assertEqual(url, pdf_url)
            return newer
        with patch('app.ingestion_lead_inspection.fetch', side_effect=network):
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'awaiting_lead_pdf')
            self.assertEqual(self.run_job(['ingestion_inspection']), 'awaiting_inspection_cpu')
            self.assertEqual(self.run_job(['ingestion_inspection_cpu']), 'inspection_verified')
        self.assertEqual(self.run_job(['ingestion_admission']), 'admitted')
        with self.repo.connection() as db:
            grants = [dict(row) for row in db.execute('SELECT * FROM ingestion_resource_grants WHERE active=1')]
            self.assertEqual(sum(_current_grant(db, row, {'ownership': 'container'}) for row in grants), 1)
        current = workspace_chat_documents(self.repo, workspace['id'])
        inspected = [item for item in current['documents'] if item['id'].startswith('inspection-')]
        self.assertEqual(len(inspected), 1)
        self.assertIn('Independent current publication', inspected[0]['pages'][0]['text'])


    def test_workspace_writer_can_change_issuer_before_waiting_chat_locks_it(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from threading import Event, current_thread
        if not hasattr(self.repo, 'database_url'):
            self.skipTest('Workspace/issuer row-lock ordering requires PostgreSQL')
        workspace = self.admitted()
        entry = self.registry.get(self.source)
        entry['institution_id'] = 'chat-lock-organization'
        original = self.repo.connection
        with original() as db:
            db.execute('INSERT INTO ingestion_organizations VALUES (?,?)', (entry['institution_id'], encode({'name': 'CEFET-MG'})))
            db.execute('UPDATE registry_sources SET payload=? WHERE id=?', (encode(entry), self.source))
        reached = Event()
        class LockConnection:
            def __init__(self, db):
                self.db = db
            def __getattr__(self, name):
                return getattr(self.db, name)
            def execute(self, query, parameters=()):
                if current_thread().name.startswith('chat-lock') and query == 'SELECT * FROM contest_workspaces WHERE id=? FOR UPDATE':
                    reached.set()
                return self.db.execute(query, parameters)
        @contextmanager
        def connections():
            with original() as db:
                yield LockConnection(db)
        with patch.object(self.repo, 'connection', connections), ThreadPoolExecutor(thread_name_prefix='chat-lock') as pool:
            with original() as writer:
                writer.execute('SELECT id FROM contest_workspaces WHERE id=? FOR UPDATE', (workspace['id'],)).fetchone()
                reader = pool.submit(verify_workspace_evidence, self.repo, workspace)
                self.assertTrue(reached.wait(10), 'Chat never reached the actual canonical workspace lock')
                writer.execute("SET LOCAL lock_timeout='1000ms'")
                writer.execute('UPDATE ingestion_organizations SET payload=? WHERE id=?',
                    (encode({'name': 'Changed employer'}), entry['institution_id']))
            with self.assertRaises(RouteChanged):
                reader.result(timeout=10)



class NativeChatSqliteTest(NativeChatAssertions, unittest.TestCase):
    repository = staticmethod(retained.NativeRequalificationSqliteTest.repository)


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class NativeChatPostgresTest(NativeChatAssertions, unittest.TestCase):
    repository = contracts.IngestionPostgresTest.repository

    def test_replay_after_evidence_check_cannot_race_final_direct_workspace_reply(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from app import ingestion_workspace_text
        workspace = self.admitted()
        self.repo.set_region_preferences(self.owner, {'scopes': ['federal'], 'branches': ['executive'],
            'states': [{'code': 'AA', 'name': 'Fixture state', 'cities': []}], 'search_terms': ['concurso público'], 'role_terms': ['Tecnologia da Informação']})
        original = ingestion_workspace_text.workspace_documents_current
        checked, resumed = Event(), Event()
        def documents(repo, workspace_id, official):
            value = original(repo, workspace_id, official)
            checked.set()
            self.assertTrue(resumed.wait(10), 'Replay test writer did not resume chat')
            return value
        def answer(question, selected, **options):
            return {'answer': 'A stale answer.', 'citations': []}
        with patch.dict('os.environ', {'DENTRO_AGENT_ENABLED': '1'}), \
                patch.object(self.main, 'answer_question', side_effect=answer), \
                patch.object(ingestion_workspace_text, 'workspace_documents_current', side_effect=documents), \
                ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(self.main.chat, self.main.ChatRequest(question='Qual é o edital?', workspace_id=workspace['id']), self.request)
            self.assertTrue(checked.wait(20), 'Chat did not finish its document check')
            try:
                with self.repo.connection() as db:
                    db.execute("SET LOCAL lock_timeout='2s'")
                    db.execute('UPDATE ingestion_hierarchy_publication_state SET revision=revision+1 WHERE id=1')
            finally:
                resumed.set()
            with self.assertRaises(HTTPException) as failure:
                future.result(timeout=10)
        self.assertEqual(failure.exception.status_code, 409)
