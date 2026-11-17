"""Prove scoped adjacent-page header literals without inferring groups, rows or semantic labels."""
import math
from rebuild.institutions.source import canonical,digest
from rebuild.native.cells import _identity,_native_words,_bands,_box

RULE_VERSION=2
MAX_HEADERS=32


def bundle(value):
    """Validate the exact native/layout/cell qualification identities used by a header request."""
    keys={'native','layout','proof','qualification_id','native_policy_revision','cell_rule_version'}
    if type(value) is not dict or set(value)!=keys or type(value['native_policy_revision']) is not int or value['native_policy_revision']<1 or type(value['cell_rule_version']) is not int or value['cell_rule_version']!=2:
        raise ValueError('Exact current rule-two cell qualification bundle required')
    native,layout,proof=value['native'],value['layout'],value['proof']
    checksum,page,width,height=_identity(native,layout)
    native_id,layout_id=digest(canonical(native)),digest(canonical(layout))
    if (type(proof) is not dict or proof.get('document_sha256')!=checksum or proof.get('page')!=page
            or proof.get('native_candidate_sha256')!=native_id or proof.get('layout_candidate_sha256')!=layout_id
            or type(proof.get('cells')) is not list or len(canonical(proof))>8*1024*1024
            or value['qualification_id']!=digest(canonical([native_id,layout_id,value['native_policy_revision'],2]))):
        raise ValueError('Cell proof differs from the exact qualified native/layout source')
    orders={word['order'] for word in native['words']}
    for cell in proof['cells']:
        if (type(cell) is not dict or any(type(cell.get(key)) is not int for key in ('table','cell'))
                or cell.get('state') not in ('native_supported','pending') or type(cell.get('merged')) is not bool
                or type(cell.get('native_word_orders')) is not list
                or any(type(n) is not int or n not in orders for n in cell['native_word_orders'])):
            raise ValueError('Bounded exact source cell references required')
    return checksum,page,width,height


def _table(value,index):
    tables=value['layout']['structures'].get('tables')
    if type(tables) is not list or type(index) is not int or not 0<=index<len(tables):
        raise ValueError('Explicit original-page table index required')
    table=tables[index]
    if (type(table) is not dict or type(table.get('prov')) is not list or not table['prov']
            or any(type(p) is not dict or p.get('page_no')!=value['native']['page'] for p in table['prov'])
            or type(table.get('data')) is not dict or type(table['data'].get('table_cells')) is not list
            or len(table['data']['table_cells'])>100000 or any(type(cell) is not dict for cell in table['data']['table_cells'])):
        raise ValueError('Bounded original-page table provenance required')
    return table


def default_scope(left,right,left_table=0,right_table=0,*,mode='repeat',fragment_cells=None):
    """Describe the actual selected table/header rectangles; this does not approve table identity."""
    if mode not in ('repeat','split_fragment') or (mode=='repeat' and fragment_cells is not None):
        raise ValueError('Explicit repeated-header or reviewed-fragment scope required')
    result={'mode':mode,'left_table':left_table,'right_table':right_table,'fragment_cells':fragment_cells}
    for side,value,index in (('left',left,left_table),('right',right,right_table)):
        _,_,width,height=bundle(value)
        table=_table(value,index)
        table_box=_box(table['prov'][0].get('bbox'),width,height)
        boxes=[box for cell in table['data']['table_cells'] if cell.get('column_header') is True
               and (box:=_box(cell.get('bbox'),width,height)) is not None]
        if table_box is None or not boxes:
            raise ValueError('Explicit valid table and header region required')
        result[side+'_table_box']=table_box
        result[side+'_header_box']=[min(b[0] for b in boxes),min(b[1] for b in boxes),max(b[2] for b in boxes),max(b[3] for b in boxes)]
    return result


def _inside(inner,outer):
    return outer[0]<=inner[0]<inner[2]<=outer[2] and outer[1]<=inner[1]<inner[3]<=outer[3]


def _scope(value,scope,side):
    _,_,width,height=bundle(value)
    table=_table(value,scope[side+'_table'])
    actual=_box(table['prov'][0].get('bbox'),width,height)
    table_box,header_box=scope[side+'_table_box'],scope[side+'_header_box']
    if (actual is None or table_box!=actual or type(header_box) is not list or len(header_box)!=4
            or any(type(n) not in (int,float) or not math.isfinite(n) for n in header_box)):
        raise ValueError('Declared table scope differs from actual layout provenance')
    if not _inside(header_box,table_box):
        raise ValueError('Header region escapes the explicitly selected table')
    return table


def _ref(unit):
    return {key:unit[key] for key in ('table','cell','native_word_orders','page_bbox','word_band')}


def _header_unit(proof,cell,index,table,words,boxes,dimensions,header_box,body):
    if proof is None or proof['state']!='native_supported':
        return None,'current_cell_proof_pending'
    refs=proof['native_word_orders']
    box=_box(cell.get('bbox'),*dimensions)
    if box is None or proof.get('page_bbox')!=box:
        return None,'qualified_cell_geometry_changed'
    contained=[order for order,(_,native_box) in words.items() if _inside(native_box,box)]
    if refs!=contained:
        return None,'qualified_cell_references_changed'
    bands=_bands(refs,boxes)
    reason=('merged_header_structure' if proof['merged'] else 'fused_physical_header_bands' if len(bands)!=1
            else 'header_reference_bound' if len(refs)>64 or sum(len(words[n][0]) for n in refs)>512
            else 'header_region_mismatch' if not _inside(box,header_box)
            else 'header_after_table_body' if body and box[1]>=min(body) else None)
    if reason is not None:
        return None,reason
    text=' '.join(' '.join(words[n][0] for n in refs).split())
    if not isinstance(cell.get('text'),str) or text!=' '.join(cell['text'].split()):
        return None,'qualified_header_text_mismatch'
    return {'table':table,'cell':index,'native_word_orders':refs,'page_bbox':box,'word_band':bands[0],'text':text},None


def _inventory(raw,proofs,words,boxes,dimensions,table,table_box):
    inventory=[]
    complete=True
    for index,cell in enumerate(raw):
        proof=proofs.get((table,index))
        if proof is not None and proof['state']=='native_supported':
            inventory.extend(_bands(proof['native_word_orders'],boxes))
        else:
            box=_box(cell.get('bbox'),*dimensions)
            if box is None:
                complete=False
            else:
                inventory.append([box[1],box[3]])
    inventory.extend([box[1],box[3]] for _,box in words.values() if _inside(box,table_box))
    return {'bands':inventory,'complete':complete}


def _units(value,scope,side):
    table=_scope(value,scope,side)
    native=value['native']
    dimensions=(native['width'],native['height'])
    words={order:(text,box) for order,text,box in _native_words(native,*dimensions)}
    boxes={order:item[1] for order,item in words.items()}
    proofs={(cell['table'],cell['cell']):cell for cell in value['proof']['cells']}
    if len(proofs)!=len(value['proof']['cells']):
        raise ValueError('Duplicate cell proof identities are ambiguous')
    raw=table['data']['table_cells']
    body=[box[1] for cell in raw if cell.get('column_header') is not True and (box:=_box(cell.get('bbox'),*dimensions)) is not None]
    eligible,pending=[],[]
    headers=[(index,cell) for index,cell in enumerate(raw) if cell.get('column_header') is True]
    for index,cell in headers[:MAX_HEADERS]:
        unit,reason=_header_unit(proofs.get((scope[side+'_table'],index)),cell,index,scope[side+'_table'],
                                 words,boxes,dimensions,scope[side+'_header_box'],body)
        if unit is not None:
            eligible.append(unit)
        else:
            pending.append({'side':side,'table':scope[side+'_table'],'cell':index,'reason':reason})
    if len(headers)>MAX_HEADERS:
        pending.append({'side':side,'table':scope[side+'_table'],'reason':'header_budget_exhausted','unassessed_count':len(headers)-MAX_HEADERS})
        # An unseen header could duplicate an assessed slot; partial inventory cannot prove uniqueness.
        eligible=[]
    conflicts=set()
    for a in eligible:
        for b in eligible:
            if a['cell']!=b['cell'] and (set(a['native_word_orders'])&set(b['native_word_orders'])
                    or _x_overlap(a,b) and max(a['word_band'][0],b['word_band'][0])<min(a['word_band'][1],b['word_band'][1])):
                conflicts.update((a['cell'],b['cell']))
    pending.extend({'side':side,'table':scope[side+'_table'],'cell':cell,'reason':'overlapping_header_leaf_evidence'} for cell in sorted(conflicts))
    eligible=[unit for unit in eligible if unit['cell'] not in conflicts]
    return eligible,pending,_inventory(raw,proofs,words,boxes,dimensions,scope[side+'_table'],scope[side+'_table_box'])


def _x_overlap(left,right):
    return max(left['page_bbox'][0],right['page_bbox'][0])<min(left['page_bbox'][2],right['page_bbox'][2])


def _matches(left,right):
    matches=[]
    for a in left:
        candidates=[b for b in right if a['text']==b['text'] and _x_overlap(a,b)]
        if len(candidates)==1 and sum(b['text']==candidates[0]['text'] and _x_overlap(b,candidates[0]) for b in left)==1:
            matches.append((a,candidates[0]))
    bad=set()
    for a,b in matches:
        for c,d in matches:
            if a['page_bbox'][0]<c['page_bbox'][0] and b['page_bbox'][0]>=d['page_bbox'][0]:
                bad.update((a['cell'],c['cell']))
    return [(a,b) for a,b in matches if a['cell'] not in bad]


def prove_headers(left,right,scope):
    """Retain exact repeated header links and physical fragment candidates, never whole-table approval."""
    a,b=bundle(left),bundle(right)
    keys={'mode','left_table','right_table','left_table_box','right_table_box','left_header_box','right_header_box','fragment_cells'}
    if (a[0]!=b[0] or b[1]!=a[1]+1 or left['native_policy_revision']!=right['native_policy_revision']
            or type(scope) is not dict or set(scope)!=keys or scope['mode'] not in ('repeat','split_fragment') or len(canonical(scope))>32768):
        raise ValueError('Explicit same-document adjacent-page table/header scope required')
    l,pending_l,body_l=_units(left,scope,'left')
    r,pending_r,body_r=_units(right,scope,'right')
    matches=_matches(l,r) if a[2]==b[2] else []
    linked_l,linked_r={x['cell'] for x,_ in matches},{y['cell'] for _,y in matches}
    pending=pending_l+pending_r
    pending.extend({'side':side,'table':unit['table'],'cell':unit['cell'],'reason':'no_unique_exact_physical_header_match'}
                   for side,units,linked in (('left',l,linked_l),('right',r,linked_r)) for unit in units if unit['cell'] not in linked)
    fragment=_fragment(scope,l,r,matches,body_l,body_r)
    return {'format_version':1,'rule_version':RULE_VERSION,'document_sha256':a[0],'left_page':a[1],'right_page':b[1],
            'left_qualification_id':left['qualification_id'],'right_qualification_id':right['qualification_id'],
            'scope':'adjacent_page_header_literals_only','table_scope':scope,
            'repeated_headers':[{'left':_ref(x),'right':_ref(y)} for x,y in matches],
            'fragment_candidate':fragment,'pending':pending,'group_hierarchy_approval':False,
            'table_approval':False,'row_inheritance':False,'fact_approval':False}


def _fragment(scope,left,right,matches,inventory_left,inventory_right):
    if scope['mode']!='split_fragment':
        return None
    refs=scope['fragment_cells']
    if type(refs) is not list or len(refs)!=2 or any(type(n) is not int for n in refs):
        raise ValueError('Explicit source and target fragment cell references required')
    a=next((unit for unit in left if unit['cell']==refs[0]),None)
    b=next((unit for unit in right if unit['cell']==refs[1]),None)
    if a is None or b is None or a['text']==b['text'] or not _x_overlap(a,b):
        return {'state':'pending','reason':'fragment_band_or_column_ambiguous'}
    before=[pair for pair in matches if pair[0]['page_bbox'][2]<=a['page_bbox'][0] and pair[1]['page_bbox'][2]<=b['page_bbox'][0]]
    after=[pair for pair in matches if pair[0]['page_bbox'][0]>=a['page_bbox'][2] and pair[1]['page_bbox'][0]>=b['page_bbox'][2]]
    if (not before or not after or not inventory_left['complete'] or not inventory_right['complete']
            or any(band[1]>a['word_band'][1] for band in inventory_left['bands'])
            or any(band[0]<b['word_band'][0] for band in inventory_right['bands'])):
        return {'state':'pending','reason':'fragment_boundary_or_bracket_ambiguous'}
    if a['word_band'][1]!=max(unit['word_band'][1] for unit in left) or b['word_band'][0]!=min(unit['word_band'][0] for unit in right):
        return {'state':'pending','reason':'fragment_not_boundary_header_band'}
    return {'state':'physical_column_correspondence_only','header_continuity':'pending_reviewed_boundary',
            'left':_ref(a),'right':_ref(b),'anchors':[{'left':_ref(x),'right':_ref(y)} for x,y in (before[-1],after[0])]}
