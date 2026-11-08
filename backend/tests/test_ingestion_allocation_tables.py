"""Verify immediate-vacancy counts and reject ambiguous allocation tables."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import unittest

from app.ingestion_allocation_tables import continued_immediate_vacancies


class AllocationTableTest(unittest.TestCase):
    def setUp(self):
        fixture = Path(__file__).parent / 'fixtures/c12-cgu-opening-layout-pages-2-3.json.gz'
        self.previous, self.page = json.loads(gzip.decompress(fixture.read_bytes()))
        for page in (self.previous, self.page):
            page['validation'] = {'accepted': True}

    def test_real_split_header_uses_immediate_vacancies_not_approval_limit(self):
        proof = continued_immediate_vacancies(self.previous, self.page)
        self.assertEqual(proof['total'], 60)
        self.assertEqual([row['count'] for row in proof['rows']], [20, 2, 2, 2, 2, 2, 10, 10, 10])
        self.assertEqual(proof['header']['page'], 2)
        self.assertEqual(proof['table']['page'], 3)
        self.assertEqual(proof['table']['total_column'], 7)

    def test_unknown_or_contradictory_table_never_reports_a_total(self):
        for change in ('not_adjacent', 'shifted_table', 'header_changed', 'two_totals_changed',
                       'row_mismatch', 'missing_cell', 'no_zero_legend', 'unfinished_table', 'overlapping_cell', 'explicit_continuation', 'oversized_role', 'overlapping_header'):
            previous, page = deepcopy(self.previous), deepcopy(self.page)
            cells = page['layout']['tables'][0]['data']['table_cells']
            if change == 'not_adjacent':
                page['page'] += 1
            elif change == 'shifted_table':
                page['layout']['tables'][0]['prov'][0]['bbox']['r'] -= 50
            elif change == 'header_changed':
                previous['layout']['tables'][0]['data']['table_cells'][2]['text'] = 'Cadastro de reserva'
            elif change == 'two_totals_changed':
                next(cell for cell in cells if cell['start_row_offset_idx'] == 0 and cell['start_col_offset_idx'] == 13)['text'] = 'Aprovados'
            elif change == 'row_mismatch':
                next(cell for cell in cells if cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == 7)['text'] = '21'
            elif change == 'missing_cell':
                cells.remove(next(cell for cell in cells if cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == 7))
            elif change == 'no_zero_legend':
                page['text'] = page['text'].replace('*Não há provimento de vagas imediatas', '*Regra não informada')
            elif change == 'unfinished_table':
                page['text'] = page['text'].split('## 5 DAS RESERVAS DE VAGAS')[0]
            elif change == 'explicit_continuation':
                page['text'] = page['text'].replace('## 5 DAS RESERVAS DE VAGAS', 'Continua na próxima página.\n## 5 DAS RESERVAS DE VAGAS')
            elif change == 'oversized_role':
                next(cell for cell in cells if cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == 0)['text'] = 'A' * 501
            elif change == 'overlapping_header':
                previous['layout']['tables'][0]['data']['table_cells'][2]['end_col_offset_idx'] = 4
            else:
                cells.append(deepcopy(next(cell for cell in cells if cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == 7)))
            with self.subTest(change=change):
                self.assertIsNone(continued_immediate_vacancies(previous, page))

    def test_requires_accepted_evidence(self):
        self.page['validation']['accepted'] = False
        with self.assertRaises(ValueError):
            continued_immediate_vacancies(self.previous, self.page)

    def test_different_role_and_vacancy_counts_are_derived_from_cells(self):
        cells = self.page['layout']['tables'][0]['data']['table_cells']
        next(cell for cell in cells if cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == 2)['text'] = '12'
        next(cell for cell in cells if cell['start_row_offset_idx'] == 1 and cell['start_col_offset_idx'] == 7)['text'] = '21'
        self.page['text'] = self.page['text'].replace('|   11 | 1     |    5 | 2    | 1    | 20 ',
                                                      '|   12 | 1     |    5 | 2    | 1    | 21 ', 1)
        proof = continued_immediate_vacancies(self.previous, self.page)
        self.assertEqual(proof['total'], 61)
        self.assertEqual(proof['rows'][0]['count'], 21)

    def test_owned_page_fact_retains_count_and_predecessor_citations(self):
        from app.ingestion_facts import _page_facts
        reference = {'role_terms': ['Informática', 'Tecnologia da Informação'],
                     'policy': {'generic_role_families': ['Analista']}}
        document = {'url': 'https://official.example.org/notice.pdf', 'sha256': 'a' * 64,
                    'owned_first_page': 1}
        page = {**self.page, '_stage': 'layout', '_predecessor': self.previous}
        fact = _page_facts(document, page, reference, [], None, 'whole')
        self.assertEqual(len(fact['allocation_tables']), 1)
        proof = fact['allocation_tables'][0]
        self.assertEqual(proof['total'], 60)
        self.assertEqual(proof['source_url'], document['url'])
        self.assertEqual(proof['document_sha256'], document['sha256'])
        self.assertEqual(proof['header']['page'], 2)
        self.assertEqual(proof['table']['page'], 3)


if __name__ == '__main__':
    unittest.main()
