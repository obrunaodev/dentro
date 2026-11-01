import unittest
from datetime import date

from collectors.admission import candidate_decision, admitted_observation
from collectors.protocols import parse_json
from collectors.registry import register_targets, validate_source


class CandidateAdmissionTest(unittest.TestCase):
    def setUp(self):
        self.source = validate_source({'label': 'Official archive', 'url': 'https://official.example.org/contests',
            'adapter': 'json', 'jurisdiction': 'state', 'branch': 'legislative', 'role': 'institution',
            'geography': {'jurisdiction': 'state', 'state': 'AA', 'municipality_id': None},
            'config': {'fields': {'title': 'title', 'url': 'url', 'contest_metadata': 'metadata'}}})
        register_targets([self.source])
        self.item = {'title': 'Concurso Analista 01/2025', 'url': 'https://official.example.org/contest',
                     'contest_metadata': {'notice_id': '01/2025', 'status_text': 'Inscrições encerradas'}}

    def test_closed_candidate_is_retained_without_attachments(self):
        result = admitted_observation(self.source['id'], {**self.item, 'documents': [{'url': 'old'}]})
        self.assertEqual(result['admission']['action'], 'exclude')
        self.assertEqual(result['documents'], [])
        self.assertEqual(result['contest_metadata'], self.item['contest_metadata'])

    def test_generic_analyst_and_unknown_status_require_inspection(self):
        self.item.pop('contest_metadata')
        self.assertEqual(candidate_decision(self.source['id'], self.item)['action'], 'inspect')

    def test_publication_title_cannot_claim_current_contest_status(self):
        self.item['title'] = 'Resultado final homologado do concurso 01/2025'
        self.item.pop('contest_metadata')
        self.assertEqual(candidate_decision(self.source['id'], self.item)['action'], 'inspect')

    def test_only_final_homologation_and_explicit_cancellation_exclude(self):
        for text in ('Resultado final homologado', 'Concurso cancelado', 'Autorização revogada'):
            self.item['contest_metadata']['status_text'] = text
            self.assertEqual(candidate_decision(self.source['id'], self.item)['action'], 'exclude')
        self.item['contest_metadata']['status_text'] = 'Homologação das inscrições'
        self.assertEqual(candidate_decision(self.source['id'], self.item)['action'], 'inspect')

    def test_updated_open_status_reverses_exclusion(self):
        self.item['contest_metadata']['status_text'] = 'Inscrições abertas'
        self.assertEqual(candidate_decision(self.source['id'], self.item)['action'], 'inspect')

    def test_structured_mapping_preserves_and_validates_metadata(self):
        import json
        body = json.dumps([{'title': 'Analista', 'url': '/contest', 'metadata': self.item['contest_metadata']}]).encode()
        rows, _ = parse_json(body, self.source, self.source['url'])
        self.assertEqual(rows[0]['contest_metadata'], self.item['contest_metadata'])
        with self.assertRaises(ValueError):
            parse_json(b'[{"title":"x","url":"/contest","metadata":"closed"}]', self.source, self.source['url'])

    def test_followed_closed_contest_keeps_ongoing_collection(self):
        self.item['retain_documents'] = True
        self.assertEqual(admitted_observation(self.source['id'], self.item)['admission']['action'], 'inspect')
        self.item['contest_metadata']['status_text'] = 'Resultado final homologado'
        self.assertEqual(admitted_observation(self.source['id'], self.item)['admission']['action'], 'exclude')

    def test_inspected_single_contest_page_stops_before_document_download(self):
        from collectors.admission import inspected_decision
        page = {'url': self.item['url'], 'media_type': 'text/html', 'headings': ['Concurso edital 01/2025'],
                'pages': [{'page': None, 'text': 'Edital 01/2025. Inscrições de 01/01/2025 a 31/01/2025.'}]}
        result = inspected_decision(self.source['id'], page, self.item, date(2026, 11, 1))
        self.assertEqual(result['action'], 'exclude')
        self.assertEqual(result['notice_id'], '1/2025')
        page['headings'].append('Concurso edital 02/2026')
        self.assertIsNone(inspected_decision(self.source['id'], page, self.item))

    def test_expired_detail_page_does_not_download_linked_pdf(self):
        import tempfile
        from unittest.mock import patch
        from collectors.documents import enrich_observation
        item = {key: value for key, value in self.item.items() if key != 'contest_metadata'}
        body = b'<h1>Concurso Edital 01/2025</h1><p>Inscricoes de 01/01/2025 a 31/01/2025.</p><a href="/edital.pdf">Edital de abertura</a>'
        with tempfile.TemporaryDirectory() as folder, patch.dict('os.environ', {'DENTRO_SOURCE_ARCHIVE': folder}), \
                patch('collectors.documents.fetch', return_value=body) as download:
            result = enrich_observation(self.source['id'], item)
        self.assertEqual(download.call_count, 1)
        self.assertEqual(result['admission']['action'], 'exclude')
        self.assertEqual(result['document_inventory'], [])

    def test_question_papers_are_only_downloaded_in_explicit_history_collection(self):
        from collectors.registry import register_history_target
        item = {'url': 'https://official.example.org/caderno-prova.pdf', 'title': 'Caderno de prova'}
        self.assertEqual(candidate_decision(self.source['id'], item)['reason'], 'historical_analysis_on_demand')
        historical = register_history_target(self.source, {'states': [], 'search_terms': [], 'role_terms': []})
        self.assertEqual(candidate_decision(historical, item)['action'], 'inspect')
