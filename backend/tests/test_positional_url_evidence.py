"""Exercise wrapped URL provenance using real PDF parsers and private official evidence."""
import hashlib
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
import sys
from unittest.mock import patch

from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.pdf_text import native_pdf_page
from app.positional_url_evidence import _candidates, pinned_pdf, quality_with_url_proof

PREFIX = 'https://example.org/doc/FILE_'
SUFFIX = '25.0.123_2.pdf'


def sample_pdf(path, extra=''):
    writer = PdfWriter()
    page = writer.add_blank_page(width=595, height=842)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    content = DecodedStreamObject()
    content.set_data(('BT /F1 10 Tf 1 0 0 1 36 766 Tm (Decision:) Tj '
        '1 0 0 1 85 766 Tm (' + PREFIX + ') Tj 1 0 0 1 36 753 Tm (' + SUFFIX + ') Tj '
        '1 0 0 1 36 700 Tm (Official publication contains sufficient readable text for quality checks.) Tj '
        '1 0 0 1 36 680 Tm (Reference 2025, salary 5000.00 and deadline 10/11/2026.) Tj '
        + ('1 0 0 1 36 650 Tm (' + extra + ') Tj ' if extra else '') + 'ET').encode())
    page[NameObject('/Contents')] = writer._add_object(content)
    with open(path, 'wb') as output:
        writer.write(output)


class PositionalURLTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = str(Path(self.folder.name) / 'sample.pdf')
        sample_pdf(self.path)
        self.digest = hashlib.sha256(Path(self.path).read_bytes()).hexdigest()
        self.native = native_pdf_page(self.path, 1)
        self.page = {'page': 1, 'text': self.native['text'].replace(PREFIX + '\n' + SUFFIX, PREFIX + SUFFIX),
                     'independent_verification': True, 'uncertain': False, 'verification': {'accepted': True}}

    def check(self, page=None, native=None, digest=None, revalidate=False):
        return quality_with_url_proof(self.path, digest or self.digest, page or self.page,
                                      native or self.native, revalidate=revalidate)

    def test_real_pdf_requires_proof_and_stored_revalidation(self):
        page, check = self.check()
        self.assertEqual(check['reason'], 'url_continuation_verified')
        self.assertTrue(self.check(page=page, revalidate=True)[1]['accepted'])
        for proof in (None, {**page['url_continuation_proof'], 'page': 2},
                      {**page['url_continuation_proof'], 'digest': '0' * 64}):
            self.assertFalse(self.check(page={**page, 'url_continuation_proof': proof}, revalidate=True)[1]['accepted'])
        self.assertFalse(self.check(digest='0' * 64)[1]['accepted'])

    def test_proof_entrypoint_does_not_authorize_a_normal_page(self):
        candidate = {**self.page, 'text': self.native['text']}
        self.assertEqual(self.check(page=candidate)[1]['reason'], 'positional_proof_not_required')

    def test_changed_and_omitted_numbers_or_url_are_rejected(self):
        for text in (self.page['text'].replace('25.0.123', '25.1.123'),
                     self.page['text'].replace(SUFFIX, ''),
                     self.page['text'].replace('5000.00', '5000.01'),
                     self.page['text'].replace('10/11/2026', '10/11/2027'),
                     self.page['text'].replace(PREFIX + SUFFIX, 'https://elsewhere.example/file.pdf'),
                     self.page['text'].replace(SUFFIX, SUFFIX + '9')):
            with self.subTest(text=text):
                self.assertFalse(self.check(page={**self.page, 'text': text})[1]['accepted'])
        self.assertFalse(self.check(page={**self.page, 'independent_verification': False})[1]['accepted'])

    def test_stale_native_and_repeated_candidate_are_rejected(self):
        self.assertFalse(self.check(native={**self.native, 'text': self.native['text'] + ' 25.0'})[1]['accepted'])
        self.assertFalse(self.check(page={**self.page, 'text': self.page['text'] + ' ' + PREFIX + SUFFIX})[1]['accepted'])

    def test_secondary_parser_must_independently_match_both_fragments(self):
        from pypdf import PdfReader
        real = PdfReader(self.path)
        actual = real.pages[0].extract_text()
        for secondary in (actual.replace(PREFIX, 'https://example.org/other_'),
                          actual.replace(SUFFIX, '25.1.123_2.pdf'),
                          actual.replace(PREFIX + '\n' + SUFFIX, PREFIX + '\nintervening text\n' + SUFFIX)):
            with self.subTest(secondary=secondary), patch.object(type(real.pages[0]), 'extract_text', return_value=secondary):
                self.assertFalse(self.check()[1]['accepted'])

    def test_same_missing_number_elsewhere_in_actual_pdf_is_rejected(self):
        sample_pdf(self.path, extra='Other separate value 25.0')
        digest = hashlib.sha256(Path(self.path).read_bytes()).hexdigest()
        native = native_pdf_page(self.path, 1)
        text = native['text'].replace(PREFIX + '\n' + SUFFIX, PREFIX + SUFFIX).replace('Other separate value 25.0', 'Other separate value')
        page = {'page': 1, 'text': text, 'independent_verification': True, 'uncertain': False, 'verification': {'accepted': True}}
        self.assertFalse(quality_with_url_proof(self.path, digest, page, native)[1]['accepted'])

    def test_unrelated_repeated_number_cannot_be_dropped_during_url_exception(self):
        sample_pdf(self.path, extra='Other separate value 2025')
        digest = hashlib.sha256(Path(self.path).read_bytes()).hexdigest()
        native = native_pdf_page(self.path, 1)
        text = native['text'].replace(PREFIX + '\n' + SUFFIX, PREFIX + SUFFIX).replace('Other separate value 2025', 'Other separate value')
        page = {'page': 1, 'text': text, 'independent_verification': True, 'uncertain': False, 'verification': {'accepted': True}}
        self.assertFalse(quality_with_url_proof(self.path, digest, page, native)[1]['accepted'])

    def test_stored_page_is_revalidated_in_a_bounded_child(self):
        from app.ingestion_pdf import run_page_process
        page, check = self.check()
        payload = Path(self.folder.name) / 'input.json'
        def run(candidate):
            payload.write_text(json.dumps({'digest': self.digest, 'page': candidate, 'native': self.native}))
            return run_page_process([sys.executable, '-m', 'app.ingestion_url_proof_cpu', self.path, str(payload)], 10)['pages'][0]['validation']
        self.assertEqual(run(page), check)
        page.pop('url_continuation_proof')
        self.assertFalse(run(page)['accepted'])

    def test_cached_vision_child_reruns_ocr_but_keeps_proof_candidate_rejected(self):
        from app.ingestion_vision_reverify_cpu import main
        prior = {**self.page, 'model': 'fixture', 'verification_version': 3}
        payload = Path(self.folder.name) / 'input.json'
        payload.write_text(json.dumps({'digest': self.digest, 'page': prior, 'native': self.native}))
        output = io.StringIO()
        with patch.object(sys, 'argv', ['reverify', self.path, str(payload)]), \
                patch('app.document_stages.recognize_page', return_value={'text': self.page['text'], 'confidence': 95}) as ocr, \
                contextlib.redirect_stdout(output):
            main()
        result = json.loads(output.getvalue())
        ocr.assert_called_once()
        self.assertTrue(result['page']['independent_verification'])
        self.assertIn('url_continuation_proof', result['page'])
        self.assertEqual(result['validation']['reason'], 'numeric_evidence_missing')
        self.assertFalse(result['validation']['accepted'])

    def test_legacy_cached_vision_child_still_accepts_input_without_digest(self):
        from app.ingestion_vision_reverify_cpu import main
        prior = {**self.page, 'model': 'fixture', 'verification_version': 2}
        payload = Path(self.folder.name) / 'legacy.json'
        payload.write_text(json.dumps({'page': prior, 'native': self.native}))
        output = io.StringIO()
        with patch.object(sys, 'argv', ['reverify', self.path, str(payload)]), \
                patch('app.document_stages.recognize_page', return_value={'text': self.page['text'], 'confidence': 95}) as ocr, \
                contextlib.redirect_stdout(output):
            main()
        result = json.loads(output.getvalue())
        ocr.assert_called_once()
        self.assertNotIn('url_continuation_proof', result['page'])
        self.assertEqual(result['validation']['reason'], 'numeric_evidence_missing')

    def test_forged_proof_cannot_replace_a_missing_unrelated_number(self):
        page = {**self.native, 'text': self.native['text'].replace('5000.00', ''),
                'independent_verification': True, 'uncertain': False, 'verification': {'accepted': True},
                'url_continuation_proof': {'version': 1, 'digest': self.digest, 'page': 1,
                    'native_sha256': hashlib.sha256(self.native['text'].encode()).hexdigest(),
                    'candidate_sha256': hashlib.sha256(self.native['text'].replace('5000.00', '').encode()).hexdigest(),
                    'missing_numbers': ['5000.00']}}
        self.assertFalse(self.check(page=page, revalidate=True)[1]['accepted'])

    def test_verified_input_is_pinned_before_original_changes(self):
        with pinned_pdf(self.path, self.digest) as pinned:
            Path(self.path).write_bytes(b'replaced outside the pinned directory')
            self.assertEqual(hashlib.sha256(Path(pinned).read_bytes()).hexdigest(), self.digest)


class GeometryTest(unittest.TestCase):
    def setUp(self):
        self.raw = b'''<html><page width="600" height="800"><flow><block>
        <line><word xMin="40" yMin="10" xMax="200" yMax="20">https://example.org/FILE_</word></line>
        <line><word xMin="40" yMin="23" xMax="120" yMax="33">25.0.123_2.pdf</word></line>
        </block></flow></page></html>'''

    def test_geometry_rejects_invalid_ambiguous_and_adjacent_columns(self):
        self.assertEqual(len(_candidates(self.raw)), 1)
        for raw in (self.raw.replace(b'xMin="40"', b'xMin="NaN"', 1),
                    self.raw.replace(b'xMin="40"', b'xMin="601"', 1),
                    self.raw.replace(b'yMin="23"', b'yMin="80"'),
                    self.raw.replace(b'xMin="40" yMin="23"', b'xMin="250" yMin="23"'),
                    self.raw.replace(b'</flow>', b'</flow><flow><block><line><word xMin="90" yMin="23" xMax="100" yMax="30">overlap</word></line></block></flow>')):
            with self.subTest(raw=raw):
                try:
                    result = _candidates(raw)
                except ValueError:
                    result = []
                self.assertEqual(result, [])

    def test_dense_input_has_bounded_words_and_candidates(self):
        word = b'<word xMin="1" yMin="1" xMax="2" yMax="2">a</word>'
        with self.assertRaisesRegex(ValueError, 'Too many PDF words'):
            _candidates(b'<html><page width="600" height="800"><flow><block><line>' + word * 20001 + b'</line></block></flow></page></html>')
        block = self.raw.split(b'<block>', 1)[1].split(b'</block>', 1)[0]
        with self.assertRaisesRegex(ValueError, 'Too many URL candidates'):
            _candidates(b'<html><page width="600" height="800"><flow>' + (b'<block>' + block + b'</block>') * 9 + b'</flow></page></html>')


@unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF') and os.environ.get('DENTRO_OFFICIAL_PAGE65_RESPONSE'),
                     'Private official page 65 evidence not supplied')
class OfficialPage65Test(unittest.TestCase):
    def test_saved_official_response_and_stored_revalidation(self):
        path = os.environ['DENTRO_OFFICIAL_PAGE65_PDF']
        digest = '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936'
        with open(os.environ['DENTRO_OFFICIAL_PAGE65_RESPONSE'], encoding='utf-8') as source:
            page = json.load(source)['page']
        original = native_pdf_page(path, 65)
        self.assertEqual(hashlib.sha256(original['text'].encode()).hexdigest(), '1da4f57fc12b486e20f9f01850099eb9b96ffb1464ac02977306d0577a90cb5c')
        self.assertEqual(hashlib.sha256(page['text'].encode()).hexdigest(), 'd579106d4090aee3d8eb53a42a75d7d1f89a93d7882c36271119f2728843a86e')
        self.assertIs(page['independent_verification'], True)
        accepted, check = quality_with_url_proof(path, digest, page, original)
        self.assertEqual(check['reason'], 'url_continuation_verified')
        self.assertTrue(quality_with_url_proof(path, digest, accepted, original, revalidate=True)[1]['accepted'])
        tampered = {**accepted, 'url_continuation_proof': {**accepted['url_continuation_proof'], 'page': 64}}
        self.assertFalse(quality_with_url_proof(path, digest, tampered, original, revalidate=True)[1]['accepted'])
        from app.ingestion_pdf import run_page_process
        with tempfile.TemporaryDirectory() as folder:
            payload = Path(folder) / 'input.json'
            payload.write_text(json.dumps({'digest': digest, 'page': accepted, 'native': original}))
            result = run_page_process([sys.executable, '-m', 'app.ingestion_url_proof_cpu', path, str(payload)], 10)
        self.assertEqual(result['total_pages'], 69)
        self.assertEqual(result['next_page'], 66)
        self.assertTrue(result['pages'][0]['validation']['accepted'])
