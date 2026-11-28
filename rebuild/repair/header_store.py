"""Store current scoped header correspondences and independently revocable boundary reviews."""
from pathlib import Path

from psycopg.types.json import Jsonb

from rebuild.extraction.queue import _identity,_policy,StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.native.layout import layout_page
from rebuild.repair.store import qualify as qualify_cells,_context_page,RULE_VERSION as CELL_RULE
from rebuild.repair.header_policy import bundle,default_scope,prove_headers,RULE_VERSION


def _current(connection,run_id,left_page,left_id,right_id):
    context,left_native=_context_page(connection,run_id,left_page)
    second,right_native=_context_page(connection,run_id,left_page+1)
    if second!=context:
        raise StaleWork('Adjacent pages no longer share one current source/native context')
    for page,identity,native in ((left_page,left_id,left_native),(left_page+1,right_id,right_native)):
        row=connection.execute('''SELECT q.native_candidate_id,q.native_policy_revision,q.rule_version,l.content_digest,l.page
            FROM public.dentro_iaia_layout_qualification q JOIN public.dentro_iaia_layout_candidate l
              ON l.candidate_id=q.layout_candidate_id WHERE q.decision_id=%s''',(identity,)).fetchone()
        if row!=(native,context['policy_revision'],CELL_RULE,context['content_digest'],page):
            raise StaleWork('Header request does not select current native/layout cell qualifications')
    return context


def _load(connection,identity):
    row=connection.execute('''SELECT n.candidate,l.candidate,q.proof,q.native_policy_revision,q.rule_version
        FROM public.dentro_iaia_layout_qualification q JOIN public.dentro_iaia_native_candidate n ON n.candidate_id=q.native_candidate_id
        JOIN public.dentro_iaia_layout_candidate l ON l.candidate_id=q.layout_candidate_id WHERE q.decision_id=%s''',(identity,)).fetchone()
    if row is None:
        raise ValueError('Unknown cell qualification')
    value={'native':row[0],'layout':row[1],'proof':row[2],'qualification_id':identity,
           'native_policy_revision':row[3],'cell_rule_version':row[4]}
    bundle(value)
    return value


def record_headers(connection,run_id,left_page,left_qualification_id,right_qualification_id,*,scope=None,left_table=0,right_table=0,mode='repeat',fragment_cells=None):
    """Record one exact adjacent-page proof from current persisted cells without invoking a model."""
    boundary(connection)
    for value in (run_id,left_qualification_id,right_qualification_id):
        _identity(value)
    if type(left_page) is not int or not 1<=left_page<2000:
        raise ValueError('Bounded adjacent original pages required')
    with connection.transaction():
        expected=_current(connection,run_id,left_page,left_qualification_id,right_qualification_id)
    left,right=_load(connection,left_qualification_id),_load(connection,right_qualification_id)
    selected=default_scope(left,right,left_table,right_table,mode=mode,fragment_cells=fragment_cells) if scope is None else scope
    proof=prove_headers(left,right,selected)
    encoded,scope_bytes=canonical(proof),canonical(selected)
    if len(encoded)>131072:
        raise ValueError('Bounded header proof required')
    identity=digest(canonical([left_qualification_id,right_qualification_id,expected['policy_revision'],RULE_VERSION,selected]))
    checksum=digest(encoded)
    with connection.transaction():
        if _current(connection,run_id,left_page,left_qualification_id,right_qualification_id)!=expected:
            raise StaleWork('Header source/native policy changed during correspondence work')
        inserted=connection.execute('''INSERT INTO public.dentro_iaia_header_correspondence
            (header_id,content_digest,left_page,right_page,left_qualification_id,right_qualification_id,
             native_policy_revision,rule_version,scope,proof,proof_sha256)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s) ON CONFLICT DO NOTHING''',
            (identity,expected['content_digest'],left_page,left_page+1,left_qualification_id,right_qualification_id,
             expected['policy_revision'],RULE_VERSION,scope_bytes.decode(),encoded.decode(),checksum)).rowcount
        row=connection.execute('SELECT scope,proof,proof_sha256 FROM public.dentro_iaia_header_correspondence WHERE header_id=%s',(identity,)).fetchone()
        if row!=(selected,proof,checksum):
            raise ValueError('Immutable header proof conflicts')
    result=read_header(connection,run_id,identity)
    result['new_proof']=inserted
    return result


def qualify_headers(connection,storage,run_id,left_page,*,models_root,models_manifest,left_table=0,right_table=0,mode='repeat',fragment_cells=None,converter=layout_page):
    """Prepare at most two cached cell qualifications, then record one bounded header correspondence."""
    boundary(connection)
    _identity(run_id)
    if type(left_page) is not int or not 1<=left_page<2000 or not isinstance(models_root,Path) or not callable(converter):
        raise ValueError('Bounded adjacent pages and existing offline layout worker required')
    values=[]
    for page in (left_page,left_page+1):
        result=qualify_cells(connection,storage,run_id,page,models_root=models_root,models_manifest=models_manifest,converter=converter)
        if result['status']!='qualified':
            return {'status':result['status'],'page':page,'new_proof':0,'header_continuity':'pending_cells'}
        values.append(result)
    result=record_headers(connection,run_id,left_page,values[0]['decision_id'],values[1]['decision_id'],
                          left_table=left_table,right_table=right_table,mode=mode,fragment_cells=fragment_cells)
    result['new_layout_candidates']=sum(value['new_candidate'] for value in values)
    return result


def _row(connection,run_id,identity):
    row=connection.execute('''SELECT content_digest,left_page,right_page,left_qualification_id,right_qualification_id,
        native_policy_revision,rule_version,scope,proof,proof_sha256,review_id,review_payload,review_revoked_at,review_revocation_reason
        FROM public.dentro_iaia_header_correspondence WHERE header_id=%s FOR UPDATE''',(identity,)).fetchone()
    if row is None or row[6]!=RULE_VERSION:
        raise ValueError('No supported stored header correspondence')
    current=_current(connection,run_id,row[1],row[3],row[4])
    if (row[0]!=current['content_digest'] or row[5]!=current['policy_revision'] or row[2]!=row[1]+1
            or identity!=digest(canonical([row[3],row[4],row[5],RULE_VERSION,row[7]]))
            or digest(canonical(row[8]))!=row[9]):
        raise ValueError('Header proof differs from its current source/cell identities')
    return row


def _review_binding(identity,row):
    return {'header_id':identity,'document_sha256':row[0],'left_page':row[1],'right_page':row[2],
            'left_qualification_id':row[3],'right_qualification_id':row[4],'scope':row[7],
            'fragment':row[8]['fragment_candidate']}


def read_header(connection,run_id,header_id):
    """Read current bounded literal/physical evidence and distinct reviewed continuity; never run extraction."""
    boundary(connection)
    _identity(run_id)
    _identity(header_id)
    with connection.transaction():
        _policy(connection)
        row=_row(connection,run_id,header_id)
        if row[10] is not None and (row[10]!=digest(canonical([header_id,row[11]]))
                or row[11].get('binding')!=_review_binding(header_id,row)):
            raise ValueError('Immutable boundary review differs from its exact header evidence')
        state='missing' if row[10] is None else 'revoked' if row[12] is not None else 'active'
        review={'state':state,'review_id':row[10],'payload':row[11],'revocation_reason':row[13]}
    return {'header_id':header_id,'proof':row[8],'review_binding':_review_binding(header_id,row),
            'boundary_review':review,'reviewed_header_continuity':state=='active',
            'automatic_table_identity':False,'header_group_approval':False,'row_inheritance':False,'fact_approval':False,
            'read_time_evidence':True,'write_capability':False}


def review_boundary(connection,run_id,header_id,review):
    """Attach one trusted source-bound split review without replacing the immutable automatic proof."""
    boundary(connection)
    _identity(run_id)
    _identity(header_id)
    if (type(review) is not dict or set(review)!={'kind','reviewer','reason','binding'}
            or review['kind']!='reviewed_split_header_boundary' or not isinstance(review['reviewer'],str)
            or not 1<=len(review['reviewer'])<=120 or not isinstance(review['reason'],str) or not 1<=len(review['reason'])<=500
            or len(canonical(review))>32768):
        raise ValueError('Trusted bounded split-boundary provenance required; no accepted flag or transcript')
    identity=digest(canonical([header_id,review]))
    with connection.transaction():
        _policy(connection)
        row=_row(connection,run_id,header_id)
        fragment=row[8]['fragment_candidate']
        if (fragment is None or fragment['state']!='physical_column_correspondence_only'
                or review['binding']!=_review_binding(header_id,row)):
            raise ValueError('Review must bind the exact current physical fragment/header evidence')
        if row[12] is not None:
            raise StaleWork('Withdrawn boundary review cannot reactivate')
        if row[10] is not None and (row[10],row[11])!=(identity,review):
            raise ValueError('An immutable split-boundary review already exists')
        inserted=connection.execute('''UPDATE public.dentro_iaia_header_correspondence SET review_id=%s,review_payload=%s
            WHERE header_id=%s AND review_id IS NULL''',(identity,Jsonb(review),header_id)).rowcount
    result=read_header(connection,run_id,header_id)
    result['new_review']=inserted
    return result


def revoke_boundary(connection,header_id,reason):
    """Withdraw a reviewed split association while preserving automatic literal links and review history."""
    boundary(connection)
    _identity(header_id)
    if not isinstance(reason,str) or not 1<=len(reason)<=500:
        raise ValueError('Explicit boundary withdrawal reason required')
    with connection.transaction():
        _policy(connection)
        changed=connection.execute('''UPDATE public.dentro_iaia_header_correspondence
            SET review_revoked_at=clock_timestamp(),review_revocation_reason=%s
            WHERE header_id=%s AND review_id IS NOT NULL AND review_revoked_at IS NULL''',(reason,header_id)).rowcount
    return {'header_id':header_id,'review_withdrawn':bool(changed)}
