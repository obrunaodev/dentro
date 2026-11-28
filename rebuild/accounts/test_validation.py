"""Regress private input limits and deployment guards without I/O mocks."""
import os
from pathlib import Path
import unittest
import uuid

from rebuild.accounts.security import hash_password, settings, token_digest, verify_password
from rebuild.accounts.validation import CAREERS, command, preferences


def valid_preferences():
    """Supply an explicitly synthetic preference command for boundary tests."""
    return {'scopes': [{'level': 'federal', 'powers': ['executive', 'judiciary']}],
            'states': [{'uf': '31', 'cities': ['3106200']}], 'careers': ['ti', 'juridica']}


class ValidationTests(unittest.TestCase):
    def test_limits_unknown_fields_and_municipal_judiciary(self):
        good = valid_preferences()
        self.assertEqual(preferences(good), good)
        for bad in (None, [], {}, {**good, 'owner_id': str(uuid.uuid4())},
                    {**good, 'states': [{'uf': str(10+n), 'cities': []} for n in range(4)]},
                    {**good, 'states': [{'uf': '31', 'cities': ['3106200', '3106705', '3109006', '3118601']}]},
                    {**good, 'states': [{'uf': '31', 'cities': ['3106200', '3106200']}]},
                    {**good, 'states': [{'uf': '31', 'cities': [True]}]},
                    {**good, 'states': [{'uf': '31', 'cities': [['3106200']]}]},
                    {**good, 'states': [good['states'][0], good['states'][0]]},
                    {**good, 'careers': ['ti', 'ti']}, {**good, 'careers': ['invented']},
                    {**good, 'scopes': [{'level': 'municipal', 'powers': ['judiciary']}]},
                    {**good, 'scopes': [{'level': 'municipal', 'powers': []}]},
                    {**good, 'scopes': [{'level': [], 'powers': []}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                preferences(bad)

    def test_complete_command_boundaries(self):
        good = {'request_id': str(uuid.uuid4()), 'revision': 0, 'display_name': 'Ana',
                'profile_text': 'Perfil privado\nLinha 2', 'preferences': valid_preferences()}
        command(good)
        for field, values in {'request_id': [None, True, [], 'bad'], 'revision': [True, -1, 2**53, '0'],
                              'display_name': ['', 'x'*101, '\ud800'], 'profile_text': ['x'*8001, '\x00']}.items():
            for value in values:
                with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError):
                    command({**good, field: value})

    def test_hashing_uses_distinct_salts_and_no_plaintext(self):
        password = 'synthetic-password-strong'
        first, second = hash_password(password), hash_password(password)
        self.assertNotEqual(first, second)
        self.assertNotIn(password, first)
        self.assertTrue(verify_password(password, first))
        self.assertFalse(verify_password(password + 'wrong', first))
        for value in ('123456', '', 'x'*129):
            with self.assertRaises(ValueError):
                hash_password(value)
        with self.assertRaises(ValueError):
            token_digest('not a session')

    def test_environment_fails_closed_without_automatic_login(self):
        original = dict(os.environ)
        try:
            for mode, origin, auto, accepted in (
                ('public', 'https://dentro.example', 'false', True),
                ('public', 'https://dentro.example', '0', True),
                ('public', 'http://dentro.example', 'false', False),
                ('public', 'https://dentro.example', 'true', False),
                ('public', 'https://dentro.example', '1', False),
                ('local', 'http://127.0.0.1:18124', 'false', True),
                ('local', 'http://dentro.example', 'false', False),
                ('local', 'http://127.0.0.1:18124', 'true', False),
                ('other', 'https://dentro.example', 'false', False),
                ('public', '', 'false', False)):
                os.environ.update(APP_MODE=mode, APP_ORIGIN=origin, DEV_AUTO_LOGIN=auto)
                with self.subTest(mode=mode, origin=origin, auto=auto):
                    if accepted:
                        self.assertEqual(settings().secure, mode == 'public')
                    else:
                        with self.assertRaises(ValueError):
                            settings()
        finally:
            os.environ.clear()
            os.environ.update(original)

    def test_career_labels_are_the_approved_overlapping_groups(self):
        plan = Path(__file__).resolve().parents[2] / 'docs/specs/dentro-rebuild/project-plan.md'
        content = plan.read_text()
        self.assertEqual(len(CAREERS['groups']), 8)
        for group in CAREERS['groups']:
            self.assertIn(group['label'], content)
        self.assertEqual(CAREERS['groups'][-1]['vocabulary'], 'backend/reference_data/it_research.json')


if __name__ == '__main__':
    unittest.main()
