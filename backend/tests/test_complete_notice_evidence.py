import json
import unittest
from datetime import date
from pathlib import Path

from app.assessment import assess_observation, automatic_opportunity
from app.notice_details import document_notice_matches, notice_identifier, notice_issuer
from research_fixtures import configured_observation


class CompleteNoticeEvidenceTest(unittest.TestCase):
    def test_federal_education_center_is_recognized_without_role_filter(self):
        document = {'url': 'https://institution.example.org/edital.pdf', 'pages': [
            {'page': 1, 'text': 'O Centro Federal de Educação Tecnológica de Estado Exemplo torna público o concurso para Contador.'}]}
        self.assertEqual(notice_issuer(document)['name'], 'Centro Federal de Educação Tecnológica de Estado Exemplo')

    def assess(self, text, source='bh', kind='edital', page_two=None):
        pages = [{'page': 1, 'text': text}]
        if page_two:
            pages.append({'page': 2, 'text': page_two})
        observation = {'title': 'Edital', 'institution': 'Prefeitura de Belo Horizonte',
            'url': 'https://prefeitura.pbh.gov.br/concurso', 'documents': [
                {'url': 'https://prefeitura.pbh.gov.br/edital.pdf', 'kind': kind, 'status': 'extracted',
                 'media_type': 'application/pdf', 'sha256': 'original', 'pages': pages}]}
        observation = configured_observation(observation, role='gazette' if source == 'mg' else 'institution')
        return assess_observation(source, observation, date(2026, 10, 31))

    def opening(self, job='Cargo: Técnico de Informática', regime='Regime estatutário'):
        return 'EDITAL Nº 1/2026 DE ABERTURA DE INSCRIÇÕES\nConcurso público.\n' + job + '\n' + regime

    def test_real_full_notices_recover_roles_regime_and_locations_without_display_snippets(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures' / 'official_notice_pages.json').read_text())
        for name in ('trt3', 'mpmg', 'prodabel', 'emater'):
            with self.subTest(name=name):
                fixture = fixtures[name]
                document = fixture['document']
                document['evidence'] = [{'page': 1, 'passage': 'Trecho de apresentação sem todos os campos.'}]
                observation = {'title': 'Concurso ' + name, 'institution': fixture['institution'],
                               'url': fixture['url'], 'documents': [document]}
                observation.update({key: fixture[key] for key in ('jurisdiction_hint', 'caderno') if key in fixture})
                observation = configured_observation(observation, 'federal' if name == 'trt3' else 'state')
                result = assess_observation(fixture['source'], observation, date(2026, 10, 31))
                # A statute number alone cannot establish its legal regime without an explicit definition.
                if name == 'trt3':
                    self.assertEqual(result['fields']['regime'], 'unknown')
                    self.assertIn('regime', result['missing'])
                else:
                    self.assertTrue(result['auto_publish'], result['missing'])
                self.assertEqual(result['fields']['role_status'], 'confirmed_it')
                self.assertTrue(result['details']['it_roles'])
                self.assertTrue(all(entry['source_url'] == document['url'] for entry in result['evidence']['role_status']))
                if name == 'trt3':
                    self.assertEqual(result['fields']['workplace'], 'MG')
                    self.assertEqual(result['fields']['regime'], 'unknown')
                    self.assertEqual(result['details']['notice_id'], '01/2022')
                if name == 'emater':
                    self.assertEqual(result['fields']['regime'], 'clt')
                    self.assertEqual(result['details']['banca']['name'], 'FUNDEP')
                    self.assertEqual(result['details']['it_roles'][0]['title'], 'Analista de Sistemas I')
                    self.assertTrue(result['details']['diary_origin']['act_url'].endswith('#ato-2273161'))
                    observation.update(id=1, assessment=result, title='Resultado dos recursos contra a isenção')
                    item = automatic_opportunity(fixture['source'], observation)
                    self.assertEqual(item.title, fixture['institution'] + ' — Edital 01/2026')

    def test_syllabus_labor_law_cannot_establish_the_employment_regime(self):
        result = self.assess(self.opening(regime=''), page_two='CONHECIMENTOS ESPECÍFICOS\nDireito do trabalho: Consolidação das Leis do Trabalho.')
        self.assertEqual(result['fields']['regime'], 'unknown')
        self.assertFalse(result['auto_publish'])

    def test_previous_employment_proof_cannot_make_a_bare_law_number_statutory(self):
        result = self.assess(self.opening(regime='Os aprovados terão sua relação de trabalho regida pela Lei Municipal nº 7.169/1996.'),
            page_two='A comprovação de experiência profissional será feita: a) Para o trabalho desempenhado em regime celetista, mediante CTPS; b) Para o trabalho desempenhado em regime estatutário, mediante certidão.')
        self.assertEqual(result['fields']['regime'], 'unknown')
        self.assertFalse(result['auto_publish'])

    def test_it_qualifications_for_a_different_job_do_not_establish_an_it_vacancy(self):
        for job in ('Cargo: Técnico Administrativo.\nRequisitos: conclusão de curso Técnico em Informática ou Administração.',
                    'Cargo: Analista de Administração — Formação em Tecnologia da Informação ou Ciências Contábeis.'):
            with self.subTest(job=job):
                result = self.assess(self.opening(job))
                self.assertEqual(result['fields']['role_status'], 'unconfirmed')
                self.assertFalse(result['auto_publish'])

    def test_exam_convocation_is_not_an_opening_notice(self):
        result = self.assess('EDITAL DE CONVOCAÇÃO PARA PROVAS\nO Município torna pública a realização das provas do concurso público para o cargo de Técnico de Informática, regime estatutário.')
        self.assertIn('opening_notice', result['missing'])
        self.assertFalse(result['auto_publish'])

    def test_a_pdf_word_split_does_not_hide_an_explicit_opening(self):
        result = self.assess('EDITAL Nº 01/2017\nA Câmara Municipal torna pú blico a realização de Concurso Público.\n'
            'Cargo: Analista de Tecnologia da Informação.\nO regime jurídico aplicado aos servidores da CMBH é o estatutário, contido nas Leis Municipais.')
        self.assertEqual(result['fields']['regime'], 'statutory')
        self.assertTrue(result['auto_publish'])

    def test_a_filename_cannot_override_an_authorization_act(self):
        result = self.assess('PORTARIA DE AUTORIZAÇÃO\nArt. 1º Fica autorizada a realização de concurso público para provimento de cargos efetivos.')
        self.assertEqual(result['fields']['status'], 'authorized')
        self.assertEqual(result['category'], 'unconfirmed')

    def test_linked_complete_mg_opening_pdf_does_not_need_a_diary_page_boundary(self):
        result = self.assess(self.opening(), source='mg')
        self.assertTrue(result['auto_publish'])
        self.assertNotIn('act_boundary', result['missing'])

    def test_missing_registration_date_is_disclosed_without_hiding_a_qualified_opening(self):
        result = self.assess(self.opening())
        self.assertTrue(result['auto_publish'])
        self.assertIsNone(result['fields']['registration_deadline'])
        self.assertEqual(result['unknown_fields'], ['registration_deadline'])

    def test_an_older_edital_from_an_institution_archive_cannot_replace_the_diary_contest(self):
        fixtures = json.loads((Path(__file__).parent / 'fixtures' / 'official_notice_pages.json').read_text())
        fixture = fixtures['emater_previous_notice']
        observation = {'title': 'EMATER', 'institution': fixture['institution'], 'url': fixture['url'],
            'jurisdiction_hint': 'MG', 'caderno': 'Diário do Executivo', 'documents': [fixture['document']],
            'notice_identifiers': [{'identifier': '01/2026'}],
            'diary_origin': {'act_isolated': True, 'act_url': fixture['url']}}
        observation = configured_observation(observation, 'state', 'gazette')
        result = assess_observation('mg', observation)
        self.assertFalse(result['auto_publish'])
        self.assertIn('contest_identity', result['missing'])
        self.assertEqual(result['details']['notice_id'], '001/2015')
        observation['documents'] = [fixtures['emater']['document']]
        observation['notice_identifiers'] = [{'identifier': '1/2026'}]
        self.assertTrue(assess_observation('mg', observation)['auto_publish'])

    def test_a_collector_quarantine_cannot_be_published_as_the_current_contest(self):
        fixture = json.loads((Path(__file__).parent / 'fixtures' / 'official_notice_pages.json').read_text())['emater']
        observation = {'title': 'EMATER', 'institution': fixture['institution'], 'url': fixture['url'],
            'jurisdiction_hint': 'MG', 'caderno': 'Diário do Executivo',
            'documents': [{**fixture['document'], 'relationship': 'unassociated'}]}
        observation = configured_observation(observation, 'state', 'gazette')
        result = assess_observation('mg', observation)
        self.assertFalse(result['auto_publish'])
        self.assertIn('contest_identity', result['missing'])

    def test_malformed_notice_identity_inputs_are_rejected_at_the_boundary(self):
        for pages in (None, 'invalid', [{'text': 123}]):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                notice_identifier({'pages': pages})
        with self.assertRaises(ValueError):
            document_notice_matches({'diary_origin': {'act_isolated': True}, 'notice_identifiers': 'invalid'}, {})

    def test_ampla_concorrencia_ac_is_not_a_workplace_in_acre(self):
        result = self.assess(self.opening() + '\nVagas para os cargos: AC 3 PcD 1.')
        self.assertIsNone(result['fields']['workplace'])


if __name__ == '__main__':
    unittest.main()
