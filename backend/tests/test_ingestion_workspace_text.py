from postgres_fixtures import bootstrap_test_runtime
bootstrap_test_runtime()
import json
import os
import tempfile
import unittest
from unittest.mock import patch

from app.ingestion_downloads import download_owned_resource
from app.ingestion_extraction import reconcile_pdf
from app.ingestion_resource_handoffs import materialize_resource
from app.ingestion_routes import RouteChanged
from app.ingestion_workspace_text import owned_text_batch
from app.source_registry import SourceRegistry
from test_ingestion_downloads import DownloadsAssertions
from test_ingestion_gazette import edition_pdf
import test_ingestion_contracts as contracts


class OwnedTextAssertions:
    prepare = DownloadsAssertions.prepare
    record = DownloadsAssertions.record
    retain = DownloadsAssertions.retain
    job = DownloadsAssertions.job
    workspace = DownloadsAssertions.workspace
    pending = DownloadsAssertions.pending

    def test_accepted_pdf_pages_are_scoped_and_recheck_authority(self):
        from app.workspace_processing import processing_status
        from app.workspace_views import workspace_documents
        _, job = self.pending()
        body = edition_pdf([['Concurso publico para cargos de tecnologia da informacao e desenvolvimento.',
                             'Edital de abertura com remuneracao de 12345 e requisitos especificos.']])
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            association = db.execute('SELECT id,workspace_id FROM contest_resources').fetchone()
        content = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        self.assertTrue(content['document_complete'])
        self.assertIn('12345', content['pages'][0]['text'])
        self.assertIsNone(content['next_after'])
        inventory = workspace_documents(self.repo, association['workspace_id'], include_preview=True)
        self.assertEqual(inventory[0]['extraction_status'], 'extracted')
        self.assertEqual(inventory[0]['triage_status'], 'inspected')
        self.assertIn('12345', inventory[0]['first_page']['text'])
        self.assertEqual(processing_status(inventory), 'essential_documents_processed')
        publisher = SourceRegistry(self.repo).get(self.source)
        publisher['authority_status'] = 'rejected'
        SourceRegistry(self.repo).revise(publisher, publisher['revision'], 'publisher permission revoked')
        with self.assertRaises(RouteChanged):
            owned_text_batch(self.repo, association['workspace_id'], association['id'])
        revoked = workspace_documents(self.repo, association['workspace_id'], include_preview=True)
        self.assertEqual(revoked[0]['extraction_status'], 'pending')
        self.assertNotIn('first_page', revoked[0])

    def test_unqualified_storage_fixture_cannot_be_exposed_as_owned_text(self):
        self.version('fixture')
        association = self.associate()
        with self.assertRaisesRegex(ValueError, 'exact qualified'):
            owned_text_batch(self.repo, 'workspace', association)

    def test_partial_pdf_returns_bounded_pages_without_claiming_complete_extraction(self):
        from app.workspace_processing import processing_status
        from app.workspace_views import workspace_documents
        _, job = self.pending()
        body = edition_pdf([['Concurso publico para cargos de tecnologia da informacao e desenvolvimento.',
                             'Edital de abertura com remuneracao de 12345 e requisitos especificos.']] * 10)
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        with self.repo.connection() as db:
            association = db.execute('SELECT id,workspace_id FROM contest_resources').fetchone()
        partial = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        self.assertFalse(partial['document_complete'])
        self.assertEqual([page['page'] for page in partial['pages']], [1])
        self.assertEqual(partial['next_after'], 8)
        inventory = workspace_documents(self.repo, association['workspace_id'])
        self.assertEqual(inventory[0]['extraction_status'], 'extracted_partial')
        self.assertEqual(processing_status(inventory), 'processing_documents')
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        first = owned_text_batch(self.repo, association['workspace_id'], association['id'])
        second = owned_text_batch(self.repo, association['workspace_id'], association['id'], after=first['next_after'])
        self.assertEqual([page['page'] for page in first['pages']], list(range(1, 9)))
        self.assertEqual([page['page'] for page in second['pages']], [9, 10])
        self.assertTrue(first['document_complete'])
        self.assertIsNone(second['next_after'])

    def test_chat_uses_only_scoped_owned_text_and_rejects_other_accounts(self):
        from starlette.requests import Request
        from platform_fixtures import configure_owner
        records, job = self.pending()
        body = edition_pdf([['Concurso publico para cargos de tecnologia da informacao e desenvolvimento.',
                             'Edital de abertura com remuneracao de 12345 e requisitos especificos.']] * 2)
        with patch('app.ingestion_downloads.fetch', return_value=body):
            download_owned_resource(self.repo, job)
        materialize_resource(self.repo, self.queue.claim(['ingestion_materialize']))
        reconcile_pdf(self.repo, self.queue.claim(['ingestion_reconcile']))
        workspace = self.workspace(records[0])
        owner = configure_owner(self.repo, self.entry['definition'])
        token = self.repo.login('fixture-owner', 'fixture-password')
        request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + token).encode())]})
        other = self.repo.create_user('other-owner', 'testing')
        self.repo.set_region_preferences(other, {**self.repo.get_region_preferences(owner), 'branches': ['legislative']})
        self.repo.add_document(owner, 'own-pdf', 'Meu material', '/private/own.pdf')
        self.repo.set_pages(owner, 'own-pdf', [{'page': 1, 'text': 'Material privado do titular'}], 'extracted')
        self.repo.add_document(other, 'other-pdf', 'Outro material', '/private/other.pdf')
        self.repo.set_pages(other, 'other-pdf', [{'page': 1, 'text': 'Material de outra conta'}], 'extracted')
        other_token = self.repo.login('other-owner', 'testing')
        other_request = Request({'type': 'http', 'headers': [(b'cookie', ('dentro_session=' + other_token).encode())]})
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'DENTRO_DATA_DIR': directory, 'DENTRO_AGENT_ENABLED': '1'}):
            from app import main
            captured = []
            def answer(question, documents, **options):
                captured.extend(documents)
                official = next(document for document in documents if document['id'].startswith('workspace-'))
                return {'answer': 'Resposta', 'citations': [{'document_id': official['id'], 'title': official['title'], 'page': 1}]}
            with patch.object(main, 'REPO', self.repo), patch.object(main, 'answer_question', side_effect=answer):
                reply = main.chat(main.ChatRequest(question='Qual remuneração?', workspace_id=workspace['id'], document_ids=['own-pdf']), request)
                self.assertIn('texto oficial verificado disponível', reply['context_notice'])
                self.assertEqual(reply['citations'][0]['source_url'], 'https://cdn.example.net/783910.pdf')
                self.assertTrue(any('12345' in page['text'] for document in captured for page in document['pages']))
                self.assertTrue(any('Material privado do titular' in page['text'] for document in captured for page in document['pages']))
                self.assertFalse(any('Material de outra conta' in page['text'] for document in captured for page in document['pages']))
                with self.assertRaises(main.HTTPException) as private:
                    main.chat(main.ChatRequest(question='Leia o PDF', workspace_id=workspace['id'], document_ids=['other-pdf']), request)
                self.assertEqual(private.exception.status_code, 404)
                with self.assertRaises(main.HTTPException) as denied:
                    main.chat(main.ChatRequest(question='Qual remuneração?', workspace_id=workspace['id']), other_request)
                self.assertEqual(denied.exception.status_code, 404)
                with self.assertRaises(main.HTTPException) as profile:
                    main.chat(main.ChatRequest(question='Meu perfil?', workspace_id=workspace['id'], include_profile=True), request)
                self.assertEqual(profile.exception.status_code, 403)
                with patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '0'}), self.assertRaises(main.HTTPException) as paused:
                    main.chat(main.ChatRequest(question='Qual remuneração?', workspace_id=workspace['id']), request)
                self.assertEqual(paused.exception.status_code, 503)
                settings = self.repo.get_region_preferences(owner)
                def answer_after_scope_change(question, documents, **options):
                    self.repo.set_region_preferences(owner, {**settings, 'branches': ['legislative']})
                    return answer(question, documents, **options)
                with patch.object(main, 'answer_question', side_effect=answer_after_scope_change), self.assertRaises(main.HTTPException) as changed:
                    main.chat(main.ChatRequest(question='Qual remuneração?', workspace_id=workspace['id']), request)
                self.assertEqual(changed.exception.status_code, 409)
                self.repo.set_region_preferences(owner, settings)
                def answer_after_metadata_change(question, documents, **options):
                    with self.repo.connection() as db:
                        db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?',
                                   (json.dumps({**json.loads(workspace['payload']), 'title': 'Nova publicação'}), workspace['id']))
                    return answer(question, documents, **options)
                with patch.object(main, 'answer_question', side_effect=answer_after_metadata_change), self.assertRaises(main.HTTPException) as metadata_changed:
                    main.chat(main.ChatRequest(question='Qual remuneração?', workspace_id=workspace['id']), request)
                self.assertEqual(metadata_changed.exception.status_code, 409)
                with self.repo.connection() as db:
                    db.execute('UPDATE contest_workspaces SET payload=? WHERE id=?', (workspace['payload'], workspace['id']))
                def answer_after_revocation(question, documents, **options):
                    publisher = SourceRegistry(self.repo).get(self.source)
                    publisher['authority_status'] = 'rejected'
                    SourceRegistry(self.repo).revise(publisher, publisher['revision'], 'revoked during answer')
                    return answer(question, documents, **options)
                with patch.object(main, 'answer_question', side_effect=answer_after_revocation), self.assertRaises(main.HTTPException) as revoked:
                    main.chat(main.ChatRequest(question='Qual remuneração?', workspace_id=workspace['id']), request)
                self.assertEqual(revoked.exception.status_code, 409)


class OwnedTextSqliteTest(OwnedTextAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class OwnedTextPostgresTest(OwnedTextAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
    version = contracts.IngestionContractsTest.version
    associate = contracts.IngestionContractsTest.associate
