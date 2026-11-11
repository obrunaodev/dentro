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
