"""Verify source-configured body issuer capture across bounded gazette pages."""
import unittest

from app.ingestion_acts import advance_acts
from collectors.source_config import _document_mapping


class ActIssuerTest(unittest.TestCase):
    def test_issuer_can_be_captured_after_heading_and_across_batches(self):
        rule = {'start_pattern': r'^EDITAL (?P<id>\d+/\d{4})$',
                'end_pattern': r'FIM',
                'issuer_pattern': r'^(?P<issuer>Assembleia [A-Za-z ]+) comunica'}
        first = advance_acts({}, [{'page': 1, 'text': 'EDITAL 1/2022\nConcurso publico',
                                   'validation': {'accepted': True}}], rule)
        second = advance_acts(first['cursor'], [{'page': 2, 'text': 'Assembleia Exemplo comunica resultado\nFIM',
                                                'validation': {'accepted': True}}], rule, True)
        act, = second['acts']
        self.assertTrue(act['boundary_confirmed'])
        self.assertEqual(act['issuer'], 'Assembleia Exemplo')
        self.assertEqual(act['native_id'], '1/2022')

    def test_conflicting_or_missing_issuer_cannot_confirm_act(self):
        rule = {'start_pattern': r'^EDITAL (?P<id>\d+/\d{4})$', 'end_pattern': r'FIM',
                'issuer_pattern': r'^(?P<issuer>Instituto [A-Za-z]+) comunica'}
        for body in ('Concurso publico', 'Instituto Um comunica\nInstituto Dois comunica'):
            with self.subTest(body=body):
                page = {'page': 1, 'text': 'EDITAL 1/2022\n' + body + '\nFIM',
                        'validation': {'accepted': True}}
                act, = advance_acts({}, [page], rule, True)['acts']
                self.assertFalse(act['boundary_confirmed'])

    def test_issuer_pattern_requires_named_group(self):
        with self.assertRaises(ValueError):
            advance_acts({}, [], {'issuer_pattern': '(Instituto)'})
        with self.assertRaises(ValueError):
            _document_mapping({'act_boundary': {'issuer_pattern': '(Instituto)'}})
