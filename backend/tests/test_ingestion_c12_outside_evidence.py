"""Check official retained evidence used to assess the outside-sample records."""
import gzip
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[2]


def fixture(name):
    return gzip.decompress((ROOT / ('backend/tests/fixtures/c12-outside-' + name + '.html.gz')).read_bytes()).decode('utf-8')


class Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables = []
        self.text = []
        self.table = self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.table = []
        elif tag == 'tr' and self.table is not None:
            self.row = []
        elif tag in ('td', 'th') and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        self.text.append(data)
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in ('td', 'th') and self.cell is not None:
            self.row.append(' '.join(''.join(self.cell).split()))
            self.cell = None
        elif tag == 'tr' and self.row is not None:
            self.table.append(self.row)
            self.row = None
        elif tag == 'table' and self.table is not None:
            self.tables.append(self.table)
            self.table = None


class OutsideEvidenceTest(unittest.TestCase):
    def test_authorized_cgu_vacancies_match_complete_opening_table(self):
        agency_parser = Tables()
        agency_parser.feed(fixture('cgu'))
        agency = ' '.join(' '.join(agency_parser.text).split())
        self.assertIn('Portaria MGI nº 5.093', agency)
        self.assertIn('São 60 vagas', agency)
        parser = Tables()
        parser.feed(fixture('cguedital'))
        candidates = [table for table in parser.tables if len(table) >= 3
                      and any('Vagas imediatas' in value for value in table[0])]
        table, = candidates
        self.assertIn('Limite de aprovados', table[0][-1])
        self.assertEqual(table[1][7], 'TOTAL')
        self.assertEqual(table[1][13], 'TOTAL')
        rows = table[2:]
        self.assertTrue(all(len(row) == 14 and row[7].isdigit() for row in rows))
        self.assertEqual(sum(int(row[7]) for row in rows), 60)
        self.assertEqual(sum(int(row[7]) for row in rows if 'Tecnologia da Informação' in row[0]), 30)
        self.assertNotEqual(sum(int(row[13]) for row in rows), 60)
        self.assertIn('Portaria MGI nº 5.093', ' '.join(' '.join(parser.text).split()))

    def test_receita_order_and_career_scope_are_official(self):
        index = unescape(fixture('mgi-index'))
        agency = unescape(fixture('receita'))
        self.assertIn('PORTARIA/MGI Nº 5.505, DE 3 DE JULHO DE 2026', index)
        self.assertIn('116 cargos de Analista-Tributário', agency)
        self.assertIn('30 de Auditor-Fiscal', agency)

    def test_historical_cgu_mismatch_remains_in_the_comparison(self):
        import json
        result = json.loads((ROOT / 'docs/verification/ingestion-v2-c12-result.json').read_text())
        self.assertEqual(result['gate'], 'failed')
        self.assertEqual(result['outside_benchmark_scope'], [])
        self.assertEqual(result['unexpected_active'], ['auto-fad933a23687b5d8310048e9'])
        replay = json.loads((ROOT / 'docs/verification/c12-case-replays/cgu-allocation.json').read_text())
        self.assertEqual(len(replay['authorization_links']), 1)
        self.assertFalse(replay['authorization_links'][0]['allocation_complete'])
        self.assertTrue(any(item['stage'] == 'authorized' for item in replay['active_items']))
