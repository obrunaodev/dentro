import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from threading import Thread
import unittest
from unittest.mock import patch

from app.passage_search import document_passages, select_passages
from app.semantic_search import index_passages, semantic_scores


class SearchHandler(BaseHTTPRequestHandler):
    scores = {}
    received = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        type(self).received.append((self.path, body))
        result = {'scores': self.scores} if self.path == '/score' else {'indexed': len(body['texts'])}
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps(result).encode())

    def log_message(self, *_):
        pass


class SemanticSearchTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(('127.0.0.1', 0), SearchHandler)
        thread = Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        environment = patch.dict(os.environ, {'DENTRO_SEMANTIC_URL': f'http://127.0.0.1:{self.server.server_port}'})
        environment.start(); self.addCleanup(environment.stop)
        SearchHandler.scores, SearchHandler.received = {}, []
        self.documents = [{'id': 'authorized', 'title': 'Edital', 'pages': [{'page': 2,
                           'text': 'Vencimento inicial do cargo: R$ 8.000,00.'}]}]
        self.passages = list(document_passages(self.documents))

    def test_only_authorized_passage_hashes_are_sent_for_search(self):
        digest = self.passages[0]['evidence']['text_sha256']
        SearchHandler.scores = {digest: .9}
        self.assertEqual(semantic_scores('Quanto vou receber?', self.passages), {digest: .9})
        self.assertEqual(SearchHandler.received[0][1]['hashes'], [digest])
        self.assertNotIn('text', SearchHandler.received[0][1])

    def test_unknown_document_scores_and_invalid_numbers_are_rejected(self):
        for scores in ({'0' * 64: .9}, {self.passages[0]['evidence']['text_sha256']: float('nan')}):
            SearchHandler.scores = scores
            self.assertEqual(semantic_scores('salário', self.passages), {})

    def test_semantic_match_can_recover_a_passage_with_no_exact_query_words(self):
        documents = [{'id': 'noise', 'title': 'Instruções', 'pages': [{'page': number,
                      'text': 'Receber orientações gerais no local indicado. Número ' + str(number)} for number in range(30)]}]
        documents += self.documents
        digest = self.passages[0]['evidence']['text_sha256']
        SearchHandler.scores = {digest: .95}
        result = select_passages('Quanto vou receber?', documents)
        self.assertEqual(result[0]['document_id'], 'authorized')
        self.assertEqual(result[0]['retrieval_mode'], 'hybrid')
        self.assertIn('8.000,00', result[0]['text'])

    def test_keyword_search_still_works_when_no_vectors_exist(self):
        result = select_passages('vencimento', self.documents)
        self.assertEqual(result[0]['document_id'], 'authorized')
        self.assertEqual(result[0]['retrieval_mode'], 'keyword')

    def test_index_batches_are_bounded_and_preserve_passage_content(self):
        passages = self.passages * 17
        index_passages(passages)
        batches = [body['texts'] for path, body in SearchHandler.received if path == '/index']
        self.assertEqual([len(batch) for batch in batches], [16, 1])
        self.assertEqual(batches[0][0], passages[0]['text'])
