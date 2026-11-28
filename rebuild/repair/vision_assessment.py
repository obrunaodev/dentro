"""Resolve bounded current deterministic evidence for a literal gap without invoking vision."""
from rebuild.extraction.queue import _identity,StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.repair.scan import _page
from rebuild.repair.verification_store import _selection,_observations,_policy
from rebuild.repair.verification_read import _scope
from rebuild.repair.verification_union import combine
from rebuild.repair.native_copy_store import _active
from rebuild.repair.mixed import selection as mixed_selection
from rebuild.repair.store import _context_page,RULE_VERSION as CELL_RULE
from rebuild.repair.header_store import _row as header_row
from rebuild.repair.vision_policy import validate_gap,crop_pair,ownership,RULE_VERSION


def _base(connection,run_id,page,gap):
    if gap['kind'].startswith('ocr_'):
        value=_selection(connection,run_id,page,gap['ocr_candidate_id'],gap['mixed_region_id'])
        if value['mode'] not in ('scan_eligible','mixed_eligible'):
            raise ValueError('Current persisted OCR observations required for this literal gap')
        return value
    context,native_id,mode,dimensions=_page(connection,run_id,page)
    if native_id is None:
        raise ValueError('A persisted current native checkpoint is required')
    return {'context':context,'native_id':native_id,'mode':mode,'dimensions':dimensions,'policy':_policy(connection)}


def _counterpart(connection,current,ocr_id,orders):
    rows=connection.execute('''SELECT qualification_id FROM public.dentro_iaia_native_copy_qualification
        WHERE scan_run_id=%s AND scan_ocr_id=%s AND scan_page=%s AND revoked_at IS NULL
        ORDER BY qualification_id LIMIT 65''',(current['run_id'],ocr_id,current['page'])).fetchall()
    if len(rows)>64:
        return {'preferred':None,'known':[],'budget':True,'alternatives':[],'conflict':False}
    known,alternatives,covering=[],[],[]
    observed={order:set() for order in orders}
    budget=False
    for (identity,) in rows:
        try:
            value,selected=_active(connection,identity)
        except StaleWork:
            continue
        if selected['scan']['context']!=current['context'] or selected['scan']['native_id']!=current['native_id']:
            continue
        mapping=dict(value['proof']['pairs'])
        if not any(word in mapping for word in orders):
            continue
        known.append(identity)
        selected=[order for order in orders if order in mapping]
        refs=[mapping[word] for word in selected]
        text=connection.execute('''SELECT word->>'text' FROM public.dentro_iaia_native_candidate c,
            jsonb_array_elements(c.candidate->'words') WITH ORDINALITY t(word,ord)
            WHERE c.candidate_id=%s AND ord-1=ANY(%s::int[])
            ORDER BY array_position(%s::int[],(ord-1)::int) LIMIT 8''',(value['copy_native_id'],refs,refs)).fetchall()
        if len(text)!=len(refs) or sum(len(row[0].encode()) for row in text)>4096:
            budget=True
            continue
        literal=[row[0] for row in text]
        for order,word in zip(selected,literal):
            observed[order].add(word)
        source={'qualification_id':identity,'proof_kind':'official_native_counterpart','document_sha256':value['copy_digest'],
                'native_candidate_id':value['copy_native_id'],'page':value['copy_page'],'scan_word_orders':selected,
                'native_word_orders':refs,'literal_sha256':digest(canonical(literal)),'automatic_act_association':False}
        alternatives.append(source)
        if selected==orders:
            covering.append(source)
    conflict=any(len(values)>1 for values in observed.values())
    return {'preferred':covering[0] if covering and not conflict and not budget else None,'known':known,
            'budget':budget,'alternatives':alternatives,'conflict':conflict}


def _literal(connection,current,gap,candidate,native_overlap):
    words=candidate['words']
    physical=None
    if gap['kind']=='ocr_region':
        if words or gap['crop']!=candidate['requested_crop']:
            raise ValueError('Empty OCR gap must cite its exact observed physical crop and zero words')
        # Use the observed rectangle so equivalent JSON encodings share one render key.
        physical=candidate['requested_crop']
        chosen=[]
    else:
        start,end=gap['start_word'],gap['end_word']
        if end>len(words):
            raise ValueError('Literal gap escapes the actual OCR word sequence')
        chosen=words[start:end]
    geometry,reason=crop_pair(candidate,chosen,physical)
    result={'state':'literal_unresolved','reason':'current_ocr_requires_independent_literal_support',
            'word_orders':[word['order'] for word in chosen],'geometry':geometry,'ocr_candidate_id':gap['ocr_candidate_id'],
            'deterministic_refs':{'native_candidate_id':current['native_id'],'ocr_observation':'current_source_native_policy',
                'ocr_observation_decision_id':digest(canonical([current['native_id'],gap['ocr_candidate_id'],current['context']['policy_revision'],2 if gap['mixed_region_id'] is not None else 1])),
                'counterpart_lookup_scope':'registered_current_qualifications_for_this_scan_only'},'original_ocr_union':None,'preferred_native':None}
    if gap['mixed_region_id'] is not None:
        result['deterministic_refs']['mixed_region_id']=gap['mixed_region_id']
    if reason is not None:
        result.update(state='engineering_pending',reason=reason)
        return result
    if ownership(candidate,chosen,physical,current.get('excluded_word_orders',[]),[row[1] for row in native_overlap]):
        result['deterministic_refs']['native_target_overlap_word_orders']=[row[0] for row in native_overlap]
        result.update(state='structural_pending',reason='native_mask_or_word_ownership_unresolved')
        return result
    source_orders=candidate.get('word_source_orders')
    if chosen and source_orders is not None and any(source_orders[b['order']]!=source_orders[a['order']]+1 for a,b in zip(chosen,chosen[1:])):
        result.update(state='engineering_pending',reason='held_tsv_token_between_selected_words')
        return result
    if not chosen:
        result['reason']='empty_ocr_physical_region'
        return result
    selected,proofs,overflow,identities=_scope(connection,current,gap['ocr_candidate_id'],gap['start_word'],gap['end_word'])
    union=combine(selected,proofs,exhausted=overflow,excluded_word_orders=current.get('excluded_word_orders',[]))
    result['original_ocr_union']=union
    result['deterministic_refs']['character_decision_ids']=identities
    copies=_counterpart(connection,current,gap['ocr_candidate_id'],result['word_orders'])
    result['deterministic_refs']['current_counterpart_qualification_ids']=copies['known']
    result['preferred_native_alternatives']=copies['alternatives']
    if copies['conflict']:
        result.update(state='engineering_pending',reason='conflicting_current_native_literals')
    elif overflow or copies['budget']:
        result.update(state='engineering_pending',reason='deterministic_evidence_budget')
    elif copies['preferred'] is not None:
        result.update(state='deterministic_supported',reason='preferred_official_native_literal',preferred_native=copies['preferred'])
    elif union['span_fully_supported']:
        result.update(state='deterministic_supported',reason='current_character_union')
    return result


def _structural(connection,current,gap):
    if gap['kind']=='header':
        row=header_row(connection,current['run_id'],gap['header_id'])
        if current['page'] not in row[1:3]:
            raise ValueError('Header gap belongs to different original pages')
        return {'state':'structural_pending','reason':'header_relationship_is_not_literal_transcription',
                'word_orders':[],'geometry':None,'deterministic_refs':{'header_id':gap['header_id']}}
    if gap['kind']=='mixed_failure':
        value=mixed_selection(connection,current['run_id'],current['page'],gap['region_id'])
        row=value['region']
        if row['status']=='observations_pending':
            raise ValueError('A completed mixed observation must cite its actual OCR gap')
        return {'state':'engineering_pending','reason':'deterministic_method_requires_recovery',
                'word_orders':[],'geometry':None,'deterministic_refs':{'mixed_region_id':gap['region_id'],
                    'method_status':row['status'],'request':row['request'],'plan':row['plan'],'failure':row['failure']}}
    context,native_id=_context_page(connection,current['run_id'],current['page'])
    row=connection.execute('''SELECT q.native_candidate_id,q.native_policy_revision,q.rule_version,
        (SELECT value FROM jsonb_array_elements(q.proof->'cells') value
          WHERE (value->>'table')::int=%s AND (value->>'cell')::int=%s LIMIT 1)
        FROM public.dentro_iaia_layout_qualification q WHERE decision_id=%s''',(gap['table'],gap['cell'],gap['qualification_id'])).fetchone()
    if row is None or row[:3]!=(native_id,context['policy_revision'],CELL_RULE) or row[3] is None:
        raise ValueError('Current exact native cell qualification required')
    cell=row[3]
    if cell['state']=='native_supported' and len(cell['native_word_orders'])>64:
        return {'state':'engineering_pending','reason':'needs_bounded_native_cell_scope','word_orders':[],'geometry':None,
                'deterministic_refs':{'qualification_id':gap['qualification_id'],'table':gap['table'],'cell':gap['cell']}}
    supported=cell['state']=='native_supported' and not cell['merged']
    return {'state':'deterministic_supported' if supported else 'structural_pending',
            'reason':'current_native_cell_literal' if supported else 'cell_ownership_or_layout_unresolved',
            'word_orders':cell['native_word_orders'][:64] if supported else [],'geometry':None,
            'deterministic_refs':{'qualification_id':gap['qualification_id'],'table':gap['table'],'cell':gap['cell']}}


def prepare(connection,run_id,page,gap):
    """Load/hash immutable OCR outside authority locks and retain only bounded selected context."""
    boundary(connection)
    _identity(run_id)
    validate_gap(gap)
    if type(page) is not int or not 1<=page<=2000:
        raise ValueError('Bounded original page required')
    with connection.transaction():
        current=_base(connection,run_id,page,gap)
    candidate=_observations(connection,gap['ocr_candidate_id']) if gap['kind'].startswith('ocr_') else None
    overlaps=[]
    if gap['kind']=='ocr_region':
        crop=gap['crop']
        overlaps=connection.execute('''SELECT (word->>'order')::int,word->'bbox'
            FROM public.dentro_iaia_native_candidate c,jsonb_array_elements(c.candidate->'words') word
            WHERE c.candidate_id=%s AND (word->'bbox'->>0)::float8<%s AND (word->'bbox'->>2)::float8>%s
              AND (word->'bbox'->>1)::float8<%s AND (word->'bbox'->>3)::float8>%s LIMIT 1''',
            (current['native_id'],crop[2],crop[0],crop[3],crop[1])).fetchall()
    return current,{'candidate':candidate,'native_target_overlap':overlaps}


def resolve(connection,run_id,page,gap,expected,prepared):
    """Resolve one bounded current evidence snapshot under the existing source/policy guards."""
    current=_base(connection,run_id,page,gap)
    if current!=expected:
        raise StaleWork('Gap source/native/verification policy changed')
    current={**current,'run_id':run_id,'page':page}
    candidate=prepared['candidate']
    result=(_literal(connection,current,gap,candidate,prepared['native_target_overlap'])
            if candidate is not None else _structural(connection,current,gap))
    result.update(format_version=1,rule_version=RULE_VERSION,run_id=run_id,page=page,gap=gap,
        source_context=current['context'],native_candidate_id=current['native_id'],
        native_policy_revision=current['context']['policy_revision'],verification_policy_revision=current['policy'],
        assessment_scope='literal_gap_readiness_only',dispatch_authorized=False,page_approval=False,fact_approval=False)
    if len(canonical(result))>65536:
        raise ValueError('Bounded deterministic assessment required')
    return result
