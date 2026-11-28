"""Exact-character and finite-geometry counterexamples for independent pixel support."""
import copy
import unittest

from rebuild.repair.verification_plan import regions
from rebuild.repair.verification_policy import align
from rebuild.repair.verification_union import combine


def words(*texts):
    return [{'order':index,'text':text,'bbox':[10+30*index,10,35+30*index,20]} for index,text in enumerate(texts)]


class LiteralCharacterPolicy(unittest.TestCase):
    def test_ordinal_markers_dispute_while_exact_digits_have_separate_refs(self):
        original = words('18º','69º','294º')
        decision = align(original,'18ª 69ª 294ª','transcribed')
        self.assertFalse(decision['span_fully_supported'])
        self.assertEqual([(r['word'],r['start'],r['end']) for r in decision['disputed']],[(0,2,3),(1,2,3),(2,3,4)])
        self.assertEqual([(r['start'],r['end']) for r in decision['supported']],[(0,2),(0,2),(0,3)])
        self.assertFalse(decision['fact_approval'])
        self.assertFalse(decision['page_approval'])

    def test_accent_case_and_changed_digit_remain_disputed(self):
        for original,independent in [('Especifica','Específica'),('Cargo','cargo'),('238','239')]:
            with self.subTest(original=original):
                decision = align(words(original),independent,'transcribed')
                self.assertTrue(decision['disputed'])
                self.assertFalse(decision['span_fully_supported'])

    def test_only_whitespace_boundaries_are_permitted(self):
        self.assertTrue(align(words('R$','5516.72'),' R$\n5516.72 ','transcribed')['span_fully_supported'])
        for transcript in ('R$5516.72','R$ 5516.72 extra','R$'):
            self.assertEqual(align(words('R$','5516.72'),transcript,'transcribed')['supported'],[])
        self.assertEqual(align(words('abc'),'abXc','transcribed')['supported'],[])
        self.assertEqual(align(words('é'),'e\u0301','transcribed')['supported'],[])

    def test_unreadable_and_unavailable_never_support_even_if_text_present(self):
        for state in ('unresolved','unavailable'):
            decision = align(words('CONCURSO'),'CONCURSO',state)
            self.assertEqual(decision['supported'],[])
            self.assertEqual(decision['state'],'pending')

    def test_exact_verifier_character_offsets_and_inputs_are_preserved(self):
        original = words('Cargo','238')
        before = copy.deepcopy(original)
        decision = align(original,'\nCargo  239','transcribed')
        self.assertEqual(decision['supported'][0],{'word':0,'start':0,'end':5,'verifier_start':1,'verifier_end':6})
        self.assertEqual(original,before)
        with self.assertRaises(ValueError):
            align(words(*(['word']*65)),'word','transcribed')


class FiniteRegionPlanner(unittest.TestCase):
    def test_finite_cursor_and_word_bound_are_automatic(self):
        candidate = {'width':4000,'height':100,'words':words(*(['word']*100))}
        planned = regions(candidate)
        self.assertEqual((len(planned['regions']),planned['next_word']),(4,32))
        self.assertTrue(all(r['end_word']-r['start_word']<=8 for r in planned['regions']))
        final = regions(candidate,after_word=96)
        self.assertIsNone(final['next_word'])
        self.assertEqual(final['regions'][0]['end_word'],100)
        with self.assertRaises(ValueError):
            regions(candidate,limit=17)

    def test_target_bands_cannot_bridge_separate_lines(self):
        items = words('one','two','three')
        items[0]['bbox']=[10,10,20,20]
        items[1]['bbox']=[21,18,30,25]
        items[2]['bbox']=[31,22,40,30]
        planned = regions({'width':100,'height':100,'words':items})
        self.assertEqual([(r['start_word'],r['end_word']) for r in planned['regions']],[(0,2),(2,3)])
        self.assertLess(planned['regions'][0]['context'][0],planned['regions'][0]['target'][0])

    def test_invalid_geometry_and_character_budget_are_explicit_holds(self):
        items = words('one','x'*513)
        items[0]['bbox']=[-1,0,20,20]
        planned = regions({'width':100,'height':100,'words':items})
        self.assertEqual([r['state'] for r in planned['regions']],['held_geometry','held_character_bound'])


class CurrentProofUnion(unittest.TestCase):
    def test_dispute_dominates_support_but_unavailable_does_not(self):
        original = words('18º')
        supported = align(original,'18º','transcribed')
        unavailable = align(original,None,'unavailable')
        self.assertTrue(combine(original,[unavailable,supported])['span_fully_supported'])
        opposed = align(original,'18ª','transcribed')
        current = combine(original,[supported,opposed,unavailable])
        self.assertFalse(current['span_fully_supported'])
        self.assertEqual(current['disputed'],[{'word':0,'start':2,'end':3}])
        self.assertEqual(current['supported'],[{'word':0,'start':0,'end':2}])

    def test_proof_overflow_has_no_accepted_shortcut(self):
        original = words('238')
        current = combine(original,[align(original,'238','transcribed')],exhausted=True)
        self.assertEqual(current['state'],'unknown_budget')
        self.assertEqual(current['supported'],[])
        self.assertEqual(current['pending'],[{'word':0,'start':0,'end':3}])


if __name__=='__main__':
    unittest.main()
