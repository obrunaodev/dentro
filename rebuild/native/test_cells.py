"""Exact cell text and physical-row counterexamples, with labels confined to tests."""
import copy
import hashlib
import json
from pathlib import Path
import unittest

from rebuild.native.cells import prove_cells


def cell(text, box, row=0, column=0, rows=1, columns=1, origin='TOPLEFT'):
    return {'text': text, 'bbox': dict(zip(('l', 't', 'r', 'b'), box), coord_origin=origin),
            'start_row_offset_idx': row, 'end_row_offset_idx': row + rows, 'row_span': rows,
            'start_col_offset_idx': column, 'end_col_offset_idx': column + columns, 'col_span': columns}


def candidates():
    native = {'document_sha256': 'a' * 64, 'page': 2, 'width': 600, 'height': 800, 'units': 'pt',
              'method': {'name': 'poppler-bbox-layout', 'version': '25.03.0'},
              'words': [{'order': 0, 'text': 'Analista', 'bbox': [10, 10, 40, 20]},
                        {'order': 1, 'text': '100,00', 'bbox': [100, 10, 140, 20]},
                        {'order': 2, 'text': '100,00', 'bbox': [100, 40, 140, 50]}]}
    layout = {'document_sha256': 'a' * 64, 'page': 2, 'page_map': {'1': 2}, 'structures': {
        'page': {'page_no': 2, 'size': {'width': 600, 'height': 800}},
        'tables': [{'prov': [{'page_no': 2}], 'data': {'table_cells':
                    [cell('Analista', [10, 10, 40, 20]), cell('100,00', [100, 10, 140, 20], column=1)]}}]}}
    return native, layout


class CellProofTests(unittest.TestCase):
    def test_supported_cells_and_pair_return_refs_without_text_or_input_mutation(self):
        native, layout = candidates()
        original = copy.deepcopy((native, layout))
        proof = prove_cells(native, layout)
        self.assertEqual([item['state'] for item in proof['cells']], ['native_supported'] * 2)
        self.assertEqual([item['native_word_orders'] for item in proof['cells']], [[0], [1]])
        self.assertEqual(proof['associations'][0]['native_y_overlap'], [10, 20])
        self.assertFalse(proof['fact_approval'])
        self.assertNotIn('Analista', json.dumps(proof))
        self.assertEqual((native, layout), original)

    def test_altered_digit_remains_pending_without_fuzzy_numeric_correction(self):
        native, layout = candidates()
        layout['structures']['tables'][0]['data']['table_cells'][1]['text'] = '100,01'
        proof = prove_cells(native, layout)
        self.assertEqual(proof['cells'][1]['reason'], 'native_text_mismatch_in_cell')
        self.assertEqual(proof['associations'], [])

    def test_same_model_row_with_value_in_wrong_physical_row_never_associates(self):
        native, layout = candidates()
        layout['structures']['tables'][0]['data']['table_cells'][1]['bbox'].update(t=40, b=50)
        proof = prove_cells(native, layout)
        self.assertEqual([item['state'] for item in proof['cells']], ['native_supported'] * 2)
        self.assertEqual(proof['associations'], [])
        self.assertEqual(proof['pending_associations'][0]['reason'], 'physical_row_mismatch')

    def test_matching_text_elsewhere_does_not_fill_a_missing_cell(self):
        native, layout = candidates()
        native['words'].pop(1)
        proof = prove_cells(native, layout)
        self.assertEqual(proof['cells'][0]['state'], 'native_supported')
        self.assertEqual(proof['cells'][1]['reason'], 'native_words_missing_in_cell')

    def test_empty_vertical_gap_is_not_physical_row_overlap(self):
        native, layout = candidates()
        native['words'] = [{'order': 0, 'text': 'Analista', 'bbox': [10, 10, 40, 20]},
                           {'order': 1, 'text': 'Gerente', 'bbox': [10, 40, 40, 50]},
                           {'order': 2, 'text': '100,00', 'bbox': [100, 25, 140, 35]}]
        entries = layout['structures']['tables'][0]['data']['table_cells']
        entries[0].update(text='Analista Gerente', bbox={'l': 10, 't': 10, 'r': 40, 'b': 50, 'coord_origin': 'TOPLEFT'})
        entries[1]['bbox'].update(t=25, b=35)
        proof = prove_cells(native, layout)
        self.assertEqual([item['state'] for item in proof['cells']], ['native_supported'] * 2)
        self.assertEqual(proof['associations'], [])
        self.assertEqual(proof['pending_associations'][0]['reason'], 'physical_row_mismatch')

    def test_multiple_disjoint_shared_lines_remain_ambiguous(self):
        native, layout = candidates()
        native['words'] = [{'order': 0, 'text': 'Analista', 'bbox': [10, 10, 40, 20]},
                           {'order': 1, 'text': 'Gerente', 'bbox': [10, 40, 40, 50]},
                           {'order': 2, 'text': '100,00', 'bbox': [100, 10, 140, 20]},
                           {'order': 3, 'text': '200,00', 'bbox': [100, 40, 140, 50]}]
        entries = layout['structures']['tables'][0]['data']['table_cells']
        entries[0].update(text='Analista Gerente', bbox={'l': 10, 't': 10, 'r': 40, 'b': 50, 'coord_origin': 'TOPLEFT'})
        entries[1].update(text='100,00 200,00', bbox={'l': 100, 't': 10, 'r': 140, 'b': 50, 'coord_origin': 'TOPLEFT'})
        proof = prove_cells(native, layout)
        self.assertEqual(proof['associations'], [])
        self.assertEqual(proof['pending_associations'][0]['reason'], 'physical_row_ambiguous')

    def test_comparison_budget_preserves_first_supported_pair_and_pending_range(self):
        native, layout = candidates()
        native['words'].extend({'order': index, 'text': 'noise', 'bbox': [300, 100, 310, 110]} for index in range(3, 10000))
        entries = layout['structures']['tables'][0]['data']['table_cells']
        entries.extend(cell('missing', [200, 200, 220, 210], row=index) for index in range(1, 204))
        proof = prove_cells(native, layout)
        self.assertEqual(proof['associations'][0]['cell_refs'], [0, 1])
        self.assertEqual(len(proof['cells']), 200)
        self.assertEqual(proof['pending_cell_ranges'], [{'table': 0, 'start_cell': 200, 'end_cell_exclusive': 205,
                                                       'reason': 'cell_comparison_budget_exhausted'}])
        self.assertEqual(native['words'][0]['text'], 'Analista')

    def test_foreign_document_page_and_table_provenance_fail_closed(self):
        for change in ('document', 'page', 'provenance'):
            native, layout = candidates()
            if change == 'document':
                layout['document_sha256'] = 'b' * 64
            elif change == 'page':
                layout['page'] = 1
            else:
                layout['structures']['tables'][0]['prov'][0]['page_no'] = 1
            with self.subTest(change=change), self.assertRaises(ValueError):
                prove_cells(native, layout)

    def test_native_word_reference_ids_remain_bounded(self):
        native, layout = candidates()
        native['words'] = [{**native['words'][0], 'order': 100000}]
        with self.assertRaises(ValueError):
            prove_cells(native, layout)

    def test_bottom_left_conversion_is_explicit_and_preserves_references(self):
        native, layout = candidates()
        layout['structures']['tables'][0]['data']['table_cells'][1]['bbox'] = {
            'l': 100, 't': 790, 'r': 140, 'b': 780, 'coord_origin': 'BOTTOMLEFT'}
        proof = prove_cells(native, layout)
        self.assertEqual(proof['cells'][1]['source_coord_origin'], 'BOTTOMLEFT')
        self.assertEqual(proof['cells'][1]['page_bbox'], [100, 10, 140, 20])
        self.assertEqual(len(proof['associations']), 1)

    def test_merged_association_and_duplicate_grid_stay_pending(self):
        native, layout = candidates()
        entries = layout['structures']['tables'][0]['data']['table_cells']
        entries[1].update(row_span=2, end_row_offset_idx=2)
        proof = prove_cells(native, layout)
        self.assertEqual(proof['cells'][1]['state'], 'native_supported')
        self.assertEqual(proof['pending_associations'][0]['reason'], 'merged_cell_association_unresolved')
        entries.append(copy.deepcopy(entries[0]))
        proof = prove_cells(native, layout)
        self.assertEqual(proof['cells'][0]['reason'], 'cell_grid_ambiguous')

    def test_partial_missing_cell_does_not_withdraw_an_independent_supported_pair(self):
        native, layout = candidates()
        layout['structures']['tables'][0]['data']['table_cells'].append(cell('2', [200, 10, 210, 20], column=2))
        proof = prove_cells(native, layout)
        self.assertEqual(len(proof['associations']), 1)
        self.assertEqual(proof['pending_cell_refs'], [{'table': 0, 'cell': 2, 'reason': 'native_words_missing_in_cell'}])
        self.assertFalse(proof['fact_approval'])

    def test_actual_emater_role_salary_pair_has_exact_native_word_and_y_proof(self):
        from rebuild.native.adapter import extract_page
        raw = (Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/emater_2026_base.pdf').read_bytes()
        native = extract_page(raw, 2)
        layout = {'document_sha256': hashlib.sha256(raw).hexdigest(), 'page': 2, 'page_map': {'1': 2}, 'structures': {
            'page': {'page_no': 2, 'size': {'width': native['width'], 'height': native['height']}},
            'tables': [{'prov': [{'page_no': 2}], 'data': {'table_cells': [
                cell('Analista de Sistemas I', [57.24, 667.15, 126.55260000000001, 675.1899999999999], row=15),
                cell('R$ 5.516,72', [491.14, 667.15, 529.64356, 675.1899999999999], row=15, column=7)]}}]}}
        proof = prove_cells(native, layout)
        self.assertEqual([item['native_word_orders'] for item in proof['cells']], [[358, 359, 360, 361], [421, 422]])
        self.assertEqual(proof['associations'], [{'table': 0, 'row': 15, 'cell_refs': [0, 1], 'native_y_overlap': [667.15, 675.19]}])


if __name__ == '__main__':
    unittest.main()
