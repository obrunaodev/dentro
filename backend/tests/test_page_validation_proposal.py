import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.document_stages import _verified_vision_page
from app.pdf_text import native_pdf_page
from app.page_validation_proposal import assess_vision_evidence, collect_vision_evidence, propose_vision_validation
from test_positional_url_evidence import PREFIX, SUFFIX, sample_pdf


class VisionProposalTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = str(Path(self.folder.name) / 'sample.pdf')
        sample_pdf(self.path)
        self.digest = hashlib.sha256(Path(self.path).read_bytes()).hexdigest()
        self.native = native_pdf_page(self.path, 1)
        text = self.native['text'].replace(PREFIX + '\n' + SUFFIX, PREFIX + SUFFIX)
        self.candidate = {'page': 1, 'text': text, 'model': 'fixture', 'uncertain': False,
                          'independent_verification': True, 'verification': {'accepted': True}}

    def propose(self, candidate=None, native=None, digest=None, ocr=None):
        text = self.candidate['text'] if ocr is None else ocr
        with patch('app.document_stages.recognize_page', return_value={'text': text, 'confidence': 98}):
            return propose_vision_validation(self.path, digest or self.digest, candidate or self.candidate, native or self.native)

    def test_assessment_is_pure_and_matches_collected_result(self):
        with patch('app.document_stages.recognize_page', return_value={'text': self.candidate['text'], 'confidence': 98}):
            evidence = collect_vision_evidence(self.path, self.digest, self.candidate, self.native)
        with patch('builtins.open', side_effect=AssertionError('assessment must not read files')):
            first = assess_vision_evidence(evidence)
            second = assess_vision_evidence(evidence)
        self.assertEqual(first, second)
        self.assertEqual(first['reason'], 'url_continuation_verified')

    def test_native_stage_uses_parsers_without_ocr(self):
        from app.page_validation_proposal import propose_page_validation
        with patch('app.document_stages.recognize_page',side_effect=AssertionError('native must not run OCR')):
            result=propose_page_validation(self.path,self.digest,self.native,self.native,'native')
        self.assertEqual(result['outcome'],'accepted')
        self.assertIn('native_verification',result)

    def test_layout_and_ocr_candidates_require_independent_evidence(self):
        from app.page_validation_proposal import propose_page_validation
        candidate={'page':1,'text':self.native['text']}
        for stage in ('layout','ocr'):
            with self.subTest(stage=stage), patch('app.document_stages.recognize_page',return_value=None):
                self.assertEqual(propose_page_validation(self.path,self.digest,candidate,self.native,stage)['outcome'],'unresolved')
            with self.subTest(stage=stage), patch('app.document_stages.recognize_page',return_value={'text':candidate['text'],'confidence':98}):
                self.assertEqual(propose_page_validation(self.path,self.digest,candidate,self.native,stage)['outcome'],'accepted')

    def test_url_proof_is_proposal_after_independent_ocr(self):
        result = self.propose()
        self.assertEqual((result['outcome'], result['reason']), ('accepted', 'url_continuation_verified'))
        self.assertEqual(result['url_continuation_proof']['digest'], self.digest)
        self.assertEqual(result['url_continuation_proof']['page'], 1)

    def test_proposal_with_ocr_and_proof_decimals_can_be_stored(self):
        from app.page_validation_schema import SCHEMA
        from app.page_validation_store import retain_candidate, retain_decision, retain_policy
        result = self.propose()
        self.assertIsInstance(result['verification']['word_agreement'], float)
        import psycopg
        from app.postgres import Connection,row_factory
        from postgres_fixtures import new_test_url
        raw=psycopg.connect(new_test_url(),autocommit=True,row_factory=row_factory)
        self.addCleanup(raw.close);db=Connection(raw)
        db.execute('CREATE TABLE ingestion_schema_versions (version INTEGER PRIMARY KEY, description TEXT NOT NULL)')
        raw.execute(SCHEMA)
        candidate = retain_candidate(db, self.digest, 1, 'vision',
                                     {'page': 1, 'text': self.candidate['text']}, 'fixture', 'c' * 64)
        policy = retain_policy(db, 'fixture', 'b' * 64, 'fixture')
        decision = retain_decision(db, candidate, policy, [], result['outcome'], result['reason'], result)
        self.assertEqual(len(decision), 64)

    def test_claimed_independence_without_ocr_fails(self):
        with patch('app.document_stages.recognize_page', return_value=None):
            result = propose_vision_validation(self.path, self.digest, self.candidate, self.native)
        self.assertEqual(result['outcome'], 'unresolved')
        self.assertEqual(result['reason'], 'independent_ocr_not_verified')

    def test_no_exception_for_changed_numbers_or_native(self):
        for text in (self.candidate['text'].replace('5000.00', '5000.01'),
                     self.candidate['text'].replace('10/11/2026', ''),
                     self.candidate['text'].replace(SUFFIX, '25.1.123_2.pdf')):
            with self.subTest(text=text):
                self.assertNotEqual(self.propose(candidate={**self.candidate, 'text': text})['outcome'], 'accepted')
        self.assertEqual(self.propose(native={**self.native, 'text': 'tampered native'})['reason'], 'native_evidence_changed')
        with self.assertRaises(ValueError):
            self.propose(digest='0' * 64)

    def test_normal_success_is_not_labelled_positional(self):
        candidate = {**self.candidate, 'text': self.native['text']}
        result = self.propose(candidate=candidate, ocr=candidate['text'])
        self.assertEqual(result['outcome'], 'accepted')
        self.assertEqual(result['reason'], 'automatic_quality_checks_passed')
        self.assertNotIn('url_continuation_proof', result)

    def test_missing_duplicate_occurrence_is_not_accepted(self):
        sample_pdf(self.path, extra='Other separate value 2025')
        self.digest = hashlib.sha256(Path(self.path).read_bytes()).hexdigest()
        self.native = native_pdf_page(self.path, 1)
        text = self.native['text'].replace('Other separate value 2025', 'Other separate value')
        result = self.propose(candidate={**self.candidate, 'text': text}, ocr=text)
        self.assertEqual(result['outcome'], 'rejected')
        self.assertEqual(result['reason'], 'numeric_occurrence_missing')

    def test_input_proof_does_not_authorize(self):
        candidate = {**self.candidate, 'text': self.candidate['text'].replace('5000.00', ''),
                     'url_continuation_proof': {'digest': self.digest, 'page': 1}}
        self.assertNotEqual(self.propose(candidate=candidate)['outcome'], 'accepted')


@unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_PAGE65_PDF') and os.environ.get('DENTRO_OFFICIAL_PAGE65_RESPONSE'),
                     'Private official page 65 evidence not supplied')
class OfficialVisionProposalTest(unittest.TestCase):
    def test_original_page_with_fresh_ocr(self):
        path = os.environ['DENTRO_OFFICIAL_PAGE65_PDF']
        digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        self.assertEqual(digest, '69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936')
        with open(os.environ['DENTRO_OFFICIAL_PAGE65_RESPONSE'], encoding='utf-8') as source:
            candidate = json.load(source)['page']
        self.assertEqual(candidate['page'], 65)
        self.assertEqual(hashlib.sha256(candidate['text'].encode()).hexdigest(),
                         'd579106d4090aee3d8eb53a42a75d7d1f89a93d7882c36271119f2728843a86e')
        result = propose_vision_validation(path, digest, candidate, native_pdf_page(path, 65))
        self.assertEqual((result['outcome'], result['reason']), ('accepted', 'url_continuation_verified'))
        self.assertEqual((result['url_continuation_proof']['digest'], result['url_continuation_proof']['page']),
                         (digest, 65))


if __name__ == '__main__':
    unittest.main()
