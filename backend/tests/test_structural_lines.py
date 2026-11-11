import unittest
from app.structural_lines import heading_views
from app.ingestion_acts import advance_acts


class StructuralLinesTest(unittest.TestCase):
    def page(self,text,label='section_header',number=1):
        return {'page':1,'text':text,'validation':{'accepted':True},'_page_stage':'layout',
            'layout':{'engine':'docling','blocks':[{'text':'NEXT SECTION','label':label,'prov':[{'page_no':number}]}]}}

    def test_matching_preserves_original_line_and_hash_input(self):
        text='EDITAL 1 - Agency\nConcurso publico\n## NEXT SECTION\nUnrelated'
        page=self.page(text)
        rule={'start_pattern':r'^EDITAL (?P<id>\d+) - (?P<issuer>.+)$','section_end_pattern':'^NEXT SECTION$'}
        act=advance_acts({},[page],rule,True)['acts'][0]
        self.assertEqual(act['end']['line'],2)
        self.assertEqual(act['reason'],'section_end')
        self.assertTrue(act['boundary_confirmed'])
        self.assertEqual(page['text'],text)
        self.assertEqual(act['closing_evidence']['literal'],'## NEXT SECTION')
        self.assertEqual(act['closing_evidence']['locator']['line'],3)

    def test_no_body_wrong_page_or_ambiguous_heading_promotion(self):
        for page in [self.page('## NEXT SECTION','text'),self.page('## NEXT SECTION',number=2),
                     self.page('## NEXT SECTION\n## NEXT SECTION'),self.page('prefix ## NEXT SECTION')]:
            self.assertEqual(heading_views(page),{})


class ClosingRulesTest(unittest.TestCase):
    def parse(self,lines,extra=None,at_end=True):
        rule={'start_pattern':r'^ACT (?P<id>\d+) - (?P<issuer>.+)$',
              'annex_start_pattern':r'^ANNEX (?P<id>\d+) - (?P<issuer>.+)$'}
        if extra:rule.update(extra)
        return advance_acts({},[{'page':1,'text':'\n'.join(lines),'validation':{'accepted':True}}],rule,at_end)['acts']

    def test_all_closures_have_specific_original_observation(self):
        cases=[(['ACT 1 - Agency','Concurso','ACT 2 - Agency'],None,'next_act',3),
               (['ANNEX 1 - Agency','Concurso','ANNEX 2 - Agency'],None,'next_annex',3),
               (['ACT 1 - Agency','Concurso','END 1'],{'end_pattern':r'^END (?P<id>\d+)$'},'explicit_end',3),
               (['ACT 1 - Agency','Concurso'],None,'edition_end',2)]
        for lines,extra,kind,line in cases:
            with self.subTest(kind=kind):
                act=self.parse(lines,extra)[0]
                self.assertTrue(act['boundary_confirmed'])
                proof=act['closing_evidence']
                self.assertEqual(proof['kind'],kind)
                self.assertEqual(proof['literal'],lines[line-1])
                self.assertEqual(proof['locator']['line'],line)
                if kind in ('next_act','next_annex'):self.assertEqual(act['end']['line'],2)

    def test_wrong_explicit_identity_stays_unconfirmed(self):
        act=self.parse(['ACT 1 - Agency','Concurso','END 2'],{'end_pattern':r'^END (?P<id>\d+)$'})[0]
        self.assertFalse(act['boundary_confirmed'])
        self.assertEqual(act['reason'],'conflicting_act_identifier')

    def test_missing_physical_page_cannot_confirm_continuation(self):
        rule={'start_pattern':r'^ACT (?P<id>\d+) - (?P<issuer>.+)$'}
        pages=[{'page':n,'text':text,'validation':{'accepted':True}} for n,text in
               [(1,'ACT 1 - Agency\nConcurso'),(3,'ACT 2 - Agency')]]
        act=advance_acts({},pages,rule,True)['acts'][0]
        self.assertFalse(act['boundary_confirmed'])
        self.assertEqual(act['reason'],'noncontiguous_boundary')

    def test_detached_annex_does_not_confirm_parent_end(self):
        act=self.parse(['ACT 1 - Agency','Concurso','Unrelated publication','ANNEX 2 - Agency'])[0]
        self.assertFalse(act['boundary_confirmed'])
        self.assertEqual(act['reason'],'annex_boundary_requires_parent_end')
