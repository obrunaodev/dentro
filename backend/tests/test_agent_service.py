import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from agent_service import AssistantError, answer_question


class AssistantHandler(BaseHTTPRequestHandler):
    response = {"message": {"content": "A inscrição termina em 10 de maio [1]."}}
    response_status = 200

    def do_POST(self):
        length = int(self.headers["Content-Length"])
        self.server.received = json.loads(self.rfile.read(length))
        data = json.dumps(self.response).encode()
        self.send_response(self.response_status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format, *args):
        pass


class AssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), AssistantHandler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.thread.join()
        cls.server.server_close()

    def setUp(self):
        AssistantHandler.response_status = 200
        AssistantHandler.response = {"message": {"content": "Inscrição até 10 de maio [1]."}}
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.documents = [{"id": "edital-1", "title": "Edital", "pages": [
            {"page": 3, "text": "A inscrição encerra em 10 de maio."},
            {"page": 4, "text": "Os candidatos farão uma prova objetiva."},
        ]}]

    def test_answer_references_authorized_page(self):
        result = answer_question("Quando termina a inscrição?", self.documents,
                                 ollama_url=self.url, model="test")
        self.assertEqual(result["citations"], [{"document_id": "edital-1", "title": "Edital", "page": 3}])
        self.assertFalse(result["unsupported_citations"])
        self.assertEqual(self.server.received["model"], "test")
        self.assertFalse(self.server.received["think"])

    def test_model_cannot_cite_missing_source(self):
        AssistantHandler.response = {"message": {"content": "Texto [9]."}}
        result = answer_question("Qual o prazo?", self.documents, ollama_url=self.url, model="test")
        self.assertTrue(result["unsupported_citations"])
        self.assertEqual(result["citations"], [])

    def test_grouped_citations_still_reject_unknown_references(self):
        AssistantHandler.response = {"message": {"content": "Texto [1, 99]."}}
        result = answer_question('Qual o prazo?', self.documents, ollama_url=self.url, model='test')
        self.assertTrue(result['unsupported_citations'])
        self.assertEqual(len(result['citations']), 1)

    def test_only_final_answer_is_shown_when_a_model_returns_protocol_reasoning(self):
        AssistantHandler.response = {"message": {"content": "Internal draft </think>Prazo confirmado [1]."}}
        result = answer_question('Qual o prazo?', self.documents, ollama_url=self.url, model='test')
        self.assertEqual(result['answer'], 'Prazo confirmado [1].')

    def test_truncated_model_response_is_not_presented_as_complete(self):
        AssistantHandler.response = {"done_reason": "length", "message": {"content": "Resposta parcial [1]."}}
        with self.assertRaises(AssistantError):
            answer_question("Qual o prazo?", self.documents, ollama_url=self.url, model="test")

    def test_empty_extracted_documents_do_not_reach_model(self):
        with self.assertRaises(AssistantError):
            answer_question("Qual o prazo?", [], ollama_url=self.url, model="test")

    def test_retrieval_searches_beyond_the_first_five_thousand_characters(self):
        documents = [{'id': 'long', 'title': 'Edital completo', 'pages': [
            {'page': 1, 'text': 'Introdução. ' * 700 + 'Especialidade engenharia de software: remuneração 12000.'}]}]
        answer_question('Qual a remuneração da especialidade engenharia de software?', documents,
                        ollama_url=self.url, model='test')
        self.assertIn('remuneração 12000', self.server.received['messages'][1]['content'])

    def test_unconfirmed_roles_and_beneficiary_are_explicit_model_constraints(self):
        answer_question('O cargo é de TI?', self.documents, ollama_url=self.url, model='test',
                        contest_facts={'institution': 'Instituição beneficiária', 'role_status': 'unconfirmed'})
        system = self.server.received['messages'][0]['content']
        self.assertIn('Instituição beneficiária', system)
        self.assertIn('NÃO ESTÃO CONFIRMADOS', system)
        self.assertIn('Não o confunda com o órgão que assinou', system)

    def test_invalid_question_rejected(self):
        with self.assertRaises(ValueError):
            answer_question(" ", self.documents, ollama_url=self.url, model="test")

    def test_busy_gpu_and_inference_timeout_have_distinct_errors(self):
        for status, message in ((503, 'GPUs estão ocupadas'), (504, 'excedeu o tempo'), (502, 'HTTP 502')):
            with self.subTest(status=status):
                AssistantHandler.response_status = status
                with self.assertRaisesRegex(AssistantError, message):
                    answer_question('salario e cargos em ti', self.documents, ollama_url=self.url, model='test')


if __name__ == "__main__":
    unittest.main()
