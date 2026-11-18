import unittest

from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_pbh_joint import corroborate_joint, joint_heading


class JointOpeningTests(unittest.TestCase):
    def test_joint_heading_owns_the_number_and_requires_distinct_bodies(self):
        self.assertEqual(joint_heading('Edital AAA/BBB nº 04/2025'), (['aaa', 'bbb'], '4/2025'))
        for title in ('Retificação do Edital AAA/BBB nº 04/2025', 'Edital AAA/AAA nº 04/2025',
                      'Edital AAA/BBB nº 04/2025 e 05/2025'):
            self.assertIsNone(joint_heading(title))

    def test_publisher_and_two_printed_opening_declarations_must_agree(self):
        title = 'Edital AAA/XYZ nº 03/2025'
        body = f'<p>A Secretária torna público o {title} para provimento do cargo público efetivo de MÉDICO da Carreira médica.</p>'
        notice = {'title': title, 'joint': joint_heading(title), 'publisher_html': body, 'issuer': 'Outra Secretaria'}
        page = title + '\nA entidade torna público o concurso público para provimento do cargo público efetivo de Médico, nos termos das leis.'
        def prove(printed):
            return corroborate_joint(notice, [printed], b'official', 'gazette', 'pdf', '2025-01-08')
        proof = prove(page)
        self.assertEqual((proof['publisher'], proof['issuing_acronyms'], proof['role_in_opening']),
                         ('Outra Secretaria', ['aaa', 'xyz'], 'medico'))
        for invalid in (page.replace('XYZ', 'BBB'), page.replace('Médico', 'Técnico'), page.replace('torna público', 'cancela')):
            with self.assertRaises(SourceFailure):
                prove(invalid)
