"""Compare actual cited quantities and reject ambiguous role scopes."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
import unittest

from collectors.document_html import DocumentHTML
from app.ingestion_allocation_comparison import compare_vacancy_quantities
from app.ingestion_allocation_tables import continued_immediate_vacancies
from app.ingestion_authorization_quantity import authorization_quantity


class AllocationComparisonTest(unittest.TestCase):
    def setUp(self):
        directory = Path(__file__).parent / 'fixtures'
        parser = DocumentHTML()
        parser.feed(gzip.decompress((directory / 'c12-outside-cgu.html.gz').read_bytes()).decode('utf-8'))
        self.quantity = authorization_quantity(''.join(parser.parts), '5093/2026')
        previous, page = json.loads(gzip.decompress((directory / 'c12-cgu-opening-layout-pages-2-3.json.gz').read_bytes()))
        for value in (previous, page):
            value['validation'] = {'accepted': True}
        self.table = continued_immediate_vacancies(previous, page)

    def test_real_agency_and_opening_roles_have_equal_quantities(self):
        result = compare_vacancy_quantities(self.quantity, [self.table])
        self.assertEqual(result, {'state': 'equal', 'authorized': 60, 'allocated': 60})

    def test_partial_and_excess_counts_do_not_report_equality(self):
        for total, state in ((80, 'partial'), (50, 'conflict')):
            with self.subTest(total=total):
                self.assertEqual(compare_vacancy_quantities({**self.quantity, 'total': total}, [self.table])['state'], state)

    def test_different_or_ambiguous_scope_remains_unresolved(self):
        cases = []
        different = deepcopy(self.table)
        different['rows'][0]['role'] = 'Cargo 1: Engenheiro Civil'
        cases.append((self.quantity, [different]))
        duplicate = deepcopy(self.table)
        duplicate['rows'][1]['row'] = duplicate['rows'][0]['row']
        cases.append((self.quantity, [duplicate]))
        incorrect = deepcopy(self.table)
        incorrect['total'] += 1
        cases.append((self.quantity, [incorrect]))
        cases.extend([(self.quantity, []), (self.quantity, [self.table, self.table]),
                      ({**self.quantity, 'role': ''}, [self.table])])
        for quantity, tables in cases:
            with self.subTest(quantity=quantity, tables=len(tables)):
                self.assertEqual(compare_vacancy_quantities(quantity, tables)['state'], 'unresolved')

    def test_non_fixture_role_and_numbers_are_not_special_cases(self):
        quantity = {'role': 'Técnico de Informática', 'total': 17}
        table = {'total': 17, 'rows': [{'row': 1, 'role': 'Cargo 9: Técnico de Informática - Especialidade: Redes', 'count': 17}]}
        self.assertEqual(compare_vacancy_quantities(quantity, [table]), {'state': 'equal', 'authorized': 17, 'allocated': 17})

    def test_parenthetical_role_qualifiers_are_not_discarded(self):
        quantity = {'role': 'Engenheiro (civil)', 'total': 1}
        table = {'total': 1, 'rows': [{'row': 1, 'role': 'Cargo 1: Engenheiro (químico)', 'count': 1}]}
        self.assertEqual(compare_vacancy_quantities(quantity, [table])['state'], 'unresolved')

    def test_authorized_specialty_cannot_be_replaced_by_another_specialty(self):
        quantity = {'role': 'Analista de Sistemas - Especialidade: Redes', 'total': 1}
        table = {'total': 1, 'rows': [{'row': 1, 'role': 'Cargo 1: Analista de Sistemas - Especialidade: Dados', 'count': 1}]}
        self.assertEqual(compare_vacancy_quantities(quantity, [table])['state'], 'unresolved')
        table['rows'][0]['role'] = 'Cargo 1: Analista de Sistemas'
        self.assertEqual(compare_vacancy_quantities(quantity, [table])['state'], 'unresolved')
        table['rows'][0]['role'] = 'Cargo 1: Analista de Sistemas - Especialidade: Redes'
        self.assertEqual(compare_vacancy_quantities(quantity, [table])['state'], 'equal')


if __name__ == '__main__':
    unittest.main()
