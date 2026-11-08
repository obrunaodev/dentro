"""Verify citation grammar against retained official CGU text without inferring full allocation."""
import json
from pathlib import Path
import unittest

from app.ingestion_admission import _authorization_reference
from app.ingestion_authorizations import _allocation_passages, _document_notice


class AuthorizationReferenceTest(unittest.TestCase):
    def test_retained_cgu_opening_cites_a_dated_ministry_order(self):
        artifact = json.loads((Path(__file__).resolve().parents[2] /
            'docs/verification/ingestion-v2-cgu-opening-canary.json').read_text())
        text = artifact['requests'][0]['first_two_pages']
        if isinstance(text, list):
            text = '\n'.join(text)
        self.assertEqual(_authorization_reference(text), '5093/2026')
        passages = _allocation_passages({'url': artifact['requests'][0]['url'],
            'pages': [{'page': 1, 'text': text, 'validation': {'accepted': True}}]})
        self.assertEqual(_document_notice({'institution': 'Controladoria-Geral da União'},
            {'pages': [{'page': 1, 'text': text, 'validation': {'accepted': True}}]}), '1/2026')
        self.assertIsNone(_document_notice({'institution': 'Instituto sem relação'},
            {'pages': [{'page': 1, 'text': text, 'validation': {'accepted': True}}]}))
        self.assertTrue(passages)
        self.assertEqual({item['reference'] for item in passages}, {'5093/2026'})
        self.assertTrue(all(not item['allocation_complete'] for item in passages))

    def test_slash_agency_authorization_references_keep_the_number(self):
        self.assertEqual(_authorization_reference('PORTARIA/MGI Nº 5.505, DE 3 DE JULHO DE 2026'), '5505/2026')
        paragraph = 'Edital 1/2026. Concurso autorizado pela Portaria/MGI nº 5.505, de 3 de julho de 2026.'
        passages = _allocation_passages({'url':'https://publisher.example.org/act.pdf', 'pages':[
            {'page':1, 'text':paragraph, 'validation':{'accepted':True}}]})
        self.assertEqual([p['reference'] for p in passages], ['5505/2026'])
        self.assertIsNone(_authorization_reference('Portaria/MGI 9/2026 e Portaria/MGI 10/2026'))

    def test_unknown_or_ambiguous_references_stay_unknown(self):
        for text in ('Portaria 5.09/2026', 'Portaria sem numero. Edital 9/2026',
                     'Portaria 9/2026 e Portaria 10/2026', 'Portaria 5093'):
            with self.subTest(text=text):
                self.assertIsNone(_authorization_reference(text))
