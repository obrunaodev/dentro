import unittest

from rebuild.listings.range_http import SourceFailure
from rebuild.listings.range_pbh_joint import corroborate_joint, joint_heading, joint_reference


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

    def test_named_issuers_are_taken_from_the_signed_original(self):
        title = 'Edital AAA/XYZ/ZZZ nº 03/2025'
        body = f'<p>A Secretária torna público o {title} para provimento do cargo público efetivo de MÉDICO da Carreira médica.</p>'
        notice = {'title': title, 'joint': joint_heading(title), 'publisher_html': body, 'issuer': 'Outra Secretaria',
                  'issuer_abbreviation': 'OUT'}
        page = (title + '\nO Município de Belo Horizonte, por intermédio da Secretaria A - AAA, do Hospital X - XYZ '
                'e do Instituto Z - ZZZ, estabelecidos nesta Capital, torna público o Concurso Público '
                'para provimento do cargo público efetivo de MÉDICO, nos termos das leis.')

        def prove(printed, signature='Belo Horizonte, 7 de janeiro de 2025.', published=notice):
            municipality = {'name': 'Belo Horizonte', 'ibge_code': '3106200'}
            return joint_reference(published, [printed, signature], b'official', 'gazette', 'pdf', '2025-01-08', municipality)

        proof = prove(page)
        self.assertEqual(proof['issuers'], [{'name': 'Secretaria A', 'acronym': 'AAA'},
                                           {'name': 'Hospital X', 'acronym': 'XYZ'},
                                           {'name': 'Instituto Z', 'acronym': 'ZZZ'}])
        self.assertEqual((proof['publisher'], proof['publisher_acronym'], proof['role_in_opening'], proof['signed_on']),
                         ('Outra Secretaria', 'OUT', 'Médico', '2025-01-07'))
        self.assertEqual((proof['jurisdiction'], proof['it_status']), ('municipal:3106200', 'ineligible'))
        for label, expected in (('Tecnologia da Informação', 'eligible'), ('Analista', 'unresolved')):
            notice_for_role = {**notice, 'publisher_html': body.replace('MÉDICO', label)}
            self.assertEqual(prove(page.replace('MÉDICO', label), published=notice_for_role)['it_status'], expected)
        with self.assertRaisesRegex(SourceFailure, 'named_issuers'):
            prove(page.replace('Hospital X - XYZ', 'Hospital X - OUT'))
        with self.assertRaisesRegex(SourceFailure, 'signature'):
            prove(page, 'Belo Horizonte, 9 de janeiro de 2025.')
