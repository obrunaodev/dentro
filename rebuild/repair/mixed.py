"""Persist bounded mixed-page recovery intents using existing public OCR payloads and execution leases."""
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.evidence.store import read_body
from rebuild.evidence.storage import StorageError
from rebuild.extraction import execution
from rebuild.extraction.queue import _identity,_context,_authorize,LeaseLost,StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.native.images import inspect_images,plan_image_regions
from rebuild.native.ocr import ocr_page,inspect_ocr
from rebuild.native.uncovered import ocr_uncovered,MASK_POLICY
from rebuild.repair.scan import _page,_runtime,_reference,_cached,_verified_payload,_matching_payload,_alias,_crop
from rebuild.repair.mixed_policy import request,mask_refs,observations,RULE_VERSION as OBSERVATION_RULE

RULE_VERSION=1
FIELDS=('run_id','native_candidate_id','native_policy_revision','page','request_key','rule_version','status','request','plan','observation_decision_id','failure')


def _current(connection,run_id,page):
    context,native_id,mode,dimensions=_page(connection,run_id,page)
    if mode not in ('native_bypass','scan_eligible'):
        raise ValueError('A current accepted-native or empty-native checkpoint is required; unresolved native stays held')
    return context,native_id,dimensions


def _ledger(connection,run_id,page,context,native_id,key,req,plan,status,observation=None,failure=None):
    value=dict(zip(FIELDS,(run_id,native_id,context['policy_revision'],page,key,RULE_VERSION,status,req,plan,observation,failure)))
    identity=digest(canonical(value))
    inserted=connection.execute('''INSERT INTO public.dentro_iaia_mixed_region_decision
        (region_id,run_id,native_candidate_id,native_policy_revision,page,request_key,rule_version,status,request,plan,observation_decision_id,failure)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
        (identity,run_id,native_id,context['policy_revision'],page,key,RULE_VERSION,status,Jsonb(req),Jsonb(plan),observation,Jsonb(failure) if failure is not None else None)).rowcount
    return identity,inserted


def _stored(connection,identity):
    row=connection.execute('''SELECT run_id,native_candidate_id,native_policy_revision,page,request_key,rule_version,status,
        request,plan,observation_decision_id,failure FROM public.dentro_iaia_mixed_region_decision WHERE region_id=%s''',(identity,)).fetchone()
    if row is None or row[5]!=RULE_VERSION or digest(canonical(dict(zip(FIELDS,row))))!=identity:
        raise ValueError('Unknown or conflicting immutable mixed-region decision')
    return dict(zip(FIELDS,row))


def _terminal(connection,run_id,native_id,revision,key):
    row=connection.execute('''SELECT f.region_id,f.failure,e.attempts,e.lifetime_attempts,e.operator_retries,e.cache_key
        FROM public.dentro_iaia_mixed_region_decision f JOIN public.dentro_iaia_native_execution_lease e
          ON e.cache_key=coalesce(f.failure->>'cache_key',f.plan->>'cache_key')::char(64)
        WHERE f.run_id=%s AND f.native_candidate_id=%s AND f.native_policy_revision=%s AND f.request_key=%s
          AND f.status IN ('failed','requested') AND (e.state='exhausted' OR (e.attempts>=3 AND
            (e.state='available' OR e.state='leased' AND e.expires_at<=clock_timestamp())))
        ORDER BY coalesce(f.failure->>'lifetime_attempts',f.plan->>'lifetime_attempts')::bigint DESC NULLS LAST,
          (f.status='failed') DESC,f.created_at DESC,f.region_id LIMIT 1''',
        (run_id,native_id,revision,key)).fetchone()
    if row is None:
        return None
    return {'status':'exhausted','region_id':row[0],'failure':row[1] if row[1] is not None else {'code':'expired_claim_budget','cache_key':row[5]},'cache_key':row[5],
            'attempts':row[2],'lifetime_attempts':row[3],'operator_retries':row[4],
            'new_candidate':0,'new_region':0,'page_completeness':False}


def selection(connection,run_id,page,region_id,ocr_id=None):
    """Resolve one exact current mixed-region authority for reads and later independent verification."""
    _identity(run_id)
    _identity(region_id)
    if ocr_id is not None:
        _identity(ocr_id)
    if type(page) is not int or not 1<=page<=2000:
        raise ValueError('Bounded original mixed page required')
    context,native_id,dimensions=_current(connection,run_id,page)
    row=_stored(connection,region_id)
    if (row['run_id'],row['page'],row['native_candidate_id'],row['native_policy_revision'])!=(run_id,page,native_id,context['policy_revision']):
        raise StaleWork('Mixed region belongs to an older source/native context')
    result={'context':context,'native_id':native_id,'dimensions':dimensions,'region':row,'mixed_region_id':region_id}
    if row['status']!='observations_pending':
        if ocr_id is not None:
            raise ValueError('Held/failed mixed region cannot authorize OCR verification')
        return result
    observed=connection.execute('''SELECT d.ocr_candidate_id,d.decision->'excluded_word_orders'
        FROM public.dentro_iaia_ocr_observation_decision d JOIN public.dentro_iaia_ocr_candidate c ON c.candidate_id=d.ocr_candidate_id
        WHERE d.decision_id=%s AND d.native_candidate_id=%s AND d.native_policy_revision=%s AND d.rule_version=%s
          AND c.content_digest=%s AND c.page=%s''',
        (row['observation_decision_id'],native_id,context['policy_revision'],OBSERVATION_RULE,context['content_digest'],page)).fetchone()
    if observed is None or ocr_id is not None and observed[0]!=ocr_id:
        raise ValueError('Mixed region does not select the exact current OCR observation')
    if row['observation_decision_id']!=digest(canonical([native_id,observed[0],context['policy_revision'],OBSERVATION_RULE])):
        raise ValueError('Mixed observation identity differs from its immutable scope')
    excluded=observed[1]
    if type(excluded) is not list or len(excluded)>4096 or any(type(n) is not int or not 0<=n<4096 for n in excluded):
        raise ValueError('Bounded mixed overlap references required')
    result.update(ocr_id=observed[0],excluded_word_orders=excluded)
    return result


def _plan(raw,page,native,req,image_inspector):
    if req['kind']=='uncovered':
        refs=mask_refs(native,req['crop'])
        return {'kind':'uncovered','state':'held' if refs is None else 'eligible','native_mask_refs':refs,
                'mask_policy':MASK_POLICY,'token_policy_version':2,'reason':'native_mask_budget' if refs is None else None}
    images=image_inspector(raw,page)
    empty=plan_image_regions(native,images,[])
    if req['placement']>=len(images['placements']):
        return {'kind':'image','state':'held','reason':'no_such_image_placement',
                'image_candidate_sha256':empty['image_candidate_sha256'],'issues':empty['issues']}
    planned=plan_image_regions(native,images,[{'request_id':'region','placement':req['placement'],'crop':tuple(req['crop'])}])
    region=planned['regions'][0]
    return {'kind':'image','state':'eligible' if region['state']=='eligible' else 'held','region':region,
            'image_candidate_sha256':planned['image_candidate_sha256'],'image_method':images['method'],
            'placement':images['placements'][req['placement']],'issues':planned['issues'],
            'unrequested_placements':planned['unrequested_placements']}


def _commit(connection,run_id,page,expected,native_id,dimensions,key,req,plan,physical_key,runtime,runtime_digest,candidate,identity,encoded,decision,token):
    decision_id=digest(canonical([native_id,identity,expected['policy_revision'],OBSERVATION_RULE]))
    physical_region=_crop(tuple(req['crop']),dimensions) if req['kind']=='image' else req['crop']
    with connection.transaction():
        if _current(connection,run_id,page)!=(expected,native_id,dimensions):
            raise StaleWork('Source/native policy changed during mixed recovery')
        existing=_reference(connection,physical_key)
        if existing is not None and existing!=(identity,runtime_digest):
            raise ValueError('Mixed physical request alias conflicts')
        if existing is None and not execution.valid(connection,physical_key,token):
            raise LeaseLost('Mixed OCR execution lease expired or rotated')
        inserted=connection.execute('''INSERT INTO public.dentro_iaia_ocr_candidate
            (cache_key,candidate_id,content_digest,page,requested_crop,runtime_digest,runtime_identity,candidate)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
            (physical_key,identity,expected['content_digest'],page,Jsonb(physical_region),runtime_digest,Jsonb(runtime),encoded)).rowcount
        body=connection.execute('SELECT content_digest,page,runtime_digest FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s',(identity,)).fetchone()
        if body!=(expected['content_digest'],page,runtime_digest):
            raise ValueError('Mixed immutable payload identity conflicts')
        aliased=_alias(connection,physical_key,identity,physical_region,runtime_digest)
        decided=connection.execute('''INSERT INTO public.dentro_iaia_ocr_observation_decision
            (decision_id,native_candidate_id,ocr_candidate_id,native_policy_revision,rule_version,decision)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (decision_id,native_id,identity,expected['policy_revision'],OBSERVATION_RULE,Jsonb(decision))).rowcount
        if connection.execute('SELECT decision FROM public.dentro_iaia_ocr_observation_decision WHERE decision_id=%s',(decision_id,)).fetchone()!=(decision,):
            raise ValueError('Mixed immutable observation decision conflicts')
        region_id,regions=_ledger(connection,run_id,page,expected,native_id,key,req,plan,'observations_pending',decision_id)
        if existing is None and not execution.complete(connection,physical_key,token):
            raise LeaseLost('Mixed lease expired before atomic observation/region commit')
    return {'status':'observations_pending','region_id':region_id,'candidate_id':identity,'decision_id':decision_id,
            'new_candidate':inserted,'new_alias':aliased,'new_decision':decided,'new_region':regions,'cache_key':physical_key,
            'literal_verified':False,'fact_approval':False,'native_preserved':True,'page_completeness':False}


def _recover(connection,storage,run_id,page,expected,native_id,dimensions,key,req,plan,native,runtime,ocr,uncovered):
    runtime_digest=digest(canonical(runtime))
    physical_crop=tuple(req['crop'])
    if req['kind']=='image':
        region=_crop(physical_crop,dimensions)
        physical_key=digest(canonical([expected['content_digest'],page,region,'tesseract-tsv',runtime_digest]))
        physical_crop=None if region=='full-page' else physical_crop
    else:
        physical_key=digest(canonical([expected['content_digest'],page,'mixed-region',native_id,req,plan,runtime_digest]))
    token=uuid4()
    with connection.transaction():
        if _current(connection,run_id,page)!=(expected,native_id,dimensions):
            raise StaleWork('Source/native policy changed before mixed claim')
        if _reference(connection,physical_key) is None:
            state,_=execution.acquire(connection,physical_key,token,120)
            if state in ('busy','exhausted'):
                row=connection.execute('SELECT attempts,lifetime_attempts,operator_retries FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s',(physical_key,)).fetchone()
                result={'status':state,'cache_key':physical_key,'attempts':row[0],'lifetime_attempts':row[1],'operator_retries':row[2],'page_completeness':False}
                if state=='exhausted':
                    result['region_id'],_=_ledger(connection,run_id,page,expected,native_id,key,req,plan,'failed',failure={
                        'code':'execution_budget_exhausted','cache_key':physical_key,'execution_state':'exhausted',
                        'attempts':row[0],'lifetime_attempts':row[1],'operator_retries':row[2]})
                return result
            row=connection.execute('SELECT attempts,lifetime_attempts,operator_retries FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s',(physical_key,)).fetchone()
            _ledger(connection,run_id,page,expected,native_id,key,req,{'state':'claimed','cache_key':physical_key,'token':str(token),
                'attempts':row[0],'lifetime_attempts':row[1],'operator_retries':row[2]},'requested')
    try:
        cached=_cached(connection,physical_key)
        if cached is not None:
            identity,candidate=_verified_payload(cached,runtime,runtime_digest)
        else:
            raw=read_body(connection,storage,expected['content_digest'])
            candidate=(ocr(raw,page,physical_crop) if req['kind']=='image'
                       else uncovered(raw,page,native,plan['native_mask_refs'],tuple(req['crop'])))
            identity=digest(canonical({'runtime':runtime,'candidate':candidate}))
        if digest(canonical(native))!=native_id:
            raise ValueError('CPU producer changed the exact native evidence input')
        decision=observations(candidate,expected,page,physical_crop,runtime['ocr'] if req['kind']=='uncovered' else runtime,native,plan.get('native_mask_refs'),req['kind'])
        encoded=canonical(candidate).decode()
        if cached is None:
            matching=_matching_payload(connection,expected,page,runtime_digest,runtime,encoded,identity)
            if matching is not None:
                identity,candidate=_verified_payload(matching,runtime,runtime_digest)
        return _commit(connection,run_id,page,expected,native_id,dimensions,key,req,plan,physical_key,runtime,runtime_digest,
                       candidate,identity,encoded,decision,token)
    except (OSError,ValueError,StorageError) as error:
        failure={'code':type(error).__name__,'reason':str(error)[:500],'attempt_token':str(token),'cache_key':physical_key}
        with connection.transaction():
            execution.fail(connection,physical_key,token,failure)
            row=connection.execute('SELECT state,attempts,lifetime_attempts,operator_retries FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s',(physical_key,)).fetchone()
            failure.update(execution_state=row[0],attempts=row[1],lifetime_attempts=row[2],operator_retries=row[3])
        with connection.transaction():
            if _current(connection,run_id,page)==(expected,native_id,dimensions):
                _ledger(connection,run_id,page,expected,native_id,key,req,plan,'failed',failure=failure)
        raise


def recover_region(connection,storage,run_id,page,kind,crop,*,placement=None,ocr=ocr_page,uncovered=ocr_uncovered,inspector=inspect_ocr,image_inspector=inspect_images,_intent_id=None):
    """Recover one explicit mixed crop as pending observations while preserving the current native checkpoint."""
    boundary(connection)
    _identity(run_id)
    if type(page) is not int or not 1<=page<=2000 or any(not callable(f) for f in (ocr,uncovered,inspector,image_inspector)):
        raise ValueError('Bounded current page and trusted CPU producer boundaries required')
    if _intent_id is not None:
        _identity(_intent_id)
    with connection.transaction():
        context,native_id,dimensions=_current(connection,run_id,page)
    req=request(kind,crop,placement,dimensions)
    runtime=_runtime(inspector)
    if kind=='uncovered':
        runtime={'ocr':runtime,'producer':{'name':'tesseract-tsv-native-masked','mask_policy':MASK_POLICY,'token_policy_version':2}}
    key=digest(canonical([native_id,req,digest(canonical(runtime)),RULE_VERSION]))
    with connection.transaction():
        if _current(connection,run_id,page)!=(context,native_id,dimensions):
            raise StaleWork('Source/native policy changed during mixed runtime inspection')
        old=connection.execute('''SELECT region_id FROM public.dentro_iaia_mixed_region_decision
            WHERE run_id=%s AND native_candidate_id=%s AND native_policy_revision=%s AND request_key=%s
              AND status IN ('held','observations_pending') LIMIT 2''',(run_id,native_id,context['policy_revision'],key)).fetchall()
        if _intent_id is not None:
            intent=_stored(connection,_intent_id)
            if (intent['status']!='requested' or intent['run_id']!=run_id or intent['native_candidate_id']!=native_id
                    or intent['native_policy_revision']!=context['policy_revision'] or intent['request_key']!=key or intent['request']!=req):
                raise StaleWork('Stored request no longer matches current native/runtime context')
        if not old:
            _ledger(connection,run_id,page,context,native_id,key,req,{'state':'requested'},'requested')
        terminal=_terminal(connection,run_id,native_id,context['policy_revision'],key) if not old else None
    if terminal is not None:
        return terminal
    if len(old)>1:
        raise ValueError('Mixed request has conflicting immutable outcomes')
    if old:
        with connection.transaction():
            selected=selection(connection,run_id,page,old[0][0])
        return {'status':selected['region']['status'],'region_id':old[0][0],'candidate_id':selected.get('ocr_id'),
                'new_candidate':0,'new_alias':0,'new_decision':0,'new_region':0,'native_preserved':True,'page_completeness':False}
    native=connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(native_id,)).fetchone()[0]
    if digest(canonical(native))!=native_id:
        raise ValueError('Immutable native candidate digest differs')
    if kind=='image':
        try:
            raw=read_body(connection,storage,context['content_digest'])
            plan=_plan(raw,page,native,req,image_inspector)
        except (OSError,ValueError,StorageError) as error:
            plan={'kind':'image','state':'held','reason':'image_planning_boundary_unresolved',
                  'code':type(error).__name__,'detail':str(error)[:500]}
    else:
        plan=_plan(None,page,native,req,image_inspector)
    if len(canonical(plan))>65536:
        raise ValueError('Bounded region plan metadata required')
    if plan['state']=='held':
        with connection.transaction():
            if _current(connection,run_id,page)!=(context,native_id,dimensions):
                raise StaleWork('Source/native policy changed during mixed planning')
            identity,inserted=_ledger(connection,run_id,page,context,native_id,key,req,plan,'held')
        return {'status':'held','region_id':identity,'new_region':inserted,'plan':plan,'page_completeness':False}
    return _recover(connection,storage,run_id,page,context,native_id,dimensions,key,req,plan,native,runtime,ocr,uncovered)


def pending_regions(connection,run_id,*,after='0'*64,limit=20):
    """Discover bounded stored unresolved requests without caller-supplied crops or a parallel queue."""
    boundary(connection)
    _identity(run_id)
    _identity(after)
    if type(limit) is not int or not 1<=limit<=64:
        raise ValueError('Bounded stored-request cursor required')
    with connection.transaction():
        context=_context(connection,run_id)
        _authorize(connection,context)
        rows=connection.execute('''SELECT r.region_id,r.page,r.request FROM public.dentro_iaia_mixed_region_decision r
            WHERE r.run_id=%s AND r.native_policy_revision=%s AND r.status='requested' AND r.plan->>'state'='requested' AND r.region_id>%s
              AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_mixed_region_decision d
                WHERE d.run_id=r.run_id AND d.native_candidate_id=r.native_candidate_id
                  AND d.native_policy_revision=r.native_policy_revision AND d.request_key=r.request_key
                  AND d.status IN ('held','observations_pending'))
              AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_mixed_region_decision f
                JOIN public.dentro_iaia_native_execution_lease e ON e.cache_key=coalesce(f.failure->>'cache_key',f.plan->>'cache_key')::char(64)
                WHERE f.run_id=r.run_id AND f.native_candidate_id=r.native_candidate_id
                  AND f.native_policy_revision=r.native_policy_revision AND f.request_key=r.request_key AND f.status IN ('failed','requested')
                  AND (e.state='exhausted' OR e.attempts>=3 AND (e.state='available' OR e.state='leased' AND e.expires_at<=clock_timestamp())))
            ORDER BY r.region_id LIMIT %s''',(run_id,context['policy_revision'],after,limit+1)).fetchall()
        for identity,page,req in rows[:limit]:
            selection(connection,run_id,page,identity)
    return {'requests':[{'intent_id':r[0],'page':r[1],'request':r[2]} for r in rows[:limit]],
            'next_cursor':rows[limit-1][0] if len(rows)>limit else None,'limit':limit,'read_time_evidence':True,'write_capability':False}


def resume_region(connection,storage,intent_id,**workers):
    """Resume a stored exact request through the same current-context and global execution fence."""
    boundary(connection)
    _identity(intent_id)
    if any(key not in ('ocr','uncovered','inspector','image_inspector') or not callable(value) for key,value in workers.items()):
        raise ValueError('Trusted CPU producer boundaries required')
    with connection.transaction():
        row=_stored(connection,intent_id)
        if row['status']!='requested':
            raise ValueError('An immutable requested intent is required')
        selection(connection,row['run_id'],row['page'],intent_id)
        terminal=_terminal(connection,row['run_id'],row['native_candidate_id'],row['native_policy_revision'],row['request_key'])
    if terminal is not None:
        return terminal
    req=row['request']
    return recover_region(connection,storage,row['run_id'],row['page'],req['kind'],tuple(req['crop']),
                          placement=req['placement'],_intent_id=intent_id,**workers)
