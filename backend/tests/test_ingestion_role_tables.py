import copy
import hashlib
import importlib.util
import json
import os
import unittest
from pathlib import Path

from app.ingestion_facts import extract_page_facts
from app.ingestion_role_facts import extract_role_facts
from app.ingestion_role_tables import vacancy_rows
from app.ingestion_routes import set_route
from test_ingestion_facts import FactsAssertions
from test_ingestion_projection import ProjectionAssertions
import test_ingestion_contracts as contracts


HEADERS = ['Cargo', 'Especialidade', 'Vagas', 'Requisitos', 'Regime', 'Lotação']
ROWS = [['Analista', 'Informática', '2', 'Nível superior', 'Estatutário', 'AA'],
        ['Assistente administrativo', 'Administração', '1', 'Informática básica', 'CLT', 'BB']]
REFERENCE = {'role_terms': ['Analista', 'Técnico', 'Informática', 'Tecnologia da informação'],
             'policy': {'generic_role_families': ['Analista', 'Técnico']}}
STATES = [{'code': 'AA', 'name': 'Fixture state'}, {'code': 'BB', 'name': 'Other state'}]


def markdown(headers=HEADERS, rows=ROWS):
    return '\n'.join(['Quadro de cargos e vagas', '| ' + ' | '.join(headers) + ' |',
                     '| ' + ' | '.join(['---'] * len(headers)) + ' |',
                     *['| ' + ' | '.join(row) + ' |' for row in rows]])


def docling_table(headers=HEADERS, rows=ROWS):
    cells = [{'text': text, 'start_row_offset_idx': row, 'end_row_offset_idx': row + 1,
              'start_col_offset_idx': col, 'end_col_offset_idx': col + 1, 'column_header': row == 0}
             for row, values in enumerate([headers, *rows]) for col, text in enumerate(values)]
    return {'self_ref': '#/tables/0', 'prov': [{'page_no': 2, 'bbox': {'l': 0, 't': 600, 'r': 600, 'b': 300}}],
            'data': {'num_rows': len(rows) + 1, 'num_cols': len(headers), 'table_cells': cells}}


class VacancyTablesTest(unittest.TestCase):
    def page(self, text=None, table=None):
        page = {'page': 2, 'text': markdown() if text is None else text, 'validation': {'accepted': True}}
        if table is not None:
            page['layout'] = {'tables': [table]}
        return page

    def roles(self, page):
        document = {'url': 'https://publisher.example.org/opening.pdf',
                    'sha256': hashlib.sha256(page['text'].encode()).hexdigest(), 'pages': [page]}
        return extract_role_facts(document, REFERENCE, STATES)

    def test_specialty_code_column_with_total_vacancies(self):
        headers = ['Especialidade / Área de Seleção Código', 'Qualificação exigida', 'Total vagas']
        rows = [['Analista de Informática 204', 'Superior em computação', '7'],
                ['Arquiteto 205', 'Superior com informática básica', '2']]
        table = docling_table(headers, rows)
        role, = self.roles(self.page('Quadro de cargos e vagas\n' + markdown(headers, rows), table))
        self.assertEqual(role['title'], 'Analista de Informática 204')
        self.assertEqual(role['evidence']['title'][0]['table_locator']['row_index'], 1)

    def test_markdown_columns_confirm_the_specialty_but_not_a_requirement(self):
        role, = self.roles(self.page())
        self.assertEqual(role['title'], 'Analista — Informática')
        self.assertEqual(role['regime'], 'statutory')
        self.assertEqual(role['workplaces'], [{'state': 'AA', 'basis': 'explicit_role_workplace'}])
        proof, = role['evidence']['title']
        self.assertEqual(proof['page'], 2)
        self.assertEqual(proof['table_locator']['format'], 'markdown')
        self.assertEqual(proof['table_locator']['row_index'], 1)
        self.assertNotIn('Assistente administrativo', proof['passage'])

    def test_structured_docling_cells_retain_coordinates(self):
        role, = self.roles(self.page(table=docling_table()))
        proof = role['evidence']['workplaces'][0]
        self.assertEqual(proof['table_locator']['format'], 'docling')
        self.assertEqual(proof['table_locator']['table_ref'], '#/tables/0')
        self.assertEqual(proof['table_locator']['columns']['workplace'], [5])
        self.assertEqual(proof['table_locator']['cells'][-1], {'row': 1, 'column': 5, 'end_row': 2, 'end_column': 6})

    def test_explicit_multi_row_headers_preserve_specialty_and_vacancy_columns(self):
        headers = ['Cargo', '', 'Vagas', '', 'Requisitos', 'Lotação']
        subheaders = ['Denominação do cargo', 'Especialidade', 'Ampla concorrência', 'PcD', '', '']
        rows = [['Analista', 'Informática', '2', '1', 'Superior', 'AA']]
        table = docling_table(headers, [subheaders, *rows])
        cells = table['data']['table_cells']
        for cell in cells:
            if cell['start_row_offset_idx'] == 1:
                cell['column_header'] = True
        for column in (4, 5):
            cell = next(cell for cell in cells if cell['start_row_offset_idx'] == 0 and cell['start_col_offset_idx'] == column)
            cell['end_row_offset_idx'] = 2
            cells[:] = [cell for cell in cells if not (cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == column)]
        title = next(cell for cell in cells if cell['start_row_offset_idx'] == 0 and cell['start_col_offset_idx'] == 0)
        title['end_col_offset_idx'] = 2
        cells[:] = [cell for cell in cells if not (cell['start_row_offset_idx'] == 0 and cell['start_col_offset_idx'] == 1)]
        vacancy = next(cell for cell in cells if cell['start_row_offset_idx'] == 0 and cell['start_col_offset_idx'] == 2)
        vacancy['end_col_offset_idx'] = 4
        cells[:] = [cell for cell in cells if not (cell['start_row_offset_idx'] == 0 and cell['start_col_offset_idx'] == 3)]
        text = 'Quadro de cargos e vagas\nCargo Especialidade Vagas Requisitos Lotação\nAmpla concorrência PcD\nAnalista Informática 2 1 Superior AA'
        role, = self.roles(self.page(text, table))
        self.assertEqual(role['title'], 'Analista — Informática')
        self.assertEqual(role['workplaces'][0]['state'], 'AA')
        locator = role['evidence']['title'][0]['table_locator']
        self.assertEqual(locator['header_rows'], [0, 1])
        self.assertEqual(locator['row_index'], 2)
        self.assertEqual(locator['columns']['vacancies'], [2, 3])

    def test_data_rows_without_header_flags_are_not_consumed_as_headers(self):
        role, = self.roles(self.page(table=docling_table()))
        self.assertEqual(role['evidence']['title'][0]['table_locator']['header_rows'], [0])

    def test_a_header_looking_data_row_is_not_a_header_without_explicit_flags(self):
        table = docling_table(rows=[['Cargo', 'Especialidade', 'Vagas', '', '', ''], *ROWS])
        role, = self.roles(self.page(table=table))
        self.assertEqual(role['title'], 'Analista — Informática')
        self.assertEqual(role['evidence']['title'][0]['table_locator']['row_index'], 2)

    def test_unsupported_nested_columns_cannot_become_vacancy_counts(self):
        table = docling_table(['Cargo', 'Vagas'], [['Cargo', 'Remuneração'], ['Analista de Informática', '5000']])
        for cell in table['data']['table_cells']:
            if cell['start_row_offset_idx'] == 1:
                cell['column_header'] = True
        self.assertEqual(self.roles(self.page('Cargo Vagas Remuneração Analista de Informática 5000', table)), [])

    def test_a_title_header_below_an_empty_parent_is_supported(self):
        table = docling_table(['', 'Vagas'], [['Cargo', 'AC'], ['Analista de Informática', '1']])
        cells = table['data']['table_cells']
        cells[:] = [cell for cell in cells if not (cell['start_row_offset_idx'] == 0 and cell['start_col_offset_idx'] == 0)]
        for cell in cells:
            if cell['start_row_offset_idx'] == 1:
                cell['column_header'] = True
        role, = self.roles(self.page('Quadro de cargos e vagas\nCargo Vagas AC Analista de Informática 1', table))
        self.assertEqual(role['title'], 'Analista de Informática')

    def test_header_depth_is_bounded_and_does_not_scan_the_whole_table(self):
        table = docling_table(['Cargo', 'Vagas'], [['Cargo', 'AC']] * 8 + [['Analista de Informática', '1']])
        for cell in table['data']['table_cells']:
            if cell['start_row_offset_idx'] < 9:
                cell['column_header'] = True
        self.assertEqual(self.roles(self.page('Cargo Vagas AC Analista de Informática 1', table)), [])

    def test_requirement_only_it_terms_cannot_confirm_a_generic_job(self):
        self.assertEqual(self.roles(self.page(markdown(rows=[ROWS[1]]))), [])

    def test_blank_cells_do_not_borrow_the_previous_rows_job_or_location(self):
        rows = [ROWS[1], ['Técnico de Informática', '', 'CR', '', '', ''], ['', 'Informática', '1', '', '', 'AA']]
        role, = self.roles(self.page(markdown(rows=rows)))
        self.assertEqual(role['title'], 'Técnico de Informática')
        self.assertIsNone(role['regime'])
        self.assertEqual(role['workplaces'], [])

    def test_a_structured_row_span_is_explicit_evidence_for_both_specialties(self):
        rows = [['Analista', 'Informática', '1', '', 'Estatutário', 'AA'], ['', 'Tecnologia da informação', '1', '', '', '']]
        table = docling_table(rows=rows)
        cells = table['data']['table_cells']
        for col in (0, 4, 5):
            cell = next(cell for cell in cells if cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == col)
            cell['end_row_offset_idx'] = 3
            cells[:] = [cell for cell in cells if not (cell['start_row_offset_idx'] == 2 and cell['start_col_offset_idx'] == col)]
        roles = self.roles(self.page(markdown(rows=rows), table))
        self.assertEqual(len(roles), 2)
        self.assertTrue(all(role['regime'] == 'statutory' and role['workplaces'][0]['state'] == 'AA' for role in roles))

    def test_table_in_a_syllabus_cannot_establish_vacancies(self):
        text = 'Conteúdo programático\n' + markdown().replace('Quadro de cargos e vagas\n', '')
        self.assertEqual(self.roles(self.page(text)), [])

    def test_table_without_vacancy_columns_is_not_a_vacancy_table(self):
        self.assertEqual(self.roles(self.page(markdown(['Cargo', 'Requisitos'], [['Analista', 'Informática']]))), [])

    def test_inconsistent_coordinates_do_not_fall_back_to_plausible_markdown(self):
        table = docling_table()
        table['data']['table_cells'].append(copy.deepcopy(table['data']['table_cells'][0]))
        page = self.page(table=table)
        self.assertEqual(self.roles(page), [])
        self.assertEqual(vacancy_rows(page)[1], [{'table_index': 0, 'row_index': 0, 'reason': 'table_cells_overlap'}])

    def test_a_corrupt_footer_row_does_not_discard_an_unambiguous_vacancy_row(self):
        table = docling_table()
        cell = next(cell for cell in table['data']['table_cells'] if cell['start_row_offset_idx'] == 2)
        table['data']['table_cells'].append(copy.deepcopy(cell))
        role, = self.roles(self.page(table=table))
        self.assertEqual(role['title'], 'Analista — Informática')
        self.assertEqual(vacancy_rows(self.page(table=table))[1][0]['row_index'], 2)

    def test_shared_multi_page_table_cannot_borrow_another_pages_roles(self):
        table = docling_table()
        table['prov'].append({'page_no': 3})
        page = self.page(table=table)
        self.assertEqual(self.roles(page), [])
        self.assertEqual(vacancy_rows(page)[1][0]['reason'], 'table_page_ownership_ambiguous')

    def test_unreadable_vacancy_count_is_retained_as_an_inventory_gap(self):
        page = self.page(markdown(rows=[ROWS[0], ['Técnico de Informática', '', 'ilegível', '', '', '']]))
        rows, issues = vacancy_rows(page)
        self.assertEqual(len(rows), 1)
        self.assertEqual(issues, [{'format': 'markdown', 'first_line': 2,
                                  'row_index': 2, 'reason': 'vacancy_count_unreadable'}])

    def test_blank_title_and_oversized_fields_cannot_silently_complete_inventory(self):
        for row, reason in ((['', 'Informática', '1', '', '', ''], 'vacancy_title_unreadable'),
                            (['Analista ' + 'x' * 501, '', '1', '', '', ''], 'vacancy_field_too_long')):
            with self.subTest(reason=reason):
                rows, issues = vacancy_rows(self.page(markdown(rows=[row])))
                self.assertEqual(rows, [])
                self.assertEqual(issues[0]['reason'], reason)
                self.assertEqual(issues[0]['row_index'], 1)

    def test_ambiguous_vacancy_headers_are_not_reported_as_complete_empty_tables(self):
        page = self.page(markdown(['Cargo', 'Cargo', 'Vagas'], [['Analista', 'Técnico', '1']]))
        rows, issues = vacancy_rows(page)
        self.assertEqual(rows, [])
        self.assertEqual(issues[0]['reason'], 'vacancy_headers_ambiguous')

    def test_unrelated_nonvacancy_table_does_not_create_an_inventory_gap(self):
        rows, issues = vacancy_rows(self.page(markdown(['Matéria', 'Questões'], [['Português', '10']])))
        self.assertEqual((rows, issues), ([], []))

    def test_huge_or_out_of_range_table_dimensions_are_rejected_before_allocation(self):
        for change in ({'num_rows': 10000000}, {'num_cols': 10000000}, {'num_cols': True}):
            table = docling_table()
            table['data'].update(change)
            self.assertEqual(vacancy_rows(self.page(table=table))[1][0]['reason'], 'table_dimensions_unsupported')


@unittest.skipUnless(importlib.util.find_spec('docling') and os.environ.get('DOCLING_ARTIFACTS_PATH'),
                     'Dedicated Docling image and models required')
class RealVacancyTableTest(unittest.TestCase):
    def test_official_edital_layout_produces_a_cited_it_job(self):
        from app.document_quality import page_quality
        from app.layout_engine import convert_pages
        root = Path(__file__).resolve().parents[2]
        path = root / 'tests/fixtures/collectors/emater_2026_base.pdf'
        page, = convert_pages(str(path), 2, 2)
        page['validation'] = page_quality(page, 'layout')
        reference = json.loads((root / 'backend/reference_data/it_research.json').read_text())
        roles = extract_role_facts({'url': 'https://fixture.example.org/official-edital.pdf',
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'pages': [page]}, reference, [])
        self.assertEqual([role['title'] for role in roles], ['Analista de Sistemas I'])
        self.assertEqual(roles[0]['evidence']['title'][0]['table_locator']['format'], 'docling')

    def test_real_opening_clause_supplies_the_later_table_regime(self):
        from pypdf import PdfReader
        from app.document_quality import page_quality
        from app.evidence_text import opening_document
        from app.ingestion_employment_facts import apply_document_frameworks, extract_employment_frameworks
        from app.layout_engine import convert_pages
        from collectors.banks import normalized
        root = Path(__file__).resolve().parents[2]
        path = root / 'tests/fixtures/collectors/emater_2026_base.pdf'
        native = PdfReader(path)
        pages = convert_pages(str(path), 1, 2)
        for page in pages:
            page['validation'] = page_quality(page, 'layout', {'text': native.pages[page['page'] - 1].extract_text()})
            self.assertTrue(page['validation']['accepted'], page['validation'])
        document = {'url': 'https://fixture.example.org/official-edital.pdf',
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'pages': pages}
        reference = json.loads((root / 'backend/reference_data/it_research.json').read_text())
        roles = extract_role_facts(document, reference, [])
        frameworks = extract_employment_frameworks(document)
        reconciled = apply_document_frameworks(roles, [{'digest': document['sha256'], 'roles': roles,
            'opening_notice': opening_document(document, normalized), 'employment_frameworks': frameworks}])
        self.assertEqual([(role['title'], role['regime']) for role in reconciled], [('Analista de Sistemas I', 'clt')])
        self.assertEqual(reconciled[0]['evidence']['regime'][0]['page'], 1)
        self.assertIsNone(roles[0]['regime'])


class TablePipelineAssertions:
    prepare = FactsAssertions.prepare
    record = FactsAssertions.record
    retain = FactsAssertions.retain
    job = FactsAssertions.job
    pending = FactsAssertions.pending
    workspace = FactsAssertions.workspace
    extracted = FactsAssertions.extracted
    project = ProjectionAssertions.project

    def test_native_table_inventory_gap_is_stored_with_the_valid_role(self):
        text = markdown(headers=['Cargo', 'Especialidade', 'Vagas'], rows=[
            ['Analista', 'Informatica', '2'], ['Tecnico de Informatica', '', 'ilegivel']])
        self.extracted(lines=text.splitlines())
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        with self.repo.connection() as db:
            facts = json.loads(db.execute('SELECT payload FROM ingestion_page_facts').fetchone()[0])
        self.assertEqual([role['title'] for role in facts['roles']], ['Analista — Informatica'])
        self.assertEqual(facts['table_issues'][0]['reason'], 'vacancy_count_unreadable')
        self.assertEqual(facts['table_issues'][0]['row_index'], 2)

    def test_downloaded_table_text_reaches_catalog_without_a_gpu_or_new_extraction(self):
        text = markdown(headers=[*HEADERS[:-1], 'Lotacao'], rows=[['Analista', 'Informatica', '2', 'Superior', 'Estatutario', 'AA']])
        self.extracted(lines=[*text.splitlines(), 'As inscricoes serao realizadas no periodo de 02/11/2026 a 20/11/2026.'])
        with self.repo.connection() as db:
            before = dict(db.execute('SELECT * FROM contest_resources').fetchone())
            turns = db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0]
        extract_page_facts(self.repo, self.queue.claim(['ingestion_facts']))
        set_route(self.repo, 'catalog-publication', 'v2', 0, {'reason': 'isolated table publication'})
        item = self.project()
        self.assertEqual(item['catalog_decision']['stage'], 'registration_open')
        self.assertEqual(item['facts']['roles'][0]['title'], 'Analista — Informatica')
        self.assertEqual(self.repo.opportunity(item['id'])['institution'], item['institution'])
        with self.repo.connection() as db:
            self.assertEqual(dict(db.execute('SELECT * FROM contest_resources').fetchone()), before)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM processing_turns').fetchone()[0], turns)
            facts = json.loads(db.execute('SELECT payload FROM ingestion_page_facts').fetchone()[0])
            self.assertEqual(facts['roles'][0]['evidence']['is_it'][0]['table_locator']['format'], 'markdown')


class TablePipelineSqliteTest(TablePipelineAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionContractsTest.repository


@unittest.skipUnless(os.environ.get('DENTRO_TEST_DATABASE_URL'), 'PostgreSQL test database not configured')
class TablePipelinePostgresTest(TablePipelineAssertions, unittest.TestCase):
    setUp = contracts.IngestionContractsTest.setUp
    repository = contracts.IngestionPostgresTest.repository
