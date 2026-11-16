import importlib.util
from types import SimpleNamespace
import unittest
import os
from unittest import skipUnless

@skipUnless(os.environ.get('ST17_TEST_WORKER'), 'requires retained isolated ST17 worker fixture')
class WorkerBoundaryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global w
        spec=importlib.util.spec_from_file_location('worker','/work/st17_worker-v2.py'); w=importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
    def test_refused_row_never_requires_raw_read(self):
        item={'token':None,'outcome':'unresolved'}
        self.assertEqual(w.raw_proof(item,40*1024*1024),{'bytes':40*1024*1024,'sha256':None,'raw_proof':'metadata_only_unresolved'})
        with self.assertRaises(ValueError): w.raw_proof({'token':None,'outcome':'converted'},10)
        with self.assertRaises(ValueError): w.raw_proof({'token':SimpleNamespace(original_bytes=33*1024*1024),'outcome':'converted'},10)
        self.assertEqual(w.raw_proof({'token':SimpleNamespace(original_bytes=4,original_sha256='abcd'),'outcome':'converted'},4)['sha256'],'abcd')
    def test_document_tuple_filter_matches_expected_contract(self):
        good='a'*64; raw='{"documents":[{"sha256":"'+good+'","url":"https://example.invalid/a"},{"sha256":"'+good+'","url":"https://example.invalid/a"},{"sha256":"'+('A'*64)+'","url":"x"},{"sha256":"'+good+'","url":""}]}'
        self.assertEqual(w.documents(raw,7,'source'),{(good,7,'source','https://example.invalid/a')})
        self.assertEqual(w.documents('{"documents":null}',7,'source'),set())

if __name__=='__main__': unittest.main()
