"""One actual offline Docling conversion plus strict layout input/provenance fences."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from rebuild.native.adapter import NativeExtractionError
from rebuild.native.layout import layout_page, _manifest, _structures, _candidate

FIXTURE = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors/emater_2026_base.pdf'


class LayoutBoundaryTests(unittest.TestCase):
    def test_missing_models_changed_bytes_and_path_escape_fail(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(NativeExtractionError):
                _manifest(root / 'missing', [])
            artifact = root / 'weight.safetensors'
            artifact.write_bytes(b'one')
            record = {'path': 'weight.safetensors', 'bytes': 3, 'sha256': hashlib.sha256(b'one').hexdigest()}
            self.assertEqual(_manifest(root, [record]), [record])
            for changed in ({**record, 'sha256': '0' * 64}, {**record, 'path': '../weight.safetensors'}, {**record, 'bytes': 4}):
                with self.assertRaises(NativeExtractionError):
                    _manifest(root, [changed])
            (root / 'unmanifested.json').write_text('{}')
            with self.assertRaises(NativeExtractionError):
                _manifest(root, [record])

    def test_document_and_page_fences_precede_model_conversion(self):
        for raw, page in ((b'bad', 1), (FIXTURE.read_bytes(), 0), (FIXTURE.read_bytes(), 30), (FIXTURE.read_bytes(), True)):
            with self.subTest(page=page), self.assertRaises(NativeExtractionError):
                layout_page(raw, page, models_root=Path('/missing'), models_manifest=[])

    def test_crop_is_unresolved_full_page_context_and_coordinates_remain_explicit(self):
        structures = {'blocks': [{'prov': [{'page_no': 1, 'bbox': {'l': 1, 't': 2, 'r': 3, 'b': 4, 'coord_origin': 'BOTTOMLEFT'}}]}],
                      'tables': [], 'body': {}, 'groups': [], 'page': {'page_no': 1, 'size': {'width': 100, 'height': 200}}}
        output = _candidate({'document_sha256': 'a' * 64, 'page_count': 2}, 2, 'b' * 64, [],
                            {'status': 'success', 'docling_version': '2.145.0', 'docling_core_version': '2.106.0',
                             'structures': structures}, (1, 2, 20, 30))
        self.assertEqual(output['state'], 'unresolved')
        self.assertEqual(output['context']['scope'], 'full_original_page')
        self.assertEqual(output['structures']['blocks'][0]['prov'][0]['page_no'], 2)
        self.assertEqual(output['structures']['blocks'][0]['prov'][0]['bbox']['coord_origin'], 'BOTTOMLEFT')
        self.assertNotIn('accepted', output)

    def test_cross_page_provenance_and_huge_tables_are_rejected(self):
        base = {'blocks': [{'prov': [{'page_no': 2}]}], 'tables': [], 'body': {}, 'groups': [], 'page': {}}
        with self.assertRaises(NativeExtractionError):
            _structures(base, 2)
        base['blocks'] = []
        base['tables'] = [{'data': {'num_rows': 10000000, 'num_cols': 8, 'table_cells': []}}]
        with self.assertRaises(NativeExtractionError):
            _structures(base, 2)


@unittest.skipUnless(os.environ.get('DENTRO_LAYOUT_MODELS') and os.environ.get('DENTRO_LAYOUT_MANIFEST'), 'Explicit offline model mounts required')
class ActualLayoutTests(unittest.TestCase):
    def test_one_official_page_without_a_passwd_entry_retains_original_provenance(self):
        raw = FIXTURE.read_bytes()
        original = subprocess.Popen
        no_passwd_entry = ('import pwd\n'
                           'def unmapped_user(uid): raise KeyError(uid)\n'
                           'pwd.getpwuid = unmapped_user\n')
        workers = []

        def launch(command, *args, **kwargs):
            if command[1:3] == ['-B', '-c'] and command[-3] == '--worker':
                workers.append(command)
                self.assertNotIn('HOME', kwargs['env'])
                command = [*command[:3], no_passwd_entry + command[3], *command[4:]]
            return original(command, *args, **kwargs)

        with patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch):
            result = layout_page(raw, 2, models_root=Path(os.environ['DENTRO_LAYOUT_MODELS']),
                                 models_manifest=json.loads(Path(os.environ['DENTRO_LAYOUT_MANIFEST']).read_bytes()))
        self.assertEqual(len(workers), 1)
        self.assertEqual(result['document_sha256'], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result['page'], 2)
        self.assertEqual(result['page_map'], {'1': 2})
        self.assertEqual(result['configuration']['ocr'], False)
        self.assertEqual(result['configuration']['device'], 'cpu')
        self.assertEqual(result['conversion_status'], 'success')
        self.assertEqual(result['state'], 'layout_candidate')
        self.assertEqual(len(result['structures']['tables']), 1)
        def pages(value):
            if isinstance(value, dict):
                if 'page_no' in value:
                    yield value['page_no']
                for item in value.values():
                    yield from pages(item)
            elif isinstance(value, list):
                for item in value:
                    yield from pages(item)
        self.assertEqual(set(pages(result['structures'])), {2})
        table = result['structures']['tables'][0]
        self.assertGreater(len(table['data']['table_cells']), 0)
        self.assertTrue(all('coord_origin' in cell['bbox'] for cell in table['data']['table_cells'] if cell['bbox'] is not None))
        self.assertNotIn('accepted', result)
        self.assertNotIn('markdown', result)


if __name__ == '__main__':
    unittest.main()
