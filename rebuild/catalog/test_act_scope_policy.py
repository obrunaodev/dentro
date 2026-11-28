"""Verify that only exact reviewed native locators form a logical scope."""
import unittest

from rebuild.extraction.queue import StaleWork
from rebuild.catalog.act_scope_policy import bind_scope, conflicts, reviewed_locators, scope_identity


def fragment(start, stop, *, page=1, part=0, candidate='1' * 64):
    return {'page':page,'start':start,'stop':stop,'part':part,'candidate_id':candidate,
            'decision_id':'2'*64,'decision_digest':'3'*64}


def review(*fragments, receipt='4'*64):
    return {'version':1,'receipt_binding':receipt,'fragments':list(fragments)}


class ActScopePolicyTests(unittest.TestCase):
    def test_adjacent_fragments_coalesce_across_independent_receipts(self):
        split = reviewed_locators(review(fragment(3,5),fragment(5,8)))
        whole = reviewed_locators(review(fragment(3,8),receipt='5'*64))
        self.assertEqual(split.fragments,whole.fragments)
        self.assertEqual(scope_identity('7'*64,split),scope_identity('7'*64,whole))

    def test_overlap_inside_review_and_foreign_page_coordinates_are_rejected(self):
        for supplied in (review(fragment(0,2),fragment(1,3)),
                         review(fragment(0,2),fragment(2,3,candidate='5'*64)),
                         review(fragment(0,2),fragment(2,3,page=3))):
            with self.subTest(supplied=supplied), self.assertRaises(ValueError):
                reviewed_locators(supplied)

    def test_review_cannot_declare_literal_or_approval_or_skip_annex_number(self):
        for supplied in ({**review(fragment(0,1)),'approved':True},
                         review({**fragment(0,1),'literal':'extra words'}),
                         review(fragment(0,1),fragment(3,4,part=2)),
                         review(fragment(0,1,page=True)),
                         review(*(fragment(index,index+1) for index in range(65)))):
            with self.subTest(supplied=supplied), self.assertRaises(ValueError):
                reviewed_locators(supplied)

    def test_boundary_contact_and_uncomparable_native_candidates(self):
        left = reviewed_locators(review(fragment(0,2)))
        adjacent = reviewed_locators(review(fragment(2,4)))
        overlap = reviewed_locators(review(fragment(1,4)))
        other_edition = reviewed_locators(review(fragment(2,4,candidate='5'*64)))
        self.assertFalse(conflicts(left,adjacent))
        self.assertTrue(conflicts(left,overlap))
        self.assertTrue(conflicts(left,other_edition))

    def test_native_ranges_bind_exact_typed_references_and_keep_reviewed_order(self):
        locators = reviewed_locators(review(fragment(4,5),fragment(0,2),fragment(2,3,part=1)))
        words = [{'text':str(i),'order':i,'bbox':[i,0,i+1,1]} for i in range(5)]
        page = {'page':1,'state':'native_evidence','candidate_id':'1'*64,'decision_id':'2'*64,
                'decision_digest':'3'*64,'words':words}
        snapshot = {'source':{'source_key':'review-test','origin_id':'8'*64,'receipt_binding':'4'*64,
                              'document_digest':'9'*64,'run_id':'0'*64},'native_policy_revision':1,'pages':[page]}
        proof,fragments = bind_scope(snapshot,locators)
        self.assertEqual([word['order'] for item in fragments for word in item['words']],[4,0,1,2])
        self.assertFalse(any('words' in item for item in proof['fragments']))
        with self.assertRaises(StaleWork):
            bind_scope({**snapshot,'pages':[{**page,'decision_digest':'0'*64}]},locators)
