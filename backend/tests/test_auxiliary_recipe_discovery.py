"""Reject ambiguous event mappings while replaying the captured official event."""
import base64
import copy
import gzip
import json
from pathlib import Path
import unittest

from collectors.auxiliary_recipe_discovery import infer_event_mapping
from app.ingestion_organizer_event_discovery import _event_witness, _scripts


class AutomaticEventRecipeTest(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / 'docs/verification/ingestion-v2-c09-cgu-capture.json'
        self.capture = json.loads(path.read_text())
        self.page = self.capture['request']['permission']['exact'][0]
        self.dom = gzip.decompress(base64.b64decode(self.capture['dom']['body']))
        self.report = self.capture['capture']

    def test_actual_event_fields_are_matched_to_rendered_links(self):
        result = infer_event_mapping(self.page, self.dom, self.report)
        self.assertEqual(result['event_key_pointer'], '/eventoURL')
        self.assertEqual(result['publications_pointer'], '/arquivosEdital')
        self.assertEqual(result['publication_fields'], {'file_literal': '/nomeArquivo', 'title': '/descricaoArquivo', 'date_literal': '/dataArquivo'})

    def test_wrong_event_duplicate_inventory_and_hidden_title_fail_closed(self):
        event = json.loads(base64.b64decode(self.report['event']['body_base64']))
        for changed in ({**event, 'eventoURL': 'another_event'}, {**event, 'duplicate': event['arquivosEdital']}):
            report = copy.deepcopy(self.report)
            report['event']['body_base64'] = base64.b64encode(json.dumps(changed).encode()).decode()
            with self.subTest(keys=list(changed)), self.assertRaises(ValueError):
                infer_event_mapping(self.page, self.dom, report)
        with self.assertRaises(ValueError):
            infer_event_mapping(self.page, self.dom.replace(b'CGU 26 AFFC', b'Unknown event'), self.report)

    def test_two_distinct_document_lists_with_the_same_fields_are_supported(self):
        event = json.loads(base64.b64decode(self.report['event']['body_base64']))
        rows = event['arquivosEdital']
        event['arquivosEdital'] = rows[:5]
        event['otherDocuments'] = rows[5:]
        report = copy.deepcopy(self.report)
        report['event']['body_base64'] = base64.b64encode(json.dumps(event).encode()).decode()
        result = infer_event_mapping(self.page, self.dom, report)
        self.assertEqual(result['publication_pointers'], ['/arquivosEdital', '/otherDocuments'])
        self.assertEqual(result['publication_fields']['file_literal'], '/nomeArquivo')

    def test_automatically_selected_title_must_still_be_displayed_on_refresh(self):
        import hashlib
        from collectors.auxiliary_event_records import captured_event_record
        from collectors.browser_client import RenderedBody
        from test_ingestion_c09_cgu_replay import recent_capture
        args = recent_capture()
        args[0] = {**args[0], **infer_event_mapping(self.page, self.dom, self.report), 'title_binding': 'displayed_heading'}
        event = json.loads(base64.b64decode(args[4]['event']['body_base64']))
        event['eventoNomeAbreviado'] = 'Different edition'
        raw = json.dumps(event).encode()
        report = copy.deepcopy(args[4])
        report['event'].update(body_base64=base64.b64encode(raw).decode(), bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        args[4] = report
        args[3] = RenderedBody(bytes(args[3]), {**args[3].browser_evidence, 'capture': report})
        args[7] = {**args[7], 'api': 'auxiliary/' + hashlib.sha256(raw).hexdigest()}
        with self.assertRaisesRegex(ValueError, 'displayed heading'):
            captured_event_record(*args)

    def test_initial_empty_lists_have_no_invented_fields(self):
        event = json.loads(base64.b64decode(self.report['event']['body_base64']))
        for key, value in event.items():
            if isinstance(value, list):
                event[key] = []
        report = copy.deepcopy(self.report)
        report['event']['body_base64'] = base64.b64encode(json.dumps(event).encode()).decode()
        mapping = infer_event_mapping(self.page, self.dom, report)
        self.assertTrue(mapping['pending_publication_schema'])
        self.assertIsNone(mapping['publication_fields'])
        from collectors.auxiliary_dynamic_lists import additional_publication_lists
        from collectors.auxiliary_event_records import _Anchors
        from collectors.document_html import DocumentHTML
        anchors = _Anchors()
        anchors.feed(self.dom.decode())
        headings = DocumentHTML()
        headings.feed(self.dom.decode())
        original = base64.b64decode(self.report['event']['body_base64'])
        found = additional_publication_lists({**mapping, 'title_binding': 'displayed_heading'},
                                            original, anchors.rows, headings.headings)
        self.assertEqual(found[0]['pointer'], '/arquivosEdital')

    def test_pending_reader_captures_empty_then_populated_event(self):
        import hashlib
        from collectors.auxiliary_event_records import captured_event_record
        from collectors.browser_client import RenderedBody
        from test_ingestion_c09_cgu_replay import recent_capture
        args = recent_capture()
        original = copy.deepcopy(args[4])
        event = json.loads(base64.b64decode(original['event']['body_base64']))
        for key, value in event.items():
            if isinstance(value, list):
                event[key] = []
        empty = copy.deepcopy(original)
        raw = json.dumps(event).encode()
        empty['event'].update(body_base64=base64.b64encode(raw).decode(),
                              bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        mapping = infer_event_mapping(self.page, self.dom, empty)
        args[0] = {**args[0], **mapping, 'title_binding': 'displayed_heading'}
        for report, expected in ((empty, 0), (original, 8)):
            args[4] = report
            args[3] = RenderedBody(bytes(args[3]), {**args[3].browser_evidence, 'capture': report})
            args[7] = {**args[7], 'api': 'auxiliary/' + report['event']['sha256']}
            record, _ = captured_event_record(*args)
            if expected == 0:
                self.assertEqual(record['observed_links'], [])
            else:
                self.assertGreater(len(record['observed_links']), 0)
                self.assertIn('discovered_publication_lists', record['listing_evidence']['auxiliary_proof'])

    def test_only_one_exact_denied_event_and_bounded_same_origin_scripts_are_candidates(self):
        witness = self.capture['request']['capture']['cache_buster']['observed_dependency']
        evidence = {'denied_dependencies': {'items': [witness], 'truncated': False}}
        self.assertEqual(_event_witness(self.page, evidence), witness)
        evidence['denied_dependencies']['items'].append({**witness, 'url': witness['url'].replace('?_=', '?_=1')})
        self.assertIsNone(_event_witness(self.page, evidence))
        shell = ('<html><script src="/concursos/static/app.js"></script>'
                 '<script src="https://other.example.org/concursos/static/bad.js"></script>'
                 '<script src="/elsewhere/unrelated.js"></script></html>').encode()
        self.assertEqual(_scripts(self.page, shell), ['https://www.cebraspe.org.br/concursos/static/app.js'])
        too_many = ('<html>' + ''.join('<script src="/concursos/static/%s.js"></script>' % i for i in range(9)) + '</html>').encode()
        self.assertEqual(_scripts(self.page, too_many), [])
