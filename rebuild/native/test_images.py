"""Actual CPU image placements and a clearly synthetic native-plus-bitmap page."""
import copy
import hashlib
import io
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfReader, PdfWriter
from pypdf.generic import ContentStream, DecodedStreamObject, DictionaryObject, NameObject, ArrayObject, NumberObject
from rebuild.native.adapter import NativeExtractionError, extract_page
from rebuild.native.images import inspect_images, plan_image_regions, recover_image_regions
from rebuild.extraction.validation import decide

FIXTURES = Path(__file__).resolve().parents[2] / 'tests/fixtures/collectors'


def synthetic_mixed(*, clipped=False, nested=False, overlapping=False, top_and_nested=False):
    image = Image.new('RGB', (600, 800), 'white')
    ImageDraw.Draw(image).text((100, 400), 'RECOVERY 2468', fill='black', font=ImageFont.load_default(size=32))
    pdf = io.BytesIO()
    image.save(pdf, format='PDF', resolution=72)
    writer = PdfWriter()
    bitmap_page = PdfReader(io.BytesIO(pdf.getvalue())).pages[0]
    page = writer.add_page(bitmap_page)
    if overlapping:page.merge_page(bitmap_page)
    page.merge_page(PdfReader(FIXTURES / 'mg_two_pages.pdf').pages[0])
    content = page.get_contents().get_data()
    if nested:
        form = DecodedStreamObject()
        form.set_data(content)
        form.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
                     NameObject('/BBox'): ArrayObject([NumberObject(n) for n in (0, 0, 600, 800)]),
                     NameObject('/Resources'): page['/Resources']})
        reference = writer._add_object(form)
        if top_and_nested:
            resources = DictionaryObject(dict(page['/Resources']))
            objects = DictionaryObject(dict(resources['/XObject']))
            objects[NameObject('/Nested')] = reference
            resources[NameObject('/XObject')] = objects
            page[NameObject('/Resources')] = resources
            content += b'\nq /Nested Do Q\n'
        else:
            page[NameObject('/Resources')] = DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/Nested'): reference})})
            content = b'q /Nested Do Q\n'
    if clipped:
        content = b'q 0 0 300 800 re W n\n' + content + b'\nQ\n'
    stream = ContentStream(None, writer)
    stream.set_data(content)
    page.replace_contents(stream)
    output = io.BytesIO()
    writer.write(output)
    return output.getvalue()


class ImagePlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = synthetic_mixed()
        cls.native = extract_page(cls.raw, 1)
        cls.images = inspect_images(cls.raw, 1)
        cls.request = {'request_id': 'synthetic-unresolved-body', 'placement': 0, 'crop': (80, 380, 470, 460)}

    def test_actual_synthetic_mixed_page_exposes_real_object_and_recovers_only_requested_crop(self):
        self.assertEqual(len(self.images['placements']), 1)
        placement = self.images['placements'][0]
        self.assertEqual(placement['bbox'], [0., 0., 600., 800.])
        self.assertEqual(placement['issues'], [])
        source = PdfReader(io.BytesIO(self.raw))
        reference = source.pages[0]['/Resources']['/XObject']
        refs = [item.get_object().indirect_reference.idnum for item in reference.values()]
        self.assertIn(placement['object_ref'][0], refs)
        original_native = copy.deepcopy(self.native)
        result = recover_image_regions(self.raw, self.native, self.images, [self.request])
        self.assertEqual(result['plan']['regions'][0]['state'], 'eligible')
        self.assertEqual(len(result['observations']), 1)
        candidate = result['observations'][0]['candidate']
        self.assertEqual(candidate['document_sha256'], hashlib.sha256(self.raw).hexdigest())
        self.assertEqual(candidate['requested_crop'], list(self.request['crop']))
        self.assertIn('2468', [word['text'] for word in candidate['words']])
        self.assertNotIn('FIRST', [word['text'] for word in candidate['words']])
        self.assertEqual(self.native, original_native)
        self.assertNotIn('accepted', result)

    def test_actual_emater_logos_are_real_bounded_placements_without_automatic_ocr(self):
        raw = (FIXTURES / 'emater_2026_base.pdf').read_bytes()
        native, images = extract_page(raw, 2), inspect_images(raw, 2)
        self.assertEqual(len(images['placements']), 2)
        self.assertEqual(images['placements'][0]['object_ref'], [11, 0])
        self.assertAlmostEqual(images['placements'][0]['bbox'][1], 803.973, places=6)
        self.assertEqual(images['placements'][1]['object_ref'], [13, 0])
        self.assertEqual(images['placements'][1]['bbox'][:2], [239.75, 24.3])
        original = shutil.which
        def no_engine(name):
            if name == 'tesseract':raise AssertionError('Decorative images started OCR')
            return original(name)
        with patch('rebuild.native.ocr.shutil.which', side_effect=no_engine):
            result = recover_image_regions(raw, native, images, [])
        self.assertEqual(result['observations'], [])
        self.assertEqual(result['plan']['unrequested_placements'], [0, 1])

    def test_outline_scan_does_not_invent_a_body_image(self):
        raw = (FIXTURES / 'scanned_official_act.pdf').read_bytes()
        native, images = extract_page(raw, 1), inspect_images(raw, 1)
        self.assertEqual(native['words'], [])
        self.assertEqual(len(images['placements']), 2)
        self.assertTrue(all(item['bbox'][0] > 550 for item in images['placements']))
        self.assertTrue(any('image_outside_page' in item['issues'] for item in images['placements']))
        self.assertIn({'code': 'vector_content_unclassified'}, images['issues'])
        self.assertEqual(recover_image_regions(raw, native, images, [])['observations'], [])

    def test_clipping_and_nested_form_images_are_retained_pending(self):
        for options, code in [({'clipped': True}, 'image_clipping_unresolved'), ({'nested': True}, 'nested_or_unmapped_image')]:
            with self.subTest(options=options):
                raw = synthetic_mixed(**options)
                native, images = extract_page(raw, 1), inspect_images(raw, 1)
                self.assertEqual(len(images['placements']), 1)
                self.assertIn(code, images['placements'][0]['issues'])
                result = recover_image_regions(raw, native, images, [self.request])
                self.assertEqual(result['plan']['regions'][0]['state'], 'pending')
                self.assertEqual(result['observations'], [])

    def test_native_overlap_and_budgets_preserve_independent_eligible_work(self):
        word = self.native['words'][0]
        requests = [{'request_id': 'native-overlap', 'placement': 0, 'crop': tuple(word['bbox'])},
                    {'request_id': 'too-many-pixels', 'placement': 0, 'crop': (0, 0, 600, 800)},
                    *[{**self.request, 'request_id': 'job-' + str(index), 'crop': (80, 380 + index * 85, 470, 460 + index * 85)} for index in range(3)]]
        plan = plan_image_regions(self.native, self.images, requests)
        self.assertIn('successful_native_overlap', plan['regions'][0]['reasons'])
        self.assertIn(word['order'], plan['regions'][0]['native_overlap_refs'])
        self.assertIn('crop_pixel_budget', plan['regions'][1]['reasons'])
        self.assertEqual([row['state'] for row in plan['regions'][2:]], ['eligible', 'eligible', 'pending'])
        self.assertIn('ocr_job_budget', plan['regions'][-1]['reasons'])
        self.assertEqual(plan, plan_image_regions(self.native, self.images, requests))

    def test_identical_crop_alias_does_not_consume_budget_or_repeat_physical_ocr(self):
        requests = [self.request, {**self.request, 'request_id': 'same-crop-alias'},
                    {**self.request, 'request_id': 'independent-B', 'crop': (80, 470, 470, 540)}]
        launches = []
        original = subprocess.Popen
        def launch(command, *args, **kwargs):
            if command[0].endswith('/tesseract') and command[-1] == 'tsv':launches.append(command)
            return original(command, *args, **kwargs)
        with patch('rebuild.native.adapter.subprocess.Popen', side_effect=launch):
            result = recover_image_regions(self.raw, self.native, self.images, requests)
        self.assertEqual(len(launches), 2)
        self.assertEqual(len(result['observations']), 2)
        self.assertEqual(result['observations'][0]['aliases'], ['same-crop-alias'])
        self.assertEqual(result['plan']['regions'][1]['alias_of'], self.request['request_id'])
        self.assertEqual(result['plan']['regions'][2]['state'], 'eligible')

    def test_aliases_retain_original_boundary_failure_without_claiming_work(self):
        original = shutil.which
        def executable(name):return '/bin/false' if name == 'tesseract' else original(name)
        with patch('rebuild.native.ocr.shutil.which', side_effect=executable):
            result = recover_image_regions(self.raw, self.native, self.images,
                [self.request, {**self.request, 'request_id': 'failed-alias'}])
        self.assertEqual(result['observations'], [])
        self.assertTrue(all(row['state'] == 'pending' for row in result['plan']['regions']))
        self.assertEqual(result['plan']['regions'][0]['reasons'], result['plan']['regions'][1]['reasons'])

    def test_top_level_and_nested_same_box_cannot_share_an_invented_object_reference(self):
        raw = synthetic_mixed(nested=True, top_and_nested=True)
        images = inspect_images(raw, 1)
        self.assertEqual(len(images['placements']), 2)
        self.assertTrue(all(item['object_ref'] is None for item in images['placements']))
        self.assertTrue(all('image_object_mapping_ambiguous' in item['issues'] for item in images['placements']))

    def test_outward_pixel_rounding_cannot_ocr_neighboring_native_word(self):
        word = self.native['words'][1]
        x0, y0, _, y1 = word['bbox']
        request = {'request_id': 'rounding-neighbor', 'placement': 0, 'crop': (x0 - 2, y0, x0 - .01, y1)}
        result = plan_image_regions(self.native, self.images, [request])['regions'][0]
        self.assertEqual(result['state'], 'pending')
        self.assertIn(word['order'], result['native_overlap_refs'])

    def test_actual_overlapping_images_are_preserved_and_not_recovered(self):
        raw = synthetic_mixed(overlapping=True)
        native, images = extract_page(raw, 1), inspect_images(raw, 1)
        self.assertEqual(len(images['placements']), 2)
        result = recover_image_regions(raw, native, images, [self.request])
        self.assertIn('other_image_overlap', result['plan']['regions'][0]['reasons'])
        self.assertEqual(result['observations'], [])

    def test_context_geometry_and_request_validation_fail_before_recovery(self):
        for key, value in [('document_sha256', '0' * 64), ('page', 2), ('width', 601)]:
            altered = copy.deepcopy(self.images)
            altered[key] = value
            with self.subTest(key=key), self.assertRaises(NativeExtractionError):
                plan_image_regions(self.native, altered, [self.request])
        for request in ({**self.request, 'crop': (-1, 0, 10, 10)}, {**self.request, 'placement': True},
                        {**self.request, 'crop': (0, 0, float('nan'), 10)}):
            with self.subTest(request=request), self.assertRaises(NativeExtractionError):
                plan_image_regions(self.native, self.images, [request])
        with self.assertRaises(NativeExtractionError):
            recover_image_regions(self.raw + b'changed', self.native, self.images, [self.request])

    def test_native_only_has_no_placements_and_repeated_inspection_is_deterministic(self):
        raw = (FIXTURES / 'mg_two_pages.pdf').read_bytes()
        native, images = extract_page(raw, 1), inspect_images(raw, 1)
        self.assertEqual(images['placements'], [])
        self.assertEqual(recover_image_regions(raw, native, images, [])['observations'], [])
        self.assertEqual(self.images, inspect_images(self.raw, 1))

    def test_actual_long_native_word_outside_image_crop_uses_canonical_d2_bound(self):
        from rebuild.native.test_uncovered import long_native_fixture
        writer = PdfWriter()
        source = writer.add_page(PdfReader(io.BytesIO(self.raw)).pages[0])
        source.merge_page(PdfReader(io.BytesIO(long_native_fixture())).pages[0])
        output = io.BytesIO();writer.write(output);raw = output.getvalue()
        native, images = extract_page(raw, 1), inspect_images(raw, 1)
        self.assertTrue(any(len(word['text']) == 5000 and word['bbox'][3] < 100 for word in native['words']))
        context = {'content_digest': native['document_sha256'], 'page_count': native['page_count'],
                   'method_name': native['method']['name'], 'method_version': native['method']['version']}
        self.assertEqual(decide(native, context, 1)['state'], 'native_evidence')
        self.assertEqual(plan_image_regions(native, images, [self.request])['regions'][0]['state'], 'eligible')

    def test_malformed_page_and_missing_process_never_create_placements(self):
        for raw, page in [(b'', 1), (self.raw[:-100], 1), (self.raw, 0), (self.raw, 2), (self.raw, True)]:
            with self.subTest(page=page), self.assertRaises(NativeExtractionError):inspect_images(raw, page)
        with patch('rebuild.native.images.shutil.which', return_value=None), self.assertRaises(NativeExtractionError):
            inspect_images(self.raw, 1)


if __name__ == '__main__':
    unittest.main()
