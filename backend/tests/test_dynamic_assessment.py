import unittest
from copy import deepcopy
from datetime import date

from app.assessment import assess_observation, automatic_opportunity
from app.evidence_text import workplace_locations
from app.lifecycle import profile_analysis_allowed, refresh_lifecycle
from app.notice_details import notice_issuer
from research_fixtures import configured_observation, USER_CONTEXT


class DynamicAssessmentTest(unittest.TestCase):
    def observation(self, state='PR'):
        url = 'https://publicacao.example.org/edital.pdf'
        text = ('EDITAL 1/2026 DE ABERTURA DE INSCRIÇÕES.\n'
                'A Empresa Pública de Dados do Paraná, torna pública a realização de concurso público.\n'
                'Cargo: Analista de Tecnologia da Informação. Regime celetista.\n'
                'A execução será de responsabilidade da Fundação Nova Banca, sob supervisão do órgão.\n'
                'Período de inscrições: 01/11/2026 a 30/11/2026.')
        return configured_observation({'id': 1, 'url': url, 'title': 'Concurso', 'institution': 'Tribunal de Contas',
                'geography': {'jurisdiction': 'state', 'state': state, 'municipality_id': None},
                'documents': [{'url': url, 'kind': 'edital', 'status': 'extracted',
                    'media_type': 'application/pdf', 'pages': [{'page': 1, 'text': text}]}]}, 'state')

    def test_unseen_issuer_and_bank_are_extracted_from_official_document(self):
        observation = self.observation()
        assessment = assess_observation('state_pr', observation, date(2026, 10, 31))
        self.assertTrue(assessment['auto_publish'], assessment['missing'])
        self.assertEqual(assessment['fields']['jurisdiction'], 'state')
        self.assertEqual(assessment['details']['geography']['state'], 'PR')
        self.assertEqual(assessment['details']['banca']['name'], 'Fundação Nova Banca')
        observation['assessment'] = assessment
        item = automatic_opportunity('state_pr', observation)
        self.assertEqual(item.institution, 'Empresa Pública de Dados do Paraná')
        self.assertEqual(item.title, 'Empresa Pública de Dados do Paraná — Edital 1/2026')

    def test_all_literal_placement_states_survive_without_a_preferred_region(self):
        for clause, expected in [('Lotação: São Paulo/SP e vagas em Pernambuco.', ['SP', 'PE']),
                                 ('Local de trabalho: estado do Pará.', ['PA']),
                                 ('Lotação: Pará.', ['PA']),
                                 ('Vagas para os cargos: AC 3 PcD 1.', [])]:
            with self.subTest(clause=clause):
                self.assertCountEqual(workplace_locations([{'passage': clause}], USER_CONTEXT['states']), expected)

    def test_issuer_stops_at_a_sentence_boundary_without_truncating_company_abbreviations(self):
        for text, expected in [
            ('Município de Belo Horizonte. O Município de Belo Horizonte, torna público o concurso.',
             'Município de Belo Horizonte'),
            ('A Empresa Pública de Dados S.A., estabelece as normas do concurso.', 'Empresa Pública de Dados S.A.')]:
            with self.subTest(text=text):
                document = {'url': 'https://example.org/edital.pdf', 'pages': [{'page': 1, 'text': text}]}
                self.assertEqual(notice_issuer(document)['name'], expected)

    def test_profile_policy_uses_clock_and_homologation_without_removed_stage(self):
        for item in [{'status': 'published', 'registration_deadline': '2026-10-30'},
                     {'status': 'published', 'lifecycle': {'exam_date': '2026-10-30'}},
                     {'status': 'authorized', 'lifecycle': {'finalization_confirmed': True}}]:
            with self.subTest(item=item):
                self.assertFalse(profile_analysis_allowed(item, date(2026, 10, 31)))
                self.assertIn(refresh_lifecycle(item, date(2026, 10, 31))['stage'],
                              ('registration_closed', 'finalized'))
        self.assertTrue(profile_analysis_allowed({'status': 'authorized'}, date(2026, 10, 31)))

    def test_arbitrary_publisher_identity_does_not_change_assessment(self):
        observation = self.observation()
        first = assess_observation('opaque-user-source', observation, date(2026, 10, 31))
        for identifier in ('new-publisher', 'dou', 'mg', 'bh_dom', 'history'):
            with self.subTest(identifier=identifier):
                self.assertEqual(assess_observation(identifier, observation, date(2026, 10, 31)), first)

    def test_role_interests_are_required_and_isolated_between_researches(self):
        original = self.observation()
        unchanged = deepcopy(original)
        other = deepcopy(original)
        other['research_context']['role_terms'] = ['Engenheiro de Dados']
        absent = deepcopy(original)
        absent.pop('research_context')
        for observation in (other, absent):
            result = assess_observation('arbitrary', observation)
            self.assertEqual(result['fields']['role_status'], 'unconfirmed')
            self.assertFalse(result['auto_publish'])
        self.assertTrue(assess_observation('arbitrary', original)['auto_publish'])
        self.assertEqual(original, unchanged)

    def test_branch_is_declared_by_source_and_federal_publisher_state_is_not_lotacao(self):
        observation = self.observation()
        observation['source_definition'].update(jurisdiction='federal', branch='judiciary')
        observation['geography'] = {'jurisdiction': 'federal', 'state': 'PR'}
        result = assess_observation('arbitrary', observation)
        self.assertEqual(result['details']['branch'], 'judiciary')
        self.assertEqual(result['details']['geography'], {'jurisdiction': 'federal'})
        self.assertIsNone(result['fields']['workplace'])
        self.assertIn('workplace', result['missing'])

    def test_new_user_role_and_region_need_no_runtime_dictionary(self):
        observation = self.observation()
        observation['documents'][0]['pages'][0]['text'] = (
            'EDITAL 08/2026 DE ABERTURA DE INSCRIÇÕES. Concurso público. '
            'A Câmara Municipal de Vale Novo, torna público o concurso. '
            'Cargo: Especialista em Infraestrutura Digital. Regime estatutário. '
            'Lotação: Vale Novo/ZX. Inscrições até 30/11/2026.')
        observation['research_context'] = {'states': [{'code': 'ZX', 'name': 'Estado Exemplo', 'cities': []}],
                                          'role_terms': ['Especialista em Infraestrutura Digital'],
                                          'search_terms': ['concurso']}
        observation['geography'] = {'jurisdiction': 'municipal', 'state': 'ZX', 'municipality_id': '1234567'}
        result = assess_observation('user-registered-legislature', observation, date(2026, 10, 31))
        self.assertTrue(result['auto_publish'], result['missing'])
        self.assertEqual(result['fields']['jurisdiction'], 'municipal')
        self.assertEqual(result['fields']['workplace'], 'ZX')
        self.assertEqual(result['details']['geography']['state'], 'ZX')
        self.assertEqual(result['details']['it_roles'][0]['title'], 'Especialista em Infraestrutura Digital')

    def test_invalid_research_interests_are_rejected_at_input_boundary(self):
        for context in (None, {'role_terms': 'Informática'}, {'role_terms': ['']},
                        {'states': [{'code': 'bad', 'name': 'Unknown'}]}):
            with self.subTest(context=context), self.assertRaises(ValueError):
                assess_observation('arbitrary', {**self.observation(), 'research_context': context})

    def test_role_terms_are_literal_even_when_they_contain_regex_syntax(self):
        observation = self.observation()
        observation['research_context']['role_terms'] = ['C++', 'Especialista .*']
        observation['documents'][0]['pages'][0]['text'] = (
            'EDITAL 1/2026 DE ABERTURA DE INSCRIÇÕES. Concurso público. '
            'Cargo: Desenvolvedor C++. Regime celetista.')
        self.assertTrue(assess_observation('arbitrary', observation)['auto_publish'])
        observation['documents'][0]['pages'][0]['text'] = (
            'EDITAL 1/2026 DE ABERTURA DE INSCRIÇÕES. Concurso público. '
            'Cargo: Especialista Administrativo. Regime celetista.')
        result = assess_observation('arbitrary', observation)
        self.assertEqual(result['fields']['role_status'], 'unconfirmed')
