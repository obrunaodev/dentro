"""Reproduce the ordinal-boundary failure against unchanged private original evidence."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from app.page_validation_proposal import propose_page_validation


@unittest.skipUnless(os.environ.get('DENTRO_OFFICIAL_PAGE22_PDF') and os.environ.get('DENTRO_OFFICIAL_PAGE22_REQUEST'),
                     'Private original page 22 inputs not supplied')
class OfficialPage22NumericTest(unittest.TestCase):
    def setUp(self):
        self.path=os.environ['DENTRO_OFFICIAL_PAGE22_PDF']
        self.request=json.loads(Path(os.environ['DENTRO_OFFICIAL_PAGE22_REQUEST']).read_text())
        self.assertEqual(hashlib.sha256(Path(self.path).read_bytes()).hexdigest(),self.request['digest'])
        self.assertEqual(self.request['digest'],'69b8aa8bf22702137bc85f9451b8b0422a1a757f06618d2726dcbbdb01a56936')
        self.assertEqual(self.request['candidate']['page'],22)
        self.assertEqual(hashlib.sha256(self.request['candidate']['text'].encode()).hexdigest(),
                         'da98770a9fa01601b4a1bffe13609e2189b81c9645d456ec77a86b8f02f20b8d')
        self.assertEqual(hashlib.sha256(self.request['native']['text'].encode()).hexdigest(),
                         '324e826192498f2f426b456dbb70f95315f79bb5756ee899d9d8ec85e828e1bc')

    def propose(self,text):
        with tempfile.TemporaryDirectory() as directory,patch.dict(os.environ,{'DENTRO_DATA_DIR':directory}):
            return propose_page_validation(self.path,self.request['digest'],
                {**self.request['candidate'],'text':text},self.request['native'],'ocr')

    def test_original_ocr_is_accepted_without_editing_its_text(self):
        result=self.propose(self.request['candidate']['text'])
        self.assertEqual((result['outcome'],result['reason']),('accepted','automatic_quality_checks_passed'))
        self.assertTrue(result['verification']['accepted'])
        self.assertIn('independent_ocr',result)
        self.assertNotIn('url_continuation_proof',result)

    def test_dropping_or_changing_the_actual_edital_number_is_rejected(self):
        text=self.request['candidate']['text']
        self.assertIn('Nº1',text)
        for altered in [text.replace('Nº1','Nº',1),text.replace('Nº1','Nº2',1)]:
            with self.subTest(altered_sha256=hashlib.sha256(altered.encode()).hexdigest()):
                result=self.propose(altered)
                self.assertEqual((result['outcome'],result['reason']),('rejected','numeric_occurrence_missing'))
