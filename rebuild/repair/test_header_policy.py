"""Explicitly synthetic header geometry fixtures; no real table hierarchy or model inference is claimed."""
import copy
import unittest

from rebuild.core.encoding import canonical, digest
from rebuild.native.cells import prove_cells
from rebuild.repair.header_policy import default_scope,prove_headers


def synthetic_bundle(page,labels,*,fused=False,body=False):
    checksum=digest(b'EXPLICIT-SYNTHETIC-SPLIT-HEADER-FIXTURE')
    top=170 if page==1 else 10
    words,cells=[],[]
    for column,text in enumerate(labels):
        left=10+column*55
        box=[left,top,left+40,top+10]
        parts=text.split()
        for index,part in enumerate(parts):
            y=top+index*12 if fused and column==1 else top
            x=left if fused and column==1 else left+index*22
            words.append({'order':len(words),'text':part,'bbox':[x,y,x+18,y+10]})
        if fused and column==1:
            box[3]=top+(len(parts)-1)*12+10
        cells.append({'text':text,'bbox':{'l':box[0],'t':box[1],'r':box[2],'b':box[3],'coord_origin':'TOPLEFT'},
            'row_span':1,'col_span':1,'start_row_offset_idx':0,'end_row_offset_idx':1,
            'start_col_offset_idx':column,'end_col_offset_idx':column+1,'column_header':True})
    if body:
        words.append({'order':len(words),'text':'body','bbox':[10,185,28,195]})
        cells.append({'text':'body','bbox':{'l':10,'t':185,'r':28,'b':195,'coord_origin':'TOPLEFT'},
            'row_span':1,'col_span':1,'start_row_offset_idx':1,'end_row_offset_idx':2,
            'start_col_offset_idx':0,'end_col_offset_idx':1,'column_header':False})
    native={'format_version':1,'document_sha256':checksum,'page':page,'page_count':2,'width':180.,'height':210.,
            'units':'pt','method':{'name':'poppler-bbox-layout','version':'synthetic-fixture'},
            'words':words,'issues':[],'state':'native_candidate'}
    bottom=max(cell['bbox']['b'] for cell in cells)+5
    layout={'document_sha256':checksum,'page':page,'page_map':{'1':page},
        'structures':{'page':{'page_no':page,'size':{'width':180.,'height':210.}},
            'tables':[{'prov':[{'page_no':page,'bbox':{'l':5,'t':top-5,'r':175,'b':bottom,'coord_origin':'TOPLEFT'}}],
                       'data':{'num_rows':2 if body else 1,'num_cols':len(labels),'table_cells':cells}}]}}
    proof=prove_cells(native,layout)
    identity=digest(canonical([digest(canonical(native)),digest(canonical(layout)),1,2]))
    return {'native':native,'layout':layout,'proof':proof,'qualification_id':identity,'native_policy_revision':1,'cell_rule_version':2}


class HeaderPolicyTests(unittest.TestCase):
    def test_exact_repeated_labels_have_scoped_literal_links_only(self):
        left=synthetic_bundle(1,['Cargo','Local','Jornada'])
        right=synthetic_bundle(2,['Cargo','Local','Jornada'])
        proof=prove_headers(left,right,default_scope(left,right))
        self.assertEqual(len(proof['repeated_headers']),3)
        self.assertFalse(proof['row_inheritance'])
        self.assertFalse(proof['group_hierarchy_approval'])
        self.assertFalse(proof['fact_approval'])

    def test_fused_native_bands_stay_pending_even_with_model_colspan_one(self):
        left=synthetic_bundle(1,['Cargo','Vagas PCD','Jornada'],fused=True)
        right=synthetic_bundle(2,['Cargo','Vagas PCD','Jornada'],fused=True)
        proof=prove_headers(left,right,default_scope(left,right))
        self.assertEqual(len(proof['repeated_headers']),2)
        self.assertEqual(sum(p['reason']=='fused_physical_header_bands' for p in proof['pending']),2)

    def test_unlike_fragments_prove_only_physical_slot_without_review(self):
        left=synthetic_bundle(1,['Cargo','Local da','Jornada'])
        right=synthetic_bundle(2,['Cargo','Vaga','Jornada'])
        proof=prove_headers(left,right,default_scope(left,right,mode='split_fragment',fragment_cells=[1,1]))
        self.assertEqual(proof['fragment_candidate']['state'],'physical_column_correspondence_only')
        self.assertEqual(proof['fragment_candidate']['header_continuity'],'pending_reviewed_boundary')
        changed=synthetic_bundle(2,['Cargo','Remuneracao','Jornada'])
        proof=prove_headers(left,changed,default_scope(left,changed,mode='split_fragment',fragment_cells=[1,1]))
        self.assertNotIn('supported',proof['fragment_candidate'].values())

    def test_complete_inventory_blocks_body_after_source_header(self):
        left=synthetic_bundle(1,['Cargo','Local da','Jornada'],body=True)
        right=synthetic_bundle(2,['Cargo','Vaga','Jornada'])
        proof=prove_headers(left,right,default_scope(left,right,mode='split_fragment',fragment_cells=[1,1]))
        self.assertEqual(proof['fragment_candidate']['state'],'pending')

    def test_foreign_source_nonadjacency_and_omitted_table_geometry_reject(self):
        left=synthetic_bundle(1,['Cargo','Local','Jornada'])
        right=synthetic_bundle(2,['Cargo','Local','Jornada'])
        changed=copy.deepcopy(right)
        changed['native']['document_sha256']='0'*64
        with self.assertRaises(ValueError):
            prove_headers(left,changed,default_scope(left,right))
        scope=default_scope(left,right)
        scope['left_table_box'][3]-=1
        with self.assertRaises(ValueError):
            prove_headers(left,right,scope)

    def test_changed_qualified_geometry_cannot_move_header_to_another_column(self):
        left=synthetic_bundle(1,['Cargo','Local','Jornada'])
        right=synthetic_bundle(2,['Cargo','Local','Jornada'])
        right['proof']['cells'][1]['page_bbox']=[10,10,50,20]
        proof=prove_headers(left,right,default_scope(left,right))
        self.assertTrue(any(p['reason']=='qualified_cell_geometry_changed' for p in proof['pending']))

    def test_overlapping_native_leaf_membership_withholds_only_conflicting_cells(self):
        left=synthetic_bundle(1,['Cargo','Local','Jornada'])
        right=synthetic_bundle(2,['Cargo','Local','Jornada'])
        for value in (left,right):
            cell=value['layout']['structures']['tables'][0]['data']['table_cells'][0]
            cell['bbox']['r']=90
            cell['text']='Cargo Local'
            value['proof']=prove_cells(value['native'],value['layout'])
            value['qualification_id']=digest(canonical([digest(canonical(value['native'])),digest(canonical(value['layout'])),1,2]))
        proof=prove_headers(left,right,default_scope(left,right))
        self.assertEqual(len(proof['repeated_headers']),1)
        self.assertEqual(proof['repeated_headers'][0]['left']['cell'],2)
        self.assertEqual(sum(p['reason']=='overlapping_header_leaf_evidence' for p in proof['pending']),4)


if __name__=='__main__':
    unittest.main()
