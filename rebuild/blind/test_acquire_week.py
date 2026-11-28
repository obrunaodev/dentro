import unittest
from rebuild.blind.acquire_week import validate_plan
from rebuild.blind.protocol import needs_portal_token, section_matches, caderno_matches


class PlanBoundaryTests(unittest.TestCase):
    def test_public_descendant_retains_provenance(self):
        plan = [dict(source_id='root', url='https://example.gov.br/reader?date=2026-11-09',
                     parent='https://example.gov.br/')]
        self.assertEqual(validate_plan(plan), plan)

    def test_rejects_credentials_and_nonpublic_protocols(self):
        for url in ['file:///etc/passwd', 'https://user:password@example.gov.br/']:
            with self.subTest(url=url), self.assertRaises(ValueError):
                validate_plan([dict(source_id='root', url=url, parent=None)])

    def test_rejects_unreviewed_posts_and_unbounded_plan(self):
        with self.assertRaises(ValueError):
            validate_plan([dict(source_id='root', url='https://example.gov.br/write',
                                parent=None, method='POST')])
        with self.assertRaises(ValueError):
            validate_plan([{}] * 601)

class PublisherIdentityTests(unittest.TestCase):
    def test_token_does_not_follow_misleading_host_or_query(self):
        self.assertTrue(needs_portal_token('https://www.jornalminasgerais.mg.gov.br/api/v1/Jornal'))
        for url in ['https://evil.test/?www.jornalminasgerais.mg.gov.br/api/',
                    'https://www.jornalminasgerais.mg.gov.br.evil.test/api/v1/Jornal',
                    'https://user@www.jornalminasgerais.mg.gov.br/api/v1/Jornal']:
            self.assertFalse(needs_portal_token(url))

    def test_section_identity_including_documented_extra_groups(self):
        self.assertTrue(section_matches('do2', 'DO2'))
        self.assertFalse(section_matches('do2', 'DO3'))
        self.assertTrue(section_matches('do1e', 'DO1E,DO1_EXTRA_A'))
        self.assertFalse(section_matches('do1e', 'DO1E,DO2_EXTRA_A'))

    def test_caderno_requires_date_identity_and_returned_pdf_label(self):
        body = dict(dataPublicacao='2026-11-10T00:00:00',
                    cadernos=[dict(id=7, descricao='Executive')],
                    arquivoCadernoPrincipal=dict(descricaoCaderno='Executive'))
        self.assertTrue(caderno_matches('2026-11-10', 7, 'Executive', body))
        self.assertFalse(caderno_matches('2026-11-11', 7, 'Executive', body))
        self.assertFalse(caderno_matches('2026-11-10', 8, 'Executive', body))
        body['arquivoCadernoPrincipal']['descricaoCaderno'] = 'Third parties'
        self.assertFalse(caderno_matches('2026-11-10', 7, 'Executive', body))


if __name__ == '__main__':
    unittest.main()
