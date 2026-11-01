from research_fixtures import authorize_fixture_documents
import json
import unittest
from datetime import date, datetime
from pathlib import Path

from app.catalog_window import catalog_window, contest_age, within_catalog_window


class CatalogWindowTest(unittest.TestCase):
    def opening(self, header, year=None):
        document = {'url': 'https://www.gov.br/contest/opening.pdf', 'kind': 'edital',
                    'media_type': 'application/pdf', 'status': 'extracted',
                    'pages': [{'page': 1, 'text': header + '\nTorna público a abertura do concurso público.'}]}
        item = {'source_url': document['url'], 'status': 'published',
                'details': {'notice_id': f'1/{year}'} if year else {}}
        observation = {'url': 'https://www.gov.br/contest', 'title': 'Concurso', 'documents': [document]}
        return item, observation, document

    def test_window_is_five_calendar_years_in_brasilia_and_includes_exact_cutoff(self):
        now = datetime.fromisoformat('2026-11-01T01:30:00+00:00')
        self.assertEqual(catalog_window(now), {'years': 5, 'from_date': '2021-10-31', 'as_of': '2026-10-31'})
        item, observation, _ = self.opening('EDITAL Nº 1, DE 31 DE OUTUBRO DE 2021')
        age = contest_age(item, [observation], now)
        self.assertTrue(age['within_window'])
        self.assertEqual(age['publication_date'], '2021-10-31')
        self.assertEqual(age['date_precision'], 'day')
        self.assertEqual(age['evidence']['page'], 1)
        self.assertEqual(age['evidence']['source_url'], item['source_url'])

    def test_authorization_with_slash_agency_header_retains_its_literal_publication_date(self):
        header = 'PORTARIA/MGI Nº 5.505, DE 3 DE JULHO DE 2026'
        url = 'https://www.in.gov.br/web/dou/-/portaria/mgi-n-5.505-de-3-de-julho-de-2026-716754425'
        observation = {'url': url, 'title': header, 'authorization_index':
            'https://www.gov.br/gestao/pt-br/acesso-a-informacao/institucional/atos-normativos/2026/2026-portarias',
            'documents': [{'url': url, 'kind': 'gazette_act', 'pages': [{'page': 1, 'text': header +
                '\nAutoriza a realização de concurso público para a Receita Federal do Brasil.'}]}]}
        age = contest_age({'source_url': url, 'status': 'authorized'}, [observation], date(2026, 10, 31))
        self.assertTrue(age['within_window'])
        self.assertEqual(age['publication_date'], '2026-07-03')
        self.assertEqual(age['evidence']['source_url'], url)

    def test_opening_one_day_before_cutoff_is_excluded_despite_fresh_observation(self):
        item, observation, _ = self.opening('EDITAL Nº 1/2021, DE 30 DE OUTUBRO DE 2021')
        observation.update(checked_at='2026-10-31T18:00:00Z', published_at='2026-10-31')
        item.update(source_checked_at='2026-10-31T18:00:00Z', source_published_at='2026-10-31')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertFalse(age['within_window'])
        self.assertEqual(age['reason'], 'before_window')
        self.assertEqual(age['publication_date'], '2021-10-30')

    def test_calendar_window_handles_leap_years_without_adding_1460_days(self):
        self.assertEqual(catalog_window(date(2028, 2, 29))['from_date'], '2023-02-28')
        self.assertEqual(catalog_window(date(2104, 2, 29))['from_date'], '2099-02-28')

    def test_year_only_evidence_never_invents_january_first_or_accepts_boundary_year(self):
        for year, expected in ((2020, False), (2021, False), (2022, True), (2023, True), (2026, True), (2027, False)):
            with self.subTest(year=year):
                item, observation, _ = self.opening(f'EDITAL 1/{year} DE ABERTURA DE INSCRIÇÕES')
                age = contest_age(item, [observation], date(2026, 10, 31))
                self.assertEqual(age['within_window'], expected)
                self.assertIsNone(age['publication_date'])
                self.assertEqual(age['publication_year'], year)
                self.assertEqual(age['date_precision'], 'year')

    def test_real_original_registration_is_retained_when_the_window_expands(self):
        case = json.loads((Path(__file__).parent / 'fixtures/official_notice_pages.json').read_text())['trt3']
        document = case['document']
        observation = {'url': case['url'], 'title': case['institution'], 'documents': [document]}
        age = contest_age({'source_url': document['url'], 'status': 'closed'}, [observation], date(2026, 10, 31))
        self.assertEqual(age['publication_year'], 2022)
        self.assertIsNone(age['publication_date'])
        self.assertEqual(age['reason'], 'within_window')
        self.assertEqual(age['publication_not_after'], '2022-08-11')
        self.assertTrue(age['within_window'])

    def test_real_opening_headers_keep_dates_separate_from_new_diary_mentions(self):
        cases = json.loads((Path(__file__).parent / 'fixtures/official_notice_pages.json').read_text())
        for name, expected, included in (('mpmg', '2022-10-18', True), ('prodabel', '2024-02-28', True),
                                         ('emater', '2026-07-29', True)):
            with self.subTest(institution=name):
                case = cases[name]
                document = case['document']
                observation = {'url': case['url'], 'title': case['institution'], 'documents': [document],
                               'published_at': '2026-10-24', 'checked_at': '2026-10-31T18:00:00Z'}
                age = contest_age({'source_url': document['url'], 'status': 'published'}, [authorize_fixture_documents(observation)],
                                  date(2026, 10, 31))
                self.assertEqual(age['publication_date'], expected)
                self.assertEqual(age['within_window'], included)
                self.assertIn('EDITAL', age['evidence']['passage'])

    def test_recent_amendment_of_old_edital_does_not_restart_its_age(self):
        item, observation, document = self.opening('EDITAL 01/2019 DE ABERTURA DE INSCRIÇÕES', year=2019)
        amendment = {'url': 'https://www.gov.br/contest/2026-amendment.pdf', 'kind': 'amendment',
                     'pages': [{'page': 1, 'text': 'Publicado em: 31/10/2026. EDITAL 01/2019 RETIFICAÇÃO.'}]}
        observation['documents'].append(amendment)
        observation.update(published_at='2026-10-31', checked_at='2026-10-31T18:00:00Z')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertEqual(age['publication_year'], 2019)
        self.assertFalse(age['within_window'])
        item['source_url'] = amendment['url']
        self.assertFalse(contest_age(item, [observation], date(2026, 10, 31))['within_window'])

    def test_amendment_date_cannot_supply_a_missing_cutoff_year_opening_date(self):
        item, observation, document = self.opening('EDITAL 01/2021 DE ABERTURA DE INSCRIÇÕES', year=2021)
        document['kind'] = 'amendment'
        document['pages'][0]['text'] = ('Publicado em: 31/10/2026. EDITAL 01/2021 RETIFICAÇÃO. '
                                      'Torna público a abertura do concurso público.')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertIsNone(age['publication_date'])
        self.assertEqual(age['reason'], 'boundary_date_unknown')

    def test_registration_exam_and_legal_reference_dates_are_not_opening_dates(self):
        text = ('EDITAL 01/2021 DE ABERTURA DE INSCRIÇÕES. Lei nº 8.112, de 11 de dezembro de 1990. '
                'Inscrições 01/11/2021 a 30/11/2021. Aplicação das provas objetivas em 10/12/2021.')
        item, observation, _ = self.opening(text)
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertIsNone(age['publication_date'])
        self.assertFalse(age['within_window'])

    def test_registration_before_cutoff_proves_exclusion_without_becoming_publication_date(self):
        item, observation, document = self.opening('EDITAL 01/2021 DE ABERTURA DE INSCRIÇÕES')
        document['pages'].append({'page': 9, 'text': '4.8. As inscrições serão recebidas a partir das 9 horas '
            'do dia 11(onze) de agosto de 2021 até as 23h59min do dia 09 (nove) de setembro 2021.'})
        age = contest_age(item, [observation], date(2026, 11, 1))
        self.assertEqual(age['publication_not_after'], '2021-08-11')
        self.assertIsNone(age['publication_date'])
        self.assertEqual(age['reason'], 'before_window')
        self.assertEqual(age['registration_opening_evidence']['page'], 9)
        self.assertFalse(within_catalog_window(age, date(2026, 11, 1)))

    def test_recent_registration_does_not_prove_publication_inside_cutoff(self):
        item, observation, document = self.opening('EDITAL 01/2021 DE ABERTURA DE INSCRIÇÕES')
        document['pages'].append({'page': 2, 'text': '4.1. Inscrições abertas de 11/11/2021 até 30/11/2021.'})
        age = contest_age(item, [observation], date(2026, 11, 1))
        self.assertEqual(age['publication_not_after'], '2021-11-11')
        self.assertEqual(age['reason'], 'boundary_date_unknown')

    def test_literal_publication_wrapper_can_date_the_selected_original_opening(self):
        item, observation, _ = self.opening('Publicado em: 31/10/2021 | Edição 1. EDITAL 1/2021 DE ABERTURA DE INSCRIÇÕES')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertTrue(age['within_window'])
        self.assertEqual(age['publication_date'], '2021-10-31')

    def test_invalid_external_day_is_not_invented_and_unknown_age_is_excluded(self):
        item, observation, _ = self.opening('EDITAL Nº 1, DE 31 DE FEVEREIRO DE 2026')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertTrue(age['within_window'])
        self.assertIsNone(age['publication_date'])
        self.assertEqual(age['date_precision'], 'year')
        self.assertEqual(contest_age({'source_url': 'https://example.test', 'status': 'published'}, [],
                                     date(2026, 10, 31))['reason'], 'publication_date_unknown')

    def test_conflicting_recent_header_date_cannot_restart_a_cutoff_year_edital(self):
        item, observation, _ = self.opening('EDITAL Nº 1/2021, DE 31 DE OUTUBRO DE 2026')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertFalse(age['within_window'])
        self.assertIsNone(age['publication_date'])
        self.assertEqual(age['reason'], 'boundary_date_unknown')

    def test_future_dated_original_opening_is_excluded(self):
        item, observation, _ = self.opening('EDITAL Nº 1, DE 1 DE NOVEMBRO DE 2026')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertFalse(age['within_window'])
        self.assertEqual(age['reason'], 'future_publication')

    def test_authorization_uses_its_own_literal_act_date_not_newer_checked_at(self):
        item, observation, document = self.opening('PORTARIA MGI Nº 5.508, DE 3 DE JULHO DE 2026. '
                                                 'Autoriza a realização de concurso público.')
        item['status'] = 'authorized'
        document['kind'] = 'gazette_act'
        observation.update(checked_at='2026-10-31T18:00:00Z', published_at='2026-10-31')
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertEqual(age['publication_date'], '2026-07-03')
        self.assertEqual(age['basis'], 'official_authorization_header')
        self.assertTrue(age['within_window'])

    def test_authorization_amendment_cannot_restart_a_2021_authorization(self):
        item, observation, document = self.opening('PORTARIA MGI Nº 50, DE 31 DE OUTUBRO DE 2026. '
                                                 'Altera a Portaria de 1 de março de 2021, que autoriza '
                                                 'a realização de concurso público.')
        item['status'] = 'authorized'
        document['kind'] = 'gazette_act'
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertFalse(age['within_window'])
        self.assertIsNone(age['publication_date'])

    def test_mgi_workbook_literal_original_act_title_is_usable_without_invented_row_dates(self):
        url = 'https://www.gov.br/gestao/authorizations.xlsx'
        item = {'source_url': url, 'status': 'authorized'}
        observation = {'url': url, 'workbook_url': url, 'sheet': 'Autorização', 'row': 9,
                       'title': 'PORTARIA MGI Nº 5.092, DE 22 DE JUNHO DE 2026',
                       'excerpt': 'Cargos: Especialista; Tipo: Concurso Público.', 'published_at': None}
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertTrue(age['within_window'])
        self.assertEqual(age['publication_date'], '2026-06-22')
        self.assertEqual(age['evidence']['source_url'], url)

    def test_similar_historical_material_cannot_date_a_contest_with_unknown_age(self):
        item, observation, document = self.opening('EDITAL Nº 1, DE 31 DE OUTUBRO DE 2026')
        document['relationship'] = 'similar'
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertFalse(age['within_window'])
        self.assertEqual(age['reason'], 'publication_date_unknown')

    def test_pending_authorization_pdf_keeps_the_bound_workbook_row_date(self):
        workbook = 'https://www.gov.br/gestao/autorizacoes.xlsx'
        item = {'source_url': workbook, 'status': 'authorized', 'source_location': {'sheet': 'Autorizações', 'row': 68}}
        observation = {'url': 'https://www.in.gov.br/web/dou/-/portaria-5092',
            'workbook_url': workbook, 'sheet': 'Autorizações', 'row': '68', 'documents': [],
            'title': 'PORTARIA MGI Nº 5.092, DE 22 DE JUNHO DE 2026'}
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertTrue(age['within_window'])
        self.assertEqual(age['publication_date'], '2026-06-22')
        self.assertEqual(age['evidence']['source_url'], workbook)
        self.assertEqual(age['evidence']['row'], '68')
        for changes in ({'row': 69}, {'sheet': 'Outra planilha'}, {'workbook_url': 'https://www.gov.br/another.xlsx'},
                        {'row': None}, {'relationship': 'similar'}):
            with self.subTest(changes=changes):
                self.assertFalse(contest_age(item, [{**observation, **changes}], date(2026, 10, 31))['within_window'])

    def test_legacy_pending_authorization_act_keeps_exact_bound_row_date_without_source_configuration(self):
        workbook = 'https://publisher.example.org/authorizations.xlsx'
        act = 'https://publisher.example.org/acts/authorization-12'
        item = {'source_url': act, 'status': 'authorized', 'source_location': {
            'workbook_url': workbook, 'sheet': 'Autorizações', 'row': 12}}
        observation = {'url': workbook, 'authorization_act_url': act, 'workbook_url': workbook,
            'sheet': 'Autorizações', 'row': '12', 'documents': [],
            'title': 'PORTARIA Nº 12, DE 22 DE JUNHO DE 2026'}
        age = contest_age(item, [observation], date(2026, 10, 31))
        self.assertEqual(age['publication_date'], '2026-06-22')
        self.assertTrue(age['within_window'])
        self.assertEqual(age['evidence']['source_url'], workbook)
        self.assertEqual(age['evidence']['row'], '12')
        for changes in ({'row': 13}, {'sheet': 'Outra'}, {'authorization_act_url': act + '-unrelated'},
                        {'workbook_url': workbook + '?unrelated'}, {'relationship': 'similar'}):
            with self.subTest(changes=changes):
                unknown = contest_age(item, [{**observation, **changes}], date(2026, 10, 31))
                self.assertIsNone(unknown['publication_date'])
                self.assertFalse(unknown['within_window'])

    def test_persisted_age_rolls_out_without_reopening_pdf_or_refetching(self):
        age = {'publication_date': '2021-10-31', 'publication_year': 2021, 'within_window': True}
        self.assertTrue(within_catalog_window(age, date(2026, 10, 31)))
        self.assertFalse(within_catalog_window(age, date(2026, 11, 1)))
        self.assertFalse(within_catalog_window({'publication_date': None, 'publication_year': None,
                                               'within_window': True}, date(2026, 10, 31)))

    def test_public_policy_entry_points_validate_external_inputs(self):
        for age in (None, {'publication_date': 'not-a-date'}, {'publication_year': '2026'}):
            with self.subTest(age=age), self.assertRaises(ValueError):
                within_catalog_window(age, date(2026, 10, 31))
        with self.assertRaises(ValueError):
            contest_age({}, [], date(2026, 10, 31))
        with self.assertRaises(ValueError):
            catalog_window('2026-10-31')


if __name__ == '__main__':
    unittest.main()
