"""Exercise exact allocation cells with changed roles, table positions and row geometry."""
from unittest import TestCase

from rebuild.native.cells import prove_cells
from rebuild.native.test_cells import candidates, cell
from rebuild.catalog.reviewed_allocation import _select_cells, validate_locators


LOCATORS = {'title_header': {'table': 1, 'cell': 0}, 'workplace_header': {'table': 1, 'cell': 1},
            'title': {'table': 1, 'cell': 3}, 'workplace': {'table': 1, 'cell': 4}}


def _alternate():
    native, layout = candidates()
    entries = []
    words = []
    for text, row, column, x, y in (
        ('Cargo', 7, 2, 220, 150), ('Local da Vaga', 7, 0, 20, 150),
        ('Remuneração', 7, 1, 120, 150), ('Técnica Ambiental', 8, 2, 220, 180),
        ('Serra Azul', 8, 0, 20, 180), ('Almenara', 9, 0, 20, 205),
        ('Serra Azul', 10, 0, 20, 230),
    ):
        tokens = text.split()
        entries.append(cell(text, [x, y, x + 15 * len(tokens), y + 10], row, column))
        for offset, token in enumerate(tokens):
            left = x + offset * 15
            words.append({'text': token, 'order': len(words), 'bbox': [left, y, left + 12, y + 10]})
    native['words'] = words
    layout['structures']['tables'] = [{'prov': [{'page_no': 2}], 'data': {'table_cells': []}},
                                      {'prov': [{'page_no': 2}], 'data': {'table_cells': entries}}]
    return native, layout, entries


class ReviewedAllocationPolicyTests(TestCase):
    def nominate(self, native, layout, **changes):
        locators = {**LOCATORS, **changes}
        return _select_cells(native, layout, prove_cells(native, layout), locators)

    def test_changed_title_left_workplace_and_original_table_offset(self):
        native, layout, _ = _alternate()
        proof = self.nominate(native, layout)
        self.assertEqual((proof['title'], proof['workplace']), ('Técnica Ambiental', 'Serra Azul'))
        self.assertEqual(proof['same_row'], {'table': 1, 'row': 8, 'cell_refs': [3, 4], 'native_y_overlap': [180, 190]})
        self.assertEqual(proof['cells']['workplace']['native_word_orders'], [7, 8])
        self.assertFalse(proof['fact_approval'])
        self.assertNotIn('role_code', proof)

    def test_nominations_cannot_override_literals_or_mix_tables(self):
        for locator in ({'table': 0, 'cell': 4}, {'table': 1, 'cell': 4, 'text': 'Another city'},
                        {'table': 1, 'cell': True}, {'table': 1, 'cell': 3}):
            with self.subTest(locator=locator), self.assertRaises(ValueError):
                validate_locators({**LOCATORS, 'workplace': locator})

    def test_wrong_header_neighbor_and_same_city_wrong_row_fail(self):
        native, layout, _ = _alternate()
        for key, index, reason in (
            ('workplace_header', 2, 'Local da Vaga'),
            ('workplace', 5, 'physical body row'),
            ('workplace', 6, 'physical body row'),
        ):
            with self.subTest(field=key, index=index), self.assertRaisesRegex(ValueError, reason):
                self.nominate(native, layout, **{key: {'table': 1, 'cell': index}})

    def test_equal_model_row_with_divided_physical_bands_fails(self):
        native, layout, entries = _alternate()
        entries[4]['bbox'].update(t=230, b=240)
        with self.assertRaisesRegex(ValueError, 'physical body row'):
            self.nominate(native, layout)

    def test_disturbed_columns_and_merged_cells_fail(self):
        native, layout, entries = _alternate()
        entries[1].update(start_col_offset_idx=3, end_col_offset_idx=4)
        with self.assertRaisesRegex(ValueError, 'named column'):
            self.nominate(native, layout)
        native, layout, entries = _alternate()
        entries[4].update(row_span=2, end_row_offset_idx=10)
        with self.assertRaisesRegex(ValueError, 'unmerged cells'):
            self.nominate(native, layout)

    def test_intervening_header_and_overlapping_layout_cell_fail(self):
        native, layout, entries = _alternate()
        for entry in entries[3:5]:
            entry.update(start_row_offset_idx=11, end_row_offset_idx=12)
        entries.append(cell('Local da Vaga', [20, 160, 65, 169], row=8))
        with self.assertRaisesRegex(ValueError, 'immediately follows'):
            self.nominate(native, layout)
        native, layout, entries = _alternate()
        entries.append(cell('Unexpected', [10, 180, 110, 190], row=8, columns=2))
        with self.assertRaisesRegex(ValueError, 'overlaps a selected'):
            self.nominate(native, layout)

    def test_unflagged_intervening_header_fails_in_layout_and_native(self):
        for in_layout in (True, False):
            with self.subTest(in_layout=in_layout):
                native, layout, entries = _alternate()
                for label, column, x in (('Função', 2, 240), ('Local de Prova', 0, 65)):
                    tokens = label.split()
                    box = [x, 162, x + 15 * len(tokens), 174]
                    if in_layout:
                        entries.append(cell(label, box, row=8, column=column))
                    for offset, token in enumerate(tokens):
                        left = x + offset * 15
                        native['words'].append({'text': token, 'order': len(native['words']),
                                                'bbox': [left, box[1], left + 12, box[3]]})
                if in_layout:
                    for entry in entries[3:7]:
                        entry['start_row_offset_idx'] += 1
                        entry['end_row_offset_idx'] += 1
                proof = prove_cells(native, layout)
                self.assertTrue(all(item['state'] == 'native_supported' for item in proof['cells']))
                self.assertTrue(any(item['cell_refs'] == [3, 4] for item in proof['associations']))
                reason = 'immediately follows' if in_layout else 'intervening native band'
                with self.assertRaisesRegex(ValueError, reason):
                    _select_cells(native, layout, proof, LOCATORS)

    def test_native_band_in_other_column_keeps_adjacent_values_supported(self):
        native, layout, _ = _alternate()
        native['words'].append({'text': 'Unrelated', 'order': len(native['words']), 'bbox': [121, 162, 131, 174]})
        self.assertEqual(self.nominate(native, layout)['workplace'], 'Serra Azul')

    def test_neighbor_on_wrong_physical_row_cannot_hide_intervening_native_text(self):
        native, layout, entries = _alternate()
        entries.append(cell('Local de Prova', [65, 162, 110, 174], row=8, column=1))
        for offset, token in enumerate(('Local', 'de', 'Prova')):
            left = 65 + offset * 15
            native['words'].append({'text': token, 'order': len(native['words']), 'bbox': [left, 162, left + 12, 174]})
        with self.assertRaisesRegex(ValueError, 'intervening native band'):
            self.nominate(native, layout)

    def test_even_empty_nonadjacent_layout_rows_are_outside_v1(self):
        native, layout, entries = _alternate()
        for entry in entries[3:]:
            entry['start_row_offset_idx'] += 1
            entry['end_row_offset_idx'] += 1
        with self.assertRaisesRegex(ValueError, 'immediately follows'):
            self.nominate(native, layout)
