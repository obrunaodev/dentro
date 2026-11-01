import unittest
from datetime import date

from app.assessment import ASSESSMENT_VERSION, assess_observation, automatic_opportunity
from app.assessment import automatic_id, observation_identity, publication_identity
from research_fixtures import configured_observation


class EvidenceAssessmentTest(unittest.TestCase):
    def setUp(self):
        self.today = date(2026, 10, 31)
        self.observation = configured_observation({'id': 12, 'title': 'PRODABEL Concurso 1/2026',
                            'institution': 'Prefeitura de Belo Horizonte',
                            'url': 'https://prefeitura.pbh.gov.br/prodabel/concurso',
                            'documents': [self.document()]})

    def document(self):
        return {'url': 'https://prefeitura.pbh.gov.br/edital.pdf', 'status': 'extracted', 'kind': 'edital',
                'evidence': [
                    {'passage': 'Concurso Público', 'page': 1},
                    {'passage': 'Cargo: Analista de Tecnologia da Informação', 'page': 2},
                    {'passage': 'Empregados regidos pela CLT', 'page': 1},
                    {'passage': 'Inscrições até 17/11/2026', 'page': 3}]}

    def assess(self, source='bh'):
        return assess_observation(source, self.observation, self.today)

    def test_single_official_document_can_publish_with_page_citations(self):
        result = self.assess()
        self.assertTrue(result['auto_publish'])
        self.assertEqual(result['category'], 'confirmed')
        self.assertEqual(result['fields']['registration_deadline'], '2026-11-17')
        self.assertEqual(result['fields']['regime'], 'clt')
        self.assertEqual(result['evidence']['role_status'][0]['page'], 2)
        self.observation['assessment'] = result
        item = automatic_opportunity('bh', self.observation)
        self.assertEqual(item.verification, 'automatic_evidence')
        self.assertEqual(item.observation_id, 12)
        self.assertEqual(item.id, automatic_opportunity('bh', self.observation).id)

    def test_it_classification_waits_for_complete_extraction(self):
        self.observation['documents'][0]['status'] = 'extracted_partial'
        result = self.assess()
        self.assertFalse(result['auto_publish'])
        self.assertEqual(result['category'], 'review')
        self.assertIn('official_document', result['missing'])

    def test_partial_evidence_from_different_documents_is_not_combined(self):
        first, second = self.document(), self.document()
        first['evidence'] = first['evidence'][:2]
        second['evidence'] = second['evidence'][2:]
        self.observation['documents'] = [first, second]
        result = self.assess()
        self.assertFalse(result['auto_publish'])
        self.assertEqual(result['category'], 'review')

    def test_federal_workplace_requires_it_role_linkage(self):
        self.observation['institution'] = 'Ministério da Gestão'
        self.observation['source_definition']['jurisdiction'] = 'federal'
        self.observation['source_definition']['geography']['jurisdiction'] = 'federal'
        result = self.assess('dou')
        self.assertIn('workplace', result['missing'])
        evidence = self.observation['documents'][0]['evidence']
        evidence.append({'passage': 'Lotação: Brasília/DF', 'page': 2})
        self.assertIn('role_workplace_link', self.assess('dou')['missing'])
        evidence[-1]['passage'] = 'Cargo: Analista de Tecnologia da Informação; lotação: Brasília/DF'
        self.assertTrue(self.assess('dou')['auto_publish'])

    def test_federal_regions_are_personalized_and_temporary_selections_are_excluded(self):
        self.observation['institution'] = 'Universidade Federal de São Paulo'
        self.observation['source_definition']['jurisdiction'] = 'federal'
        self.observation['source_definition']['geography']['jurisdiction'] = 'federal'
        self.observation['documents'][0]['evidence'].append({
            'passage': 'Cargo: Analista de Tecnologia da Informação; lotação: SP', 'page': 2})
        self.assertEqual(self.assess('dou')['category'], 'confirmed')
        self.observation['documents'][0]['evidence'].append({
            'passage': 'Processo Seletivo Simplificado para contratação temporária', 'page': 1})
        self.assertEqual(self.assess()['category'], 'excluded')

    def test_mgi_authorization_keeps_role_and_workplace_uncertainty(self):
        self.observation.update(documents=[], institution='Órgão', sheet='Autorizações', row='12',
                                workbook_url='https://www.gov.br/gestao/autorizacoes.xlsx',
                                excerpt='Cargos: não informado. Tipo: Concurso Público.')
        self.observation['source_definition'] = {'jurisdiction': 'federal', 'role': 'authorization'}
        result = self.assess('mgi')
        self.assertTrue(result['auto_publish'])
        self.assertEqual(result['category'], 'unconfirmed')
        self.assertEqual(result['fields']['status'], 'authorized')
        self.assertEqual(result['fields']['role_status'], 'unconfirmed')
        self.assertIsNone(result['fields']['workplace'])
        self.assertEqual(result['evidence']['selection_kind'][0]['source_url'], self.observation['workbook_url'])

    def test_official_act_identity_is_independent_of_collection_job_and_workbook_row(self):
        observation = {'url': 'https://www.in.gov.br/web/dou/-/portaria-a',
                       'workbook_url': 'https://www.gov.br/gestao/autorizacoes.xlsx', 'sheet': 'Autorizações', 'row': '2'}
        self.assertEqual(publication_identity(observation), (observation['url'],))
        self.assertEqual(automatic_id('first-user-query', observation), automatic_id('second-user-query', observation))
        self.assertNotEqual(observation_identity('first-user-query', observation),
                            observation_identity('second-user-query', observation))

    def test_workbook_rows_have_distinct_publication_ids_across_shared_queries(self):
        observation = {'url': 'https://official.example/authorization.xlsx',
                       'workbook_url': 'https://official.example/authorization.xlsx', 'sheet': 'Atos', 'row': 9}
        self.assertEqual(publication_identity(observation), (observation['url'], 'Atos', '9'))
        self.assertEqual(automatic_id('alice-query', observation), automatic_id('bob-query', observation))
        self.assertEqual(automatic_id('alice-query', observation), automatic_id('alice-query', {**observation, 'row': '9'}))
        self.assertNotEqual(automatic_id('alice-query', observation), automatic_id('alice-query', {**observation, 'row': 10}))
        self.assertNotEqual(automatic_id('alice-query', observation), automatic_id('alice-query', {**observation, 'sheet': 'Outra'}))

    def test_old_registration_is_closed_and_ambiguous_deadline_needs_review(self):
        evidence = self.observation['documents'][0]['evidence']
        evidence[-1]['passage'] = 'Inscrições até 17/11/2024'
        result = self.assess()
        self.assertTrue(result['auto_publish'])
        self.assertEqual(result['fields']['status'], 'closed')
        evidence.append({'passage': 'Inscrições até 19/11/2026', 'page': 4})
        self.assertIn('registration_deadline', self.assess()['unknown_fields'])

    def test_role_in_syllabus_alone_needs_review(self):
        self.observation['documents'][0]['evidence'][1]['passage'] = 'Bibliografia do Analista de Tecnologia da Informação'
        self.assertIn('role_status', self.assess()['missing'])

    def test_central_gazette_third_parties_do_not_prove_state_scope(self):
        self.observation['source_definition'] = {'role': 'gazette', 'jurisdiction': 'state', 'mixed_jurisdictions': True}
        self.assertIn('jurisdiction', self.assess('mg')['missing'])
        self.observation['geography'] = {'jurisdiction': 'state'}
        self.assertIn('act_boundary', self.assess('mg')['missing'])
        self.observation['documents'][0]['act_isolated'] = True
        self.assertEqual(self.assess('mg')['category'], 'confirmed')

    def test_dedicated_institution_scope_is_metadata_and_never_source_id(self):
        self.assertEqual(self.assess('tjmg')['category'], 'confirmed')
        self.assertEqual(self.assess('cmbh')['fields']['jurisdiction'], 'municipal')
        self.observation['source_definition'] = {'jurisdiction': 'federal'}
        self.assertIn('workplace', self.assess('trt3')['missing'])
        self.observation['source_definition'] = {'jurisdiction': 'municipal', 'role': 'history'}
        self.assertEqual(self.assess('trt2_similar')['category'], 'excluded')

    def test_dom_edition_cannot_take_identity_from_linked_bank_notice(self):
        self.observation['source_definition']['role'] = 'gazette'
        self.observation['title'] = 'Diário Oficial de Belo Horizonte — edição 7615'
        result = self.assess('bh_dom')
        self.assertFalse(result['auto_publish'])
        self.assertIn('act_boundary', result['missing'])

    def test_institution_index_cannot_combine_different_contests_for_automatic_publication(self):
        self.observation['documents'] = [{'url': 'https://example.org/concursos', 'status': 'extracted',
                                        'evidence': [
                                            {'page': None, 'passage': 'Edital antigo. Cargo de Analista de Tecnologia da Informação. Concurso público. Regime celetista.'},
                                            {'page': None, 'passage': 'Outro concurso de eletricista. As inscrições estarão abertas até 15/12/2026.'}]}]
        result = self.assess('cemig')
        self.assertFalse(result['auto_publish'])
        self.assertIn('single_contest_document', result['missing'])

    def test_question_pdfs_never_establish_catalog_eligibility(self):
        self.observation['documents'][0]['kind'] = 'exam'
        self.assertFalse(self.assess()['auto_publish'])
        self.observation['documents'][0]['kind'] = 'edital'
        self.observation['source_definition']['role'] = 'history'
        self.assertFalse(self.assess('history')['auto_publish'])

    def test_scanned_or_unavailable_document_needs_review(self):
        self.observation['documents'][0]['status'] = 'needs_ocr'
        self.assertEqual(self.assess()['missing'], ['official_document'])

    def test_search_excerpt_identifies_candidates_without_automatic_publication(self):
        self.observation.update(documents=[], excerpt='Concurso Público. Cargo: Analista de TI. Regime celetista. Inscrições até 17/11/2026')
        result = self.assess()
        self.assertEqual(result['fields']['role_status'], 'confirmed_it')
        self.assertIn('full_official_document', result['missing'])
        self.assertFalse(result['auto_publish'])

    def test_real_prodabel_wrapped_clt_and_portuguese_date_range(self):
        evidence = self.observation['documents'][0]['evidence']
        evidence[2]['passage'] = ('1.5 O regime jurídico no qual serão contratados os candidatos aprovados '
                                 'e classificados será o da Consolidação\ndas Leis do Trabalho – CLT.')
        evidence[3]['passage'] = ('3.1 As inscrições se realizarão exclusivamente via internet, das 16h00min '
                                 'do dia 7 de maio de 2024 às 16h00min\ndo dia 6 de junho de 2024, '
                                 'no site www.institutoconsulplan.org.br.\n3.2 O valor da taxa de inscrição será de R$ 120,00.')
        evidence.append({'page': 3, 'passage': '3. DAS INSCRIÇÕES NO CONCURSO PÚBLICO\n3.1 As inscrições se realizarão exclusivamente via internet, das 16h00min do dia 7 de maio de 2024 às 16h00min'})
        result = self.assess()
        self.assertTrue(result['auto_publish'])
        self.assertEqual(result['fields']['regime'], 'clt')
        self.assertEqual(result['fields']['registration_deadline'], '2024-06-06')
        self.assertEqual(result['fields']['status'], 'closed')

    def test_portuguese_deadline_ambiguity_and_administrative_dates_need_review(self):
        evidence = self.observation['documents'][0]['evidence']
        evidence[3]['passage'] = 'Inscrições até 6 de junho de 2024.'
        evidence.append({'page': 4, 'passage': 'Inscrições até 10 de junho de 2024.'})
        self.assertIn('registration_deadline', self.assess()['unknown_fields'])
        evidence.pop()
        evidence[3]['passage'] = ('Poderão imprimir novo documento até o primeiro dia útil posterior ao '
                                 'encerramento das inscrições (7 de junho de 2024).')
        self.assertIn('registration_deadline', self.assess()['unknown_fields'])
        evidence[3]['passage'] = 'A isenção da taxa de inscrição deverá ser solicitada no período de 7 de maio de 2024 até 10 de maio de 2024.'
        self.assertIn('registration_deadline', self.assess()['unknown_fields'])
        evidence[3]['passage'] = 'Inscrições até 31 de fevereiro de 2026.'
        self.assertIn('registration_deadline', self.assess()['unknown_fields'])

    def test_pbh_2022_incidental_coordination_permission_does_not_authorize_a_future_contest(self):
        self.observation['title'] = 'Planejamento/Gestão de Pessoas - Edital Nº 02/2022 - Concurso Público'
        self.observation['documents'][0]['media_type'] = 'application/pdf'
        self.observation['documents'][0]['evidence'] = [
            {'passage': 'Concurso Público para provimento do cargo público efetivo de Analista de Políticas Públicas — especialidades Serviço Social e Psicologia', 'page': 1},
            {'passage': 'autorizada pela Coordenação deste concurso público.', 'page': 13}]
        result = self.assess()
        self.assertEqual(result['fields']['status'], 'published')
        self.assertEqual(result['fields']['role_status'], 'unconfirmed')
        self.assertEqual(result['category'], 'review')
        self.assertFalse(result['auto_publish'])
        self.assertIn('role_status', result['missing'])
        self.assertNotIn('authorization', result['evidence'])
        self.observation['documents'][0]['evidence'].append({
            'passage': 'Período de inscrições: 20/07/2022 às 23h59 do dia 19/08/2022.', 'page': 5})
        expired = self.assess()
        self.assertEqual(expired['fields']['registration_deadline'], '2022-08-19')
        self.assertEqual(expired['fields']['status'], 'closed')
        self.assertFalse(expired['auto_publish'])
        self.assertEqual(expired['version'], ASSESSMENT_VERSION)

    def test_operative_future_contest_authorization_preserves_unconfirmed_it_roles(self):
        self.observation['documents'][0].update(kind='notice', url='https://prefeitura.pbh.gov.br/portaria.pdf',
            evidence=[{'page': 1, 'passage': 'Art. 1º Fica autorizada a realização de concurso público para provimento de cargos efetivos da Prefeitura de Belo Horizonte.'}])
        result = self.assess()
        self.assertEqual(result['fields']['status'], 'authorized')
        self.assertEqual(result['fields']['role_status'], 'unconfirmed')
        self.assertEqual(result['category'], 'unconfirmed')
        self.assertTrue(result['auto_publish'])
        self.assertEqual(result['evidence']['authorization'][0]['page'], 1)

    def test_operative_authorization_can_name_the_institution_before_the_action(self):
        self.observation['documents'][0].update(kind='notice', url='https://prefeitura.pbh.gov.br/portaria.pdf',
            evidence=[{'page': 1, 'passage': 'Art. 1º Fica autorizado o Município de Belo Horizonte a realizar concurso público para provimento de cargos efetivos.'}])
        self.assertTrue(self.assess()['auto_publish'])
        self.assertEqual(self.assess()['fields']['status'], 'authorized')

    def test_opened_edital_outranks_authorization_cited_in_its_text(self):
        evidence = self.observation['documents'][0]['evidence']
        evidence[1]['passage'] = 'Cargo: Assistente Social e Psicólogo'
        evidence.append({'page': 1, 'passage': 'Portaria anterior: Art. 1º Fica autorizada a realização de concurso público para provimento de cargos efetivos.'})
        result = self.assess()
        self.assertEqual(result['fields']['status'], 'published')
        self.assertEqual(result['category'], 'review')
        self.assertFalse(result['auto_publish'])
        evidence[-2]['passage'] = 'Inscrições até 17/11/2022'
        self.assertEqual(self.assess()['fields']['status'], 'closed')

    def test_negated_or_revoked_authorization_does_not_create_an_upcoming_opportunity(self):
        self.observation['documents'][0].update(kind='notice', url='https://prefeitura.pbh.gov.br/portaria.pdf')
        for text in ('Não fica autorizada a realização de concurso público.',
                     'Torna sem efeito a portaria. Art. 1º Fica autorizada a realização de concurso público.'):
            self.observation['documents'][0]['evidence'] = [{'page': 1, 'passage': text}]
            self.assertFalse(self.assess()['auto_publish'])
            self.assertNotEqual(self.assess()['fields']['status'], 'authorized')


if __name__ == '__main__':
    unittest.main()
