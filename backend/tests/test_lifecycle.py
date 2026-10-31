import json
import unittest
from research_fixtures import configured_observation
from datetime import date, datetime
from pathlib import Path

from app.assessment import assess_observation, automatic_opportunity
from app.lifecycle import BRAZIL, lifecycle_for_observation, refresh_lifecycle
from app.notice_details import document_notice_matches
from app.official_context import official_documents


class ContestLifecycleTest(unittest.TestCase):
    def document(self, text, suffix='opening', kind='edital'):
        return {'url': f'https://www.gov.br/concurso/{suffix}.pdf', 'status': 'extracted',
                'kind': kind, 'media_type': 'application/pdf', 'pages': [{'page': 1, 'text': text}]}

    def lifecycle(self, text, now=date(2026, 10, 31), status='published', related=()):
        document = self.document(text)
        return lifecycle_for_observation({'documents': [document, *related]}, document, status, now=now)

    def test_authorized_and_published_are_separate_even_without_registration_dates(self):
        authorized = self.lifecycle('Portaria. Autoriza a realização de concurso público.', status='authorized')
        published = self.lifecycle('Edital 01/2026. Concurso público para provimento de cargos.')
        self.assertEqual(authorized['stage'], 'authorized')
        self.assertEqual(authorized['unknown_fields'], [])
        self.assertEqual(published['stage'], 'published')
        self.assertEqual(published['unknown_fields'], ['registration_opening', 'registration_deadline'])

    def test_registration_clock_obeys_brasilia_time_and_same_day_closing_hour(self):
        text = 'Edital 01/2026. Período de inscrições: das 9h do dia 30/09/2026 às 17h do dia 30/10/2026.'
        stages = []
        for at in ('2026-09-30T08:59:00-03:00', '2026-09-30T09:00:00-03:00',
                   '2026-10-30T16:59:00-03:00', '2026-10-30T17:01:00-03:00'):
            stages.append(self.lifecycle(text, datetime.fromisoformat(at))['stage'])
        self.assertEqual(stages, ['published', 'registration_open', 'registration_open', 'registration_closed'])
        utc = self.lifecycle(text, datetime.fromisoformat('2026-10-30T20:01:00+00:00'))
        self.assertEqual(utc['stage'], 'registration_closed')
        self.assertEqual(utc['registration_closes_at'], '2026-10-30T17:00:00-03:00')

    def test_date_only_deadline_is_inclusive_and_does_not_imply_registration_already_open(self):
        item = {'status': 'published', 'registration_deadline': '2026-10-31'}
        on_day = refresh_lifecycle(item, datetime(2026, 10, 31, 23, 59, 58, tzinfo=BRAZIL))
        next_day = refresh_lifecycle(item, datetime(2026, 11, 1, 0, 0, tzinfo=BRAZIL))
        self.assertEqual(on_day['stage'], 'published')
        self.assertEqual(next_day['stage'], 'registration_closed')
        self.assertEqual(on_day['registration_closes_at'], '2026-10-31T23:59:59-03:00')
        self.assertEqual(next_day['as_of'], '2026-11-01')

    def test_real_emater_registration_page_preserves_both_times_and_page_citation(self):
        document = json.loads((Path(__file__).parent / 'fixtures/lifecycle_emater_registration.json').read_text())
        result = lifecycle_for_observation({'documents': [document]}, document, 'published',
                                          now=datetime(2026, 10, 30, 16, 59, tzinfo=BRAZIL))
        self.assertEqual(result['registration_opens_at'], '2026-09-30T09:00:00-03:00')
        self.assertEqual(result['registration_closes_at'], '2026-10-30T17:00:00-03:00')
        self.assertEqual(result['stage'], 'registration_open')
        citation = result['evidence']['registration_deadline'][0]
        self.assertEqual(citation['page'], 8)
        self.assertEqual(citation['source_url'], document['url'])
        self.assertIn('30 de outubro de 2026', citation['passage'])

    def test_real_emater_schedule_keeps_the_exam_date_separate_from_later_table_activities(self):
        document = json.loads((Path(__file__).parent / 'fixtures/lifecycle_emater_schedule.json').read_text())
        result = lifecycle_for_observation({'documents': [document]}, document, 'published', now=date(2026, 10, 31))
        self.assertEqual(result['exam_date'], '2026-11-29')
        self.assertEqual(result['evidence']['exam_schedule'][0]['source_url'], document['url'])
        self.assertEqual(result['evidence']['exam_schedule'][0]['page'], 1)
        self.assertFalse(result['exam_completion_unconfirmed'])
        self.assertFalse(result['exam_completion_confirmed'])

    def test_real_emater_opening_and_schedule_do_not_mix_law_isenção_or_private_area_dates(self):
        directory = Path(__file__).parent / 'fixtures'
        opening = json.loads((directory / 'lifecycle_emater_registration.json').read_text())
        schedule = json.loads((directory / 'lifecycle_emater_schedule.json').read_text())
        result = lifecycle_for_observation({'documents': [opening, schedule]}, opening, 'published', now=date(2026, 10, 31))
        self.assertEqual(result['stage'], 'registration_closed')
        self.assertEqual(result['registration_opens_at'], '2026-09-30T09:00:00-03:00')
        self.assertEqual(result['registration_closes_at'], '2026-10-30T17:00:00-03:00')
        self.assertEqual(result['exam_date'], '2026-11-29')
        self.assertEqual(result['conflicts'], [])

    def test_general_html_cannot_supply_lifecycle_facts_from_incidental_matching_notice_numbers(self):
        opening = 'EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES.\nPeríodo de inscrições: 01/10/2026 a 30/11/2026.'
        home = self.document('EDITAL 01/2026. Período de inscrições: 01/01/2015 a 01/02/2015.', 'bank-home')
        home.update(url='https://www.gestaodeconcursos.com.br/', media_type='text/html')
        result = self.lifecycle(opening, related=[home])
        self.assertEqual(result['stage'], 'registration_open')
        self.assertEqual(result['registration_closes_at'], '2026-11-30T23:59:59-03:00')
        self.assertEqual(result['conflicts'], [])

    def test_wrapped_exam_activity_uses_its_own_row_and_not_the_following_publication_date(self):
        text = ('Aplicação das provas\nobjetivas\n29/11/2026\n'
                'Divulgação dos gabaritos 01/12/2026')
        self.assertEqual(self.lifecycle(text)['exam_date'], '2026-11-29')
        missing = 'Aplicação das provas objetivas\nDivulgação dos gabaritos 01/12/2026'
        self.assertIsNone(self.lifecycle(missing)['exam_date'])

    def test_real_selected_official_pages_supply_literal_exam_dates_and_citations(self):
        path = Path(__file__).parent / 'fixtures/lifecycle_official_exam_schedules.json'
        for case in json.loads(path.read_text()):
            with self.subTest(opportunity=case['opportunity_id']):
                document = case['document']
                result = lifecycle_for_observation({'documents': [document]}, document, 'published',
                                                  now=date(2026, 10, 31))
                self.assertEqual(result['exam_date'], case['expected_exam_date'])
                self.assertEqual(result['stage'], 'registration_closed')
                self.assertFalse(result['exam_completion_confirmed'])
                self.assertEqual(result['conflicts'], [])
                citation = result['evidence']['exam_schedule'][0]
                self.assertEqual(citation['source_url'], document['url'])
                self.assertEqual(citation['page'], document['pages'][0]['page'])

    def test_verbal_exam_schedule_rejects_negation_law_and_later_publication_dates(self):
        texts = ('As provas objetivas não serão realizadas no dia 20/10/2026.',
                 'As provas objetivas serão adiadas para o dia 20/10/2026.',
                 'As provas objetivas serão realizadas conforme a Lei de 20/10/2026.',
                 'As provas objetivas serão realizadas em local a ser divulgado no dia 20/10/2026.',
                 'As provas objetivas serão realizadas em local posterior. '
                 'A divulgação dos locais ocorrerá no dia 20/10/2026.',
                 'Não haverá aplicação das provas objetivas no dia 20/10/2026.')
        for text in texts:
            with self.subTest(text=text):
                self.assertIsNone(self.lifecycle(text)['exam_date'])

    def test_exam_table_stops_before_subsection_and_publication_dates(self):
        header = 'Data, duração, turno de realização das provas\nCargo Data Turno Duração\n'
        for tail in ('11.2. A divulgação dos resultados ocorrerá em 23/10/2026.',
                     'Divulgação dos gabaritos em 23/10/2026.'):
            with self.subTest(tail=tail):
                self.assertIsNone(self.lifecycle(header + tail)['exam_date'])
                self.assertEqual(self.lifecycle(header + 'Analista 20/10/2026 Manhã 4h\n' + tail)['exam_date'],
                                 '2026-10-20')

    def test_distinct_exam_table_dates_remain_ambiguous(self):
        text = ('Data, duração, turno de realização das provas\nCargo Data Turno Duração\n'
                'Analista 20/10/2026 Manhã 4h\nTécnico 21/10/2026 Tarde 4h\n')
        result = self.lifecycle(text)
        self.assertIsNone(result['exam_date'])
        self.assertIn('exam_schedule', result['conflicts'])
        self.assertEqual(result['exam_dates'], ['2026-10-20', '2026-10-21'])
        self.assertEqual(result['stage'], 'registration_closed')

    def test_future_verbal_exam_date_does_not_advance_the_stage(self):
        result = self.lifecycle('As provas objetivas serão realizadas no dia 20 de novembro de 2026.')
        self.assertEqual(result['exam_date'], '2026-11-20')
        self.assertEqual(result['stage'], 'published')

    def test_isencao_payment_and_registration_results_do_not_supply_registration_dates(self):
        for text in ('Período de isenção da taxa de inscrição: 01/09/2026 a 10/09/2026.',
                     'Pagamento da taxa de inscrição até 10/09/2026.',
                     'Resultado das inscrições deferidas: 10/09/2026.',
                     'Recurso contra homologação das inscrições: 10/09/2026 a 12/09/2026.'):
            with self.subTest(text=text):
                result = self.lifecycle(text)
                self.assertEqual(result['stage'], 'published')
                self.assertIsNone(result['registration_opens_at'])
                self.assertIsNone(result['registration_closes_at'])

    def test_conflicting_dates_remain_unknown_instead_of_choosing_a_convenient_deadline(self):
        text = ('1.1. Inscrições até 30/10/2026.\n'
                '1.2. Inscrições até 30/11/2026.')
        result = self.lifecycle(text)
        self.assertIsNone(result['registration_closes_at'])
        self.assertEqual(result['stage'], 'published')

    def test_conflicting_dates_block_the_legacy_deadline_fallback_and_closed_status(self):
        document = self.document('1.1. Inscrições até 30/10/2026.\n1.2. Inscrições até 30/11/2026.')
        result = lifecycle_for_observation({'documents': [document]}, document, 'closed',
                                          registration_deadline='2026-10-30', now=date(2026, 10, 31))
        self.assertEqual(result['stage'], 'published')
        self.assertIsNone(result['registration_closes_at'])
        self.assertIn('registration_deadline', result['conflicts'])

    def test_an_explicit_hour_refines_a_matching_date_only_deadline(self):
        document = self.document('1.1. Inscrições até 30/11/2026.\n1.2. Inscrições até 30/11/2026 às 17h.')
        result = lifecycle_for_observation({'documents': [document]}, document, 'published', now=date(2026, 10, 31))
        self.assertEqual(result['registration_closes_at'], '2026-11-30T17:00:00-03:00')
        self.assertEqual(result['conflicts'], [])

    def test_past_exam_date_establishes_exam_completed_without_manufacturing_completion_evidence(self):
        result = self.lifecycle('Aplicação das provas objetivas: 20/10/2026.')
        self.assertEqual(result['exam_date'], '2026-10-20')
        self.assertEqual(result['stage'], 'registration_closed')
        self.assertEqual(result['basis'], 'elapsed_exam_date')
        self.assertFalse(result['exam_completion_confirmed'])
        self.assertFalse(result['finalization_confirmed'])
        self.assertFalse(result['exam_completion_unconfirmed'])
        self.assertEqual(result['evidence']['exam_completion'], [])

    def test_exam_stage_changes_after_exam_day_ends_in_brasilia(self):
        item = {'status': 'closed', 'lifecycle': {'exam_date': '2026-10-31'}}
        for at, expected in [('2026-10-30T23:59:59-03:00', 'registration_closed'),
                             ('2026-10-31T23:59:59-03:00', 'registration_closed'),
                             ('2026-11-01T02:59:59+00:00', 'registration_closed'),
                             ('2026-11-01T03:00:00+00:00', 'registration_closed')]:
            with self.subTest(at=at):
                result = refresh_lifecycle(item, datetime.fromisoformat(at))
                self.assertEqual(result['stage'], expected)
        self.assertEqual(item['lifecycle'], {'exam_date': '2026-10-31'})
        self.assertEqual(refresh_lifecycle({'status': 'closed'}, date(2026, 11, 1))['stage'], 'registration_closed')

    def test_homologation_outranks_elapsed_exam_date_and_registration_warnings(self):
        facts = {'exam_date': '2026-10-20', 'schedule_interrupted': True,
                 'conflicts': ['registration_deadline']}
        item = {'status': 'closed', 'lifecycle': facts}
        self.assertEqual(refresh_lifecycle(item, date(2026, 10, 31))['stage'], 'registration_closed')
        facts['finalization_confirmed'] = True
        result = refresh_lifecycle(item, date(2026, 10, 31))
        self.assertEqual(result['stage'], 'finalized')
        self.assertEqual(result['basis'], 'official_final_homologation')
        facts['exam_date'] = None
        self.assertEqual(refresh_lifecycle(item, date(2026, 10, 31))['stage'], 'finalized')

    def test_all_scheduled_dates_must_pass_without_choosing_one_role_specific_date(self):
        item = {'status': 'closed', 'lifecycle': {'exam_date': None,
                'exam_dates': ['2026-10-01', '2026-10-31'], 'conflicts': ['exam_schedule']}}
        self.assertEqual(refresh_lifecycle(item, date(2026, 10, 31))['stage'], 'registration_closed')
        result = refresh_lifecycle(item, date(2026, 11, 1))
        self.assertEqual(result['stage'], 'registration_closed')
        self.assertIsNone(result['exam_date'])
        self.assertEqual(result['exam_dates'], ['2026-10-01', '2026-10-31'])
        self.assertEqual(result['conflicts'], ['exam_schedule'])

    def test_future_exam_dates_outside_the_four_displayed_citations_still_block_advancement(self):
        opening = self.document('EDITAL 01/2026 DE ABERTURA.\n' + '\n'.join(
            f'{index}.1. Aplicação das provas objetivas: {day}/10/2026.'
            for index, day in enumerate(('01', '02', '03', '04', '05'), 1)))
        result = lifecycle_for_observation({'documents': [opening]}, opening, 'closed', now=date(2026, 10, 5))
        self.assertEqual(len(result['evidence']['exam_schedule']), 4)
        self.assertEqual(len(result['exam_dates']), 5)
        self.assertNotEqual(result['basis'], 'elapsed_exam_date')
        self.assertEqual(refresh_lifecycle({'status': 'closed', 'lifecycle': result}, date(2026, 10, 6))['stage'], 'registration_closed')

    def test_official_exam_results_establish_exam_completed_not_contest_finalized(self):
        result = self.lifecycle('EDITAL DE RESULTADO. Torna público o resultado definitivo das provas objetivas do concurso público.')
        self.assertEqual(result['stage'], 'registration_closed')
        self.assertEqual(result['basis'], 'official_exam_completion')
        self.assertFalse(result['finalization_confirmed'])

    def test_operative_final_homologation_establishes_finalized(self):
        text = ('EDITAL DE HOMOLOGAÇÃO. O órgão homologa o resultado final do concurso público '
                'regido pelo Edital 01/2026.')
        result = self.lifecycle(text)
        self.assertEqual(result['stage'], 'finalized')
        self.assertEqual(result['basis'], 'official_final_homologation')
        first_person = self.lifecycle('EDITAL DE HOMOLOGAÇÃO. HOMOLOGO o resultado final do concurso público regido pelo Edital 01/2026.')
        self.assertEqual(first_person['stage'], 'finalized')

    def test_published_contest_homologation_does_not_require_the_phrase_resultado_final(self):
        for text in ('EDITAL DE HOMOLOGAÇÃO. O Presidente homologa o concurso público regido pelo Edital 01/2026.',
                     'EDITAL DE HOMOLOGAÇÃO DO CONCURSO PÚBLICO. O Presidente torna pública a homologação do concurso público regido pelo Edital 01/2026.'):
            with self.subTest(text=text):
                result = self.lifecycle(text)
                self.assertEqual(result['stage'], 'finalized')
                self.assertTrue(result['finalization_confirmed'])

    def test_substage_homologation_and_future_rules_do_not_finalize_contest(self):
        texts = ('EDITAL DE HOMOLOGAÇÃO. Homologa o resultado final das inscrições no concurso público.',
                 'EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES. Faz saber que será realizado concurso público. '
                 'A validade será de dois anos após a homologação do resultado final do concurso público.',
                 'Cronograma previsto. Será homologado o resultado final do concurso público em 10/12/2026.')
        for text in texts:
            with self.subTest(text=text):
                self.assertNotEqual(self.lifecycle(text)['stage'], 'finalized')

    def test_revoked_homologation_does_not_finalize_contest(self):
        result = self.lifecycle('EDITAL DE ANULAÇÃO. Torna sem efeito o ato que homologa o resultado final do concurso público.')
        self.assertFalse(result['finalization_confirmed'])
        self.assertNotEqual(result['stage'], 'finalized')
        negated = self.lifecycle('EDITAL. Não homologa o resultado final do concurso público regido pelo Edital 01/2026.')
        self.assertFalse(negated['finalization_confirmed'])

    def test_official_suspension_keeps_registration_phase_unknown_with_citation(self):
        opening = ('EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES.\n'
                   'Período de inscrições: 01/10/2026 a 30/11/2026.')
        suspension = self.document('ATO DE SUSPENSÃO. Fica suspenso o concurso público '
                                   'regido pelo Edital 01/2026.', 'suspension', 'notice')
        result = self.lifecycle(opening, related=[suspension])
        self.assertTrue(result['schedule_interrupted'])
        self.assertEqual(result['stage'], 'published')
        self.assertEqual(result['interruption_evidence'][0]['source_url'], suspension['url'])

    def test_conditional_cancellation_rules_do_not_interrupt_the_schedule(self):
        text = ('EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES.\n'
                'Período de inscrições: 01/10/2026 a 30/11/2026.\n'
                'Caso haja fraude, fica cancelado o concurso público.')
        result = self.lifecycle(text)
        self.assertFalse(result['schedule_interrupted'])
        self.assertEqual(result['stage'], 'registration_open')

    def test_unsupported_legacy_status_is_rejected_instead_of_silently_assigning_a_phase(self):
        with self.assertRaisesRegex(ValueError, 'Invalid persisted contest lifecycle'):
            refresh_lifecycle({'status': 'anything'})

    def test_later_matching_act_can_finalize_the_selected_opening_notice(self):
        opening = 'EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES. Concurso público para provimento de cargos.'
        homologation = self.document('EDITAL DE HOMOLOGAÇÃO. Homologa o resultado final do concurso público '
                                    'regido pelo Edital 01/2026.', 'final')
        result = self.lifecycle(opening, related=[homologation])
        self.assertEqual(result['stage'], 'finalized')

    def test_later_act_can_have_its_own_number_when_it_explicitly_identifies_the_opening_edital(self):
        opening = 'EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES. Concurso público para provimento de cargos.'
        homologation = self.document('EDITAL 20/2026 DE HOMOLOGAÇÃO. Homologa o resultado final do concurso público '
                                    'regido pelo Edital 01/2026.', 'final')
        self.assertEqual(self.lifecycle(opening, related=[homologation])['stage'], 'finalized')
        observation = {'url': 'https://www.gov.br/concurso', 'title': 'Concurso 01/2026', 'documents': [homologation],
                       'diary_origin': {'act_isolated': True, 'notice_identifiers': [{'identifier': '01/2026'}]}}
        self.assertTrue(document_notice_matches(observation, homologation))
        self.assertEqual(len(official_documents([observation])), 1)
        homologation['pages'][0]['text'] += ' Também relativo ao Edital 02/2026.'
        self.assertFalse(document_notice_matches(observation, homologation))
        self.assertEqual(official_documents([observation]), [])

    def test_plain_registration_date_range_does_not_require_the_word_periodo(self):
        result = self.lifecycle('Inscrições: 01/10/2026 a 30/11/2026.')
        self.assertEqual(result['stage'], 'registration_open')

    def test_different_notice_number_or_unassociated_document_does_not_change_contest_phase(self):
        opening = 'EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES. Concurso público para provimento de cargos.'
        for identifier, relationship in [('02/2026', 'observed_link'), ('01/2026', 'unassociated'), ('01/2026', 'similar')]:
            document = self.document('EDITAL DE HOMOLOGAÇÃO. Homologa o resultado final do concurso público '
                                     f'regido pelo Edital {identifier}.', 'other')
            document['relationship'] = relationship
            self.assertEqual(self.lifecycle(opening, related=[document])['stage'], 'published')

    def test_assessment_and_automatic_opportunity_retain_lifecycle(self):
        document = self.document('EDITAL 01/2026 DE ABERTURA DE INSCRIÇÕES.\n'
                                 'Concurso Público para provimento de cargos.\n'
                                 'Cargo: Analista de Tecnologia da Informação. Regime celetista.\n'
                                 '1.1. Período de inscrições: 01/10/2026 a 30/11/2026.')
        observation = {'id': 5, 'url': 'https://www.gov.br/concurso', 'title': 'Concurso',
                       'institution': 'Prodabel', 'documents': [document]}
        observation = configured_observation(observation)
        observation['assessment'] = assess_observation('bh', observation, date(2026, 10, 31))
        item = automatic_opportunity('bh', observation)
        self.assertIsNotNone(item)
        self.assertEqual(item.lifecycle['stage'], 'registration_open')
        self.assertEqual(item.status, 'published')

    def test_real_bacen_authorization_is_not_an_opening_or_final_homologation(self):
        observation = json.loads((Path(__file__).parent / 'fixtures/lifecycle_bacen_authorization.json').read_text())
        observation = configured_observation(observation, 'federal', 'authorization')
        result = assess_observation('mgi', observation, date(2026, 10, 31))
        self.assertEqual(result['fields']['jurisdiction'], 'federal')
        self.assertEqual(result['fields']['status'], 'authorized')
        self.assertEqual(result['fields']['role_status'], 'unconfirmed')
        self.assertIsNone(result['fields']['workplace'])
        self.assertEqual(result['category'], 'unconfirmed')
        self.assertTrue(result['auto_publish'])
        self.assertEqual(result['lifecycle']['stage'], 'authorized')
        self.assertFalse(result['lifecycle']['finalization_confirmed'])

    def test_unregistered_authorization_index_does_not_establish_federal_jurisdiction(self):
        observation = json.loads((Path(__file__).parent / 'fixtures/lifecycle_bacen_authorization.json').read_text())
        for index in ('https://example.org/gestao/2026-portarias',
                      'https://www.gov.br/gestao/pt-br/noticias/2026/2026-portarias'):
            observation['authorization_index'] = index
            self.assertIn('jurisdiction', assess_observation('mgi', observation)['missing'])


if __name__ == '__main__':
    unittest.main()
