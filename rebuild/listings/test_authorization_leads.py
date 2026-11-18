"""Exercise legacy real evidence and misleading authorization lookalikes."""

import json
from pathlib import Path
import unittest

from rebuild.listings.authorization_leads import authorization_leads, operative_authorization


class AuthorizationLeadTests(unittest.TestCase):
    def test_legacy_original_and_sibling_appointment(self):
        path = Path(__file__).resolve().parents[2] / 'backend/tests/fixtures/lifecycle_bacen_authorization.json'
        fixture = json.loads(path.read_text())
        def parts(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key == 'text':
                        yield item
                    elif isinstance(item, (dict, list)):
                        yield from parts(item)
            elif isinstance(value, list):
                for item in value:
                    yield from parts(item)
        original = next(text for text in parts(fixture) if 'Art. 1º' in text)
        self.assertEqual(operative_authorization(original), 'conduct')
        self.assertIsNone(operative_authorization(
            'Art. 1º Fica autorizada a nomeação de aprovados.\nArt. 2º Autoriza a realização de concurso público.'))

    def test_preparation_and_conflicting_listing(self):
        excerpt = ('Autoriza a adoção das providências preparatórias destinadas à realização de concurso público '
                   'e aprova a constituição de grupo de trabalho.')
        row = dict(publication_id='10', title='Resolução Administrativa nº 3', excerpt=excerpt)
        self.assertEqual(operative_authorization('Art. 1º ' + excerpt), 'preparation')
        self.assertEqual([item['kind'] for item in authorization_leads([row, row])], ['preparation'])
        self.assertEqual(list(authorization_leads([row, dict(row, title='Resultado')])), [])

    def test_opening_verb_does_not_admit_applications_appointments_or_temporary_selection(self):
        for phrase in ('Autorizar a abertura de inscrições para concurso público.',
                       'Autorizar a abertura de processo seletivo simplificado.',
                       'Autorizar a nomeação de aprovados em concurso público.',
                       'Não autorizar a abertura de concurso público.'):
            with self.subTest(phrase=phrase):
                self.assertIsNone(operative_authorization('Art. 1º ' + phrase))
