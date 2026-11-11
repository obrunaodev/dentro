"""Independent ownership oracles for equivalent extraction formats and hostile boundary text."""
import copy
import unittest
from app.ingestion_acts import advance_acts

RULE={'start_pattern':r'^ACT (?P<id>\d+) - (?P<issuer>Agency [AB])$',
      'section_end_pattern':r'^NEXT SECTION$',
      'annex_start_pattern':r'^ANNEX (?P<id>\d+) - (?P<issuer>Agency [AB])$'}


def extracted(number,text,stage='native',headings=()):
    page={'page':number,'text':text,'validation':{'accepted':True},'_page_stage':stage}
    if stage=='layout':
        page['layout']={'engine':'docling','blocks':[{'label':'section_header','text':heading,'prov':[{'page_no':number}]} for heading in headings]}
    return page


def parse(pages,rule=RULE,size=8):
    cursor={};acts=[]
    for first in range(0,len(pages),size):
        result=advance_acts(cursor,pages[first:first+size],rule,first+size>=len(pages))
        cursor=result['cursor'];acts+=result['acts']
    return [act for act in acts if act.get('native_id')]


class OwnershipAcceptanceTest(unittest.TestCase):
    def test_equivalent_formats_keep_same_owned_line_ranges(self):
        headings=['ACT 1 - Agency A','NEXT SECTION','ANNEX 2 - Agency A']
        baseline=None
        for stage in ('native','ocr','vision','layout'):
            lines=['ACT 1 - Agency A','Concurso content','NEXT SECTION','Unrelated audit','ANNEX 2 - Agency A','Annex content']
            if stage=='layout':lines=['## '+line if line in headings else line for line in lines]
            page=extracted(1,'\n'.join(lines),stage,headings)
            original=copy.deepcopy(page)
            acts=parse([page])
            ranges=[(a['native_id'],a['start']['line'],a['end']['line'],a['boundary_confirmed']) for a in acts]
            self.assertEqual(ranges,[('1',1,2,True),('2',5,6,True)])
            if baseline is None:baseline=ranges
            self.assertEqual(ranges,baseline)
            self.assertEqual(page,original)

    def test_fenced_examples_cannot_end_or_start_publications(self):
        for marker in ('```','~~~~'):
            pages=[extracted(1,'ACT 1 - Agency A\nConcurso content\n'+marker+'text\nNEXT SECTION\nACT 9 - Agency B'),
                   extracted(2,'ANNEX 8 - Agency B\n'+marker+'\nBody continuation\nNEXT SECTION\nUnrelated')]
            for size in (1,8):
                acts=parse(pages,size=size)
                self.assertEqual([a['native_id'] for a in acts],['1'])
                self.assertEqual((acts[0]['end']['page'],acts[0]['end']['line']),(2,3))

    def test_body_inline_escaped_and_indented_markers_are_not_headings(self):
        page=extracted(1,'ACT 1 - Agency A\nBody mentions NEXT SECTION\ntext ## NEXT SECTION\n\\## NEXT SECTION\n    ## NEXT SECTION\nStill owned\nNEXT SECTION\nUnrelated','layout',['NEXT SECTION'])
        act=parse([page])[0]
        self.assertEqual(act['end']['line'],6)

    def test_unclosed_fence_cannot_confirm_edition_end(self):
        act=parse([extracted(1,'ACT 1 - Agency A\nConcurso\n```\nNEXT SECTION')])[0]
        self.assertFalse(act['boundary_confirmed'])

    def test_chunk_sizes_and_boundary_splits_preserve_disjoint_units(self):
        pages=[extracted(1,'Prior audit\nACT 1 - Agency A\nConcurso'),extracted(2,'Continuation\nNEXT SECTION\nUnrelated'),
               extracted(3,'ACT 3 - Agency B\nOther concurso\nNEXT SECTION\nANNEX 2 - Agency A\nAnnex')]
        for size in (1,2,8):
            acts=parse(pages,size=size)
            self.assertEqual([(a['native_id'],a['start']['page'],a['end']['page'],a['end']['line']) for a in acts],
                             [('1',1,2,1),('3',3,3,2),('2',3,3,5)])

    def test_unsupported_markdown_boundary_remains_unresolved(self):
        for stage in ('native','ocr','vision','layout'):
            act=parse([extracted(1,'ACT 1 - Agency A\nConcurso\n## NEXT SECTION\nUnrelated',stage)])[0]
            self.assertFalse(act['boundary_confirmed'])
            self.assertEqual(act['reason'],'unproven_structural_boundary')

    def test_layout_closing_fence_on_next_page_preserves_real_heading(self):
        pages=[extracted(1,'ACT 1 - Agency A\nConcurso\n```\n## NEXT SECTION','layout',['ACT 1 - Agency A']),
               extracted(2,'```\nBody continuation\n## NEXT SECTION\nUnrelated','layout',['NEXT SECTION'])]
        act=parse(pages,size=1)[0]
        self.assertTrue(act['boundary_confirmed'])
        self.assertEqual((act['end']['page'],act['end']['line']),(2,2))

    def test_duplicate_metadata_does_not_authorize_a_heading(self):
        act=parse([extracted(1,'ACT 1 - Agency A\nConcurso\n## NEXT SECTION\nUnrelated','layout',['NEXT SECTION','NEXT SECTION'])])[0]
        self.assertFalse(act['boundary_confirmed'])

    def test_code_examples_do_not_supply_concurso_or_annex_relationships(self):
        rule={**RULE,'annex_start_pattern':r'^Anexo: (?P<label>.+)$'}
        act=parse([extracted(1,'ACT 1 - Agency A\n```\nConcurso publico\nVer Anexo: Example\n```\nNEXT SECTION')],rule)[0]
        self.assertFalse(act['has_concurso'])
        self.assertNotIn('annex_references',act)
        self.assertIn('Concurso publico',act['excerpt'])

    def test_foreign_stage_cannot_borrow_layout_heading_metadata(self):
        page=extracted(1,'ACT 1 - Agency A\nConcurso\n## NEXT SECTION\nUnrelated','layout',['NEXT SECTION'])
        for stage in ('native','ocr','vision'):
            page['_page_stage']=stage
            act=parse([page])[0]
            self.assertFalse(act['boundary_confirmed'])

    def test_fenced_duplicate_does_not_hide_the_real_layout_heading(self):
        text='ACT 1 - Agency A\nConcurso\n```\n## NEXT SECTION\n```\nStill owned\n## NEXT SECTION\nUnrelated'
        act=parse([extracted(1,text,'layout',['NEXT SECTION'])])[0]
        self.assertTrue(act['boundary_confirmed'])
        self.assertEqual(act['end']['line'],6)

    def test_serialized_fence_survives_restart_and_rejects_false_closers(self):
        import json
        first=advance_acts({},[extracted(1,'ACT 1 - Agency A\nConcurso\n````text')],RULE)
        cursor=json.loads(json.dumps(first['cursor']))
        second=extracted(2,'```\n~~~~\nACT 9 - Agency B\n````\nContinuation\nNEXT SECTION')
        result=advance_acts(cursor,[second],RULE,True)
        acts=[act for act in result['acts'] if act.get('native_id')]
        self.assertEqual([act['native_id'] for act in acts],['1'])
        self.assertEqual((acts[0]['end']['page'],acts[0]['end']['line']),(2,5))

    def test_multiline_heading_formats_survive_page_and_batch_splits(self):
        rule={**RULE,'heading_start_pattern':r'^ACT ','heading_max_lines':2}
        for stage in ('native','ocr','vision','layout'):
            prefix='## ' if stage=='layout' else ''
            pages=[extracted(1,'Audit\n'+prefix+'ACT 1 -',stage,['ACT 1 -']),
                   extracted(2,prefix+'Agency A\nConcurso\n'+prefix+'NEXT SECTION\nUnrelated',stage,['Agency A','NEXT SECTION'])]
            for size in (1,8):
                act=parse(pages,rule,size)[0]
                self.assertTrue(act['boundary_confirmed'])
                self.assertEqual((act['start']['page'],act['start']['line']),(1,2))
                self.assertEqual((act['end']['page'],act['end']['line']),(2,2))
