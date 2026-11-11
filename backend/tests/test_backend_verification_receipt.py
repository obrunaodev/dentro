"""Exercise release-receipt assertions; these checks never grant page acceptance."""
import copy
import hashlib
import unittest
from backend_verification_receipt import _assert_positional_payload
from app.positional_url_evidence import PROOF_VERSION


class BackendReceiptTest(unittest.TestCase):
    def setUp(self):
        self.digest='a'*64;self.number=4
        self.native={'page':4,'text':'Refer to https://example.invalid/r\n25.0/export'}
        self.candidate={'page':4,'text':'Refer to https://example.invalid/r25.0/export','model':'fixture','uncertain':False}
        self.proof={'version':PROOF_VERSION,'digest':self.digest,'page':4,
            'candidate_sha256':hashlib.sha256(self.candidate['text'].encode()).hexdigest(),
            'native_sha256':hashlib.sha256(self.native['text'].encode()).hexdigest(),'missing_numbers':['25.0'],
            **{key:'b'*64 for key in ('coordinates_sha256','secondary_sha256','prefix_sha256','continuation_sha256')},
            'prefix_bounds':[1.,2.,3.,4.],'continuation_bounds':[2.,3.,4.,5.]}
        self.result={'url_continuation_proof':self.proof,'verification':{'accepted':True},
                     'independent_ocr':{'text':self.candidate['text']}}

    def test_consistent_inspected_receipt(self):
        _assert_positional_payload(self.digest,self.number,self.candidate,self.native,self.result)

    def test_copied_input_proof_cannot_satisfy_gate(self):
        with self.assertRaises(AssertionError):
            _assert_positional_payload(self.digest,self.number,{**self.candidate,'url_continuation_proof':self.proof},self.native,self.result)

    def test_wrong_document_page_text_or_numeric_scope_cannot_satisfy_gate(self):
        changes=[{'digest':'c'*64},{'page':8},{'candidate_sha256':'d'*64},{'native_sha256':'e'*64},
                 {'missing_numbers':[]},{'coordinates_sha256':'unverified'},{'prefix_bounds':[4,3,2,1]}]
        for change in changes:
            with self.subTest(change=change),self.assertRaises(AssertionError):
                _assert_positional_payload(self.digest,self.number,self.candidate,self.native,
                    {**self.result,'url_continuation_proof':{**self.proof,**change}})

    def test_uncorroborated_receipt_is_rejected(self):
        for field,value in [('verification',{'accepted':False}),('independent_ocr',{'text':''})]:
            result=copy.deepcopy(self.result);result[field]=value
            with self.assertRaises(AssertionError):_assert_positional_payload(self.digest,self.number,self.candidate,self.native,result)
