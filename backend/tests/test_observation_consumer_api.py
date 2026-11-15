"""Exercise browser-facing ASGI routes with real PostgreSQL and no model or PDF work."""
import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

import test_observation_consumers as consumers
from postgres_fixtures import bootstrap_test_runtime


async def request(app, method, path, token, body):
    """Collect an actual ASGI response using only the standard library."""
    messages, received, complete = [], False, asyncio.Event()
    async def receive():
        nonlocal received
        if not received:
            received = True
            return {'type': 'http.request', 'body': json.dumps(body).encode(), 'more_body': False}
        await complete.wait()
        return {'type': 'http.disconnect'}
    async def send(message):
        messages.append(message)
        if message['type'] == 'http.response.body' and not message.get('more_body', False):
            complete.set()
    scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': method,
        'scheme': 'http', 'path': path, 'raw_path': path.encode(), 'query_string': b'',
        'headers': [(b'content-type', b'application/json'), (b'cookie', ('dentro_session='+token).encode())],
        'client': ('127.0.0.1', 1234), 'server': ('test', 80)}
    await asyncio.wait_for(app(scope, receive, send), 15)
    response = next(m for m in messages if m['type'] == 'http.response.start')
    raw = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
    return response['status'], json.loads(raw), dict(response['headers'])


class ObservationConsumerApiTest(unittest.TestCase):
    payload = consumers.ObservationConsumersTest.payload
    add = consumers.ObservationConsumersTest.add
    evidence = consumers.ObservationConsumersTest.evidence
    compact = consumers.ObservationConsumersTest.compact
    reject = consumers.ObservationConsumersTest.reject
    publish = consumers.ObservationConsumersTest.publish

    def setUp(self):
        consumers.ObservationConsumersTest.setUp(self)
        bootstrap_test_runtime()
        from app import main
        self.main = main
        self.reader = self.repo.create_user('reader', 'fixture-password', 'admin')
        self.token = self.repo.login('reader', 'fixture-password')
        self.item = self.publish()
        self.path = Path(self.folder.name)/'snapshot.json'
        self.path.write_text(json.dumps({'items': self.repo.public_records(), 'last_published_at': '2026-11-15T00:00:00Z'}))
        self.stack = ExitStack(); self.addCleanup(self.stack.close)
        self.stack.enter_context(patch.object(main, 'REPO', self.repo))
        self.stack.enter_context(patch.object(main, 'SNAPSHOT_PATH', str(self.path)))
        self.stack.enter_context(patch.dict(os.environ, {'DENTRO_AGENT_ENABLED': '1'}))
        for target in ('app.pdf_text.extract_pdf', 'app.layout_text.convert_pages',
                       'app.pdf_ocr.recognize_page', 'app.page_validation_cpu.main'):
            self.stack.enter_context(patch(target, side_effect=AssertionError('HTTP read invoked '+target)))

    def call(self, path, body=None):
        return asyncio.run(request(self.main.app, 'POST' if body is not None else 'GET', path, self.token, body))

    def test_catalog_and_document_http_contracts_survive_compaction(self):
        catalog = self.call('/api/catalog')
        documents = self.call('/api/catalog/'+self.item.id+'/documents')
        self.assertEqual((catalog[0], documents[0]), (200, 200))
        self.compact(self.item.observation_id)
        self.assertEqual(self.call('/api/catalog'), catalog)
        self.assertEqual(self.call('/api/catalog/'+self.item.id+'/documents'), documents)
        self.assertEqual(documents[1]['items'][0]['extracted_pages'], 1)
        self.assertEqual(catalog[2][b'cache-control'], b'no-store')

    def test_chat_receives_reconstructed_current_text(self):
        self.compact(self.item.observation_id)
        def answer(question, documents, **settings):
            self.assertEqual(documents[0]['pages'][0]['text'], 'x'*5000)
            return {'answer': 'Verified reply', 'citations': []}
        with patch.object(self.main, 'answer_question', side_effect=answer):
            result = self.call('/api/chat', {'question': 'Conteúdo?', 'opportunity_id': self.item.id})
        self.assertEqual(result[0], 200)

    def test_stale_snapshot_and_chat_cannot_restore_rejected_text(self):
        self.compact(self.item.observation_id)
        original = self.path.read_bytes()
        self.reject()
        status, response, _ = self.call('/api/catalog')
        self.assertEqual(status, 200)
        self.assertEqual(response['items'], [])
        with patch.object(self.main, 'answer_question', side_effect=AssertionError('Rejected evidence reached model')):
            self.assertEqual(self.call('/api/chat', {'question': 'Conteúdo?', 'opportunity_id': self.item.id})[0], 404)
        self.assertEqual(self.path.read_bytes(), original)

    def test_evidence_rejected_during_model_request_blocks_response(self):
        def reject_during_request(*args, **settings):
            self.reject()
            return {'answer': 'STALE', 'citations': []}
        with patch.object(self.main, 'answer_question', side_effect=reject_during_request):
            status, _, _ = self.call('/api/chat', {'question': 'Conteúdo?', 'opportunity_id': self.item.id})
        self.assertEqual(status, 409)

    def test_pending_and_revoked_chat_visibility_survives_compaction(self):
        from app.page_validation_store import retain_policy
        for state in ('pending', 'revoked'):
            with self.subTest(state=state):
                with self.repo.connection() as db:
                    if state == 'pending':
                        policy = retain_policy(db, 'api-pending', 'e'*64, 'fixture')
                        db.execute('UPDATE page_validation_requirements SET policy_id=?', (policy,))
                    else:
                        db.execute("UPDATE registry_sources SET authority_status='rejected' WHERE id='official'")
                with patch.object(self.main, 'answer_question', side_effect=AssertionError('Unapproved evidence reached model')):
                    before = self.call('/api/chat', {'question': 'Conteúdo?', 'opportunity_id': self.item.id})
                    self.compact(self.item.observation_id)
                    self.assertEqual(self.call('/api/chat', {'question': 'Conteúdo?', 'opportunity_id': self.item.id}), before)
                    self.assertEqual(before[0], 404)
                with self.repo.connection() as db:
                    db.execute('UPDATE page_validation_requirements SET policy_id=?', (self.policy,))
                    db.execute("UPDATE registry_sources SET authority_status='approved' WHERE id='official'")

    def test_source_revoked_during_model_request_blocks_response(self):
        def revoke_during_request(*args, **settings):
            with self.repo.connection() as db:
                db.execute("UPDATE registry_sources SET authority_status='rejected' WHERE id='official'")
            return {'answer': 'STALE', 'citations': []}
        with patch.object(self.main, 'answer_question', side_effect=revoke_during_request):
            status, _, _ = self.call('/api/chat', {'question': 'Conteúdo?', 'opportunity_id': self.item.id})
        self.assertEqual(status, 409)
