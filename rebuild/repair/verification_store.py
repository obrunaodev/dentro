"""Persist independent pixel candidates and exact OCR character support under current authority."""
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.evidence.store import read_body
from rebuild.evidence.storage import StorageError
from rebuild.extraction import execution
from rebuild.extraction.queue import _identity,LeaseLost,StaleWork
from rebuild.institutions.source import canonical,digest
from rebuild.listings.store import boundary
from .scan import _page,_verified_payload
from .verification_binding import profile,payload,retained
from .verification_plan import regions
from .verification_policy import align,RULE_VERSION


def _policy(connection):
    connection.execute('SELECT pg_advisory_xact_lock(1313051)')
    row = connection.execute('SELECT revision,rule_version FROM public.dentro_iaia_pixel_verification_policy ORDER BY revision DESC LIMIT 1').fetchone()
    if row is None or row[1]!=RULE_VERSION:
        raise StaleWork('No supported current pixel-verification policy')
    return row[0]


def advance_policy(connection,expected,reason):
    """Advance trusted operator verification policy without rewriting retained independent evidence."""
    boundary(connection)
    if type(expected) is not int or expected<1 or not isinstance(reason,str) or not 1<=len(reason)<=500:
        raise ValueError('Expected verification policy and explicit reason required')
    with connection.transaction():
        if _policy(connection)!=expected:
            raise StaleWork('Pixel-verification policy changed')
        connection.execute('''INSERT INTO public.dentro_iaia_pixel_verification_policy(revision,rule_version,reason)
            VALUES (%s,%s,%s)''',(expected+1,RULE_VERSION,reason))
    return expected+1


def _selection(connection,run_id,page,ocr_id,region_decision_id=None):
    context,native_id,mode,dimensions = _page(connection,run_id,page)
    if region_decision_id is not None:
        from .mixed import selection
        selected=selection(connection,run_id,page,region_decision_id,ocr_id)
        return {'context':context,'native_id':native_id,'mode':'mixed_eligible','dimensions':dimensions,
                'policy':_policy(connection),'ocr_id':ocr_id,'mixed_region_id':region_decision_id,
                'excluded_word_orders':selected['excluded_word_orders']}
    if mode!='scan_eligible':
        return {'context':context,'native_id':native_id,'mode':mode,'dimensions':dimensions}
    policy = _policy(connection)
    selected = connection.execute('''SELECT 1 FROM public.dentro_iaia_ocr_candidate c
        JOIN public.dentro_iaia_ocr_observation_decision d ON d.ocr_candidate_id=c.candidate_id
        WHERE c.candidate_id=%s AND c.content_digest=%s AND c.page=%s AND d.native_candidate_id=%s
          AND d.native_policy_revision=%s AND d.rule_version=1''',
        (ocr_id,context['content_digest'],page,native_id,context['policy_revision'])).fetchone()
    if selected is None:
        raise ValueError('Current native/source policy does not select this OCR candidate')
    return {'context':context,'native_id':native_id,'mode':mode,'dimensions':dimensions,'policy':policy,'ocr_id':ocr_id}


def _observations(connection,ocr_id):
    row = connection.execute('''SELECT candidate_id,cache_key,runtime_digest,runtime_identity,candidate
        FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s''',(ocr_id,)).fetchone()
    if row is None:
        raise ValueError('Unknown OCR candidate')
    _,candidate = _verified_payload(row,row[3],row[2])
    return candidate


def _cached(connection,key):
    return connection.execute('''SELECT c.candidate_id,c.profile,c.candidate,a.target_crop,a.context_crop,a.profile_digest
        FROM public.dentro_iaia_pixel_verification_alias a
        JOIN public.dentro_iaia_pixel_verification_candidate c ON c.candidate_id=a.candidate_id WHERE a.cache_key=%s''',(key,)).fetchone()


def _alias(connection,key,identity,region,worker_profile):
    values = (identity,region['target'],region['context'],worker_profile['profile_digest'])
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_pixel_verification_alias
        (cache_key,candidate_id,target_crop,context_crop,profile_digest) VALUES (%s,%s,%s,%s,%s)
        ON CONFLICT DO NOTHING''',(key,identity,Jsonb(values[1]),Jsonb(values[2]),values[3])).rowcount
    row = connection.execute('''SELECT candidate_id,target_crop,context_crop,profile_digest
        FROM public.dentro_iaia_pixel_verification_alias WHERE cache_key=%s''',(key,)).fetchone()
    if row!=values:
        raise ValueError('Immutable pixel request alias conflicts')
    return inserted


def _retain(connection,selection,page,worker_profile,artifact,identity,encoded):
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_pixel_verification_candidate
        (candidate_id,content_digest,page,profile_digest,profile,candidate) VALUES (%s,%s,%s,%s,%s,%s::jsonb)
        ON CONFLICT DO NOTHING''',(identity,selection['context']['content_digest'],page,
        worker_profile['profile_digest'],Jsonb(worker_profile),encoded)).rowcount
    row = connection.execute('''SELECT content_digest,page,profile_digest FROM public.dentro_iaia_pixel_verification_candidate
        WHERE candidate_id=%s''',(identity,)).fetchone()
    if row!=(selection['context']['content_digest'],page,worker_profile['profile_digest']):
        raise ValueError('Immutable pixel candidate identity conflicts')
    return inserted


def _prepared_decision(selection,region,identity,decision):
    values = (selection['native_id'],selection['ocr_id'],identity,region['start_word'],region['end_word'],
              selection['context']['policy_revision'],selection['policy'],RULE_VERSION)
    decision_id = digest(canonical(values))
    encoded = canonical(decision)
    if len(encoded)>131072:
        raise ValueError('Bounded exact-character decision required')
    return decision_id,values,encoded.decode('utf-8'),decision


def _decision(connection,prepared):
    decision_id,values,encoded,decision = prepared
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_pixel_span_decision
        (decision_id,native_candidate_id,ocr_candidate_id,verification_candidate_id,start_word,end_word,
         native_policy_revision,verification_policy_revision,rule_version,decision)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
        (decision_id,*values,encoded)).rowcount
    row = connection.execute('SELECT decision FROM public.dentro_iaia_pixel_span_decision WHERE decision_id=%s',(decision_id,)).fetchone()
    if row!=(decision,):
        raise ValueError('Immutable exact-character decision conflicts')
    return decision_id,inserted


def _finish(connection,key,token,state):
    if state!='unavailable':
        if not execution.complete(connection,key,token):
            raise LeaseLost('Pixel verification expired before support commit')
        return
    changed = connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET
        state=CASE WHEN attempts>=3 THEN 'exhausted' ELSE 'available' END,lease_token=NULL,expires_at=NULL,last_failure=%s
        WHERE cache_key=%s AND state='leased' AND lease_token=%s AND expires_at>clock_timestamp()''',
        (Jsonb({'code':'pixel_provider_unavailable','next_step':'wait_trusted_provider_or_explicit_retry_after_exhaustion'}),key,token)).rowcount
    if changed!=1:
        raise LeaseLost('Unavailable pixel receipt arrived after expiry')


def _commit(connection,run_id,page,expected,region,key,worker_profile,artifact,identity,encoded,prepared,token):
    with connection.transaction():
        if _selection(connection,run_id,page,expected['ocr_id'],expected.get('mixed_region_id'))!=expected:
            raise StaleWork('Source/native/verification policy changed during pixel verification')
        existing = connection.execute('SELECT candidate_id FROM public.dentro_iaia_pixel_verification_alias WHERE cache_key=%s',(key,)).fetchone()
        if existing is not None and existing!=(identity,):
            raise ValueError('Immutable pixel alias selects another candidate')
        if existing is None and not execution.valid(connection,key,token):
            raise LeaseLost('Pixel verification lease expired or rotated')
        inserted = _retain(connection,expected,page,worker_profile,artifact,identity,encoded)
        aliased = _alias(connection,key,identity,region,worker_profile) if artifact['state']!='unavailable' else 0
        decision_id,decided = _decision(connection,prepared)
        if existing is None:
            _finish(connection,key,token,artifact['state'])
    decision = prepared[3]
    return {'status':'evidence_recorded','decision_id':decision_id,'candidate_id':identity,'cache_key':key,
            'start_word':region['start_word'],'end_word':region['end_word'],'new_candidate':inserted,
            'new_alias':aliased,'new_decision':decided,'candidate_alignment':decision,'provider_state':artifact['state']}


def _claim(connection,run_id,page,selection,key,token):
    with connection.transaction():
        if _selection(connection,run_id,page,selection['ocr_id'],selection.get('mixed_region_id'))!=selection:
            raise StaleWork('Source/native/verification policy changed before pixel claim')
        if connection.execute('SELECT 1 FROM public.dentro_iaia_pixel_verification_alias WHERE cache_key=%s',(key,)).fetchone():
            return 'cached'
        state,_ = execution.acquire(connection,key,token,120)
        return state


def _verify_region(connection,storage,provider,run_id,page,selection,observations,region,worker_profile):
    if any(region['start_word']<=word<region['end_word'] for word in selection.get('excluded_word_orders',[])):
        raise ValueError('Native-overlap observations cannot enter independent support work')
    key = digest(canonical([selection['context']['content_digest'],page,region['target'],region['context'],worker_profile['profile_digest']]))
    token = uuid4()
    state = _claim(connection,run_id,page,selection,key,token)
    if state in ('busy','exhausted'):
        counters = connection.execute('''SELECT attempts,lifetime_attempts,operator_retries
            FROM public.dentro_iaia_native_execution_lease WHERE cache_key=%s''',(key,)).fetchone()
        if counters is None:
            raise ValueError('Pixel execution history is missing')
        return {'status':state,'start_word':region['start_word'],'end_word':region['end_word'],'cache_key':key,
                'attempts':counters[0],'lifetime_attempts':counters[1],'operator_retries':counters[2]}
    try:
        with connection.transaction():
            cached = _cached(connection,key)
        if cached is not None:
            identity,stored_profile,artifact,target,context,profile_digest = cached
            if (stored_profile!=worker_profile or digest(canonical({'profile':stored_profile,'candidate':artifact}))!=identity
                    or (target,context,profile_digest)!=(region['target'],region['context'],worker_profile['profile_digest'])):
                raise ValueError('Stored independent pixel candidate digest differs')
            source = {'content_digest':selection['context']['content_digest'],'page':page}
            retained(artifact,source,region,worker_profile,(observations['width'],observations['height']))
        else:
            raw = read_body(connection,storage,selection['context']['content_digest'])
            receipt = provider.transcribe(raw,page,tuple(region['target']),tuple(region['context']))
            source = {'content_digest':selection['context']['content_digest'],'page':page}
            artifact = payload(receipt,source,region,worker_profile,(observations['width'],observations['height']))
            identity = digest(canonical({'profile':worker_profile,'candidate':artifact}))
        decision = align(observations['words'][region['start_word']:region['end_word']],artifact['transcript'],artifact['state'])
        encoded = canonical(artifact).decode('utf-8')
        prepared = _prepared_decision(selection,region,identity,decision)
        result = _commit(connection,run_id,page,selection,region,key,worker_profile,artifact,identity,encoded,prepared,token)
        from .verification_read import evidence
        current = evidence(connection,run_id,page,selection['ocr_id'],result['decision_id'],region_decision_id=selection.get('mixed_region_id'))['current']
        result.update(status=current['state'],current=current,read_time_evidence=True,write_capability=False)
        return result
    except (OSError,ValueError,StorageError) as error:
        with connection.transaction():
            execution.fail(connection,key,token,{'code':type(error).__name__,'reason':str(error)[:500],'next_step':'pixel_verification_review'})
        raise


def verify_page(connection,storage,run_id,page,ocr_candidate_id,*,provider,after_word=0,max_regions=4,region_decision_id=None):
    """Automatically verify a finite OCR region window through a configured trusted pixel worker."""
    boundary(connection)
    _identity(run_id)
    _identity(ocr_candidate_id)
    if (type(page) is not int or not 1<=page<=2000 or not callable(getattr(provider,'profile',None))
            or not callable(getattr(provider,'transcribe',None))):
        raise ValueError('Bounded page and trusted configured pixel provider required')
    with connection.transaction():
        selection = _selection(connection,run_id,page,ocr_candidate_id,region_decision_id)
    if selection['mode'] not in ('scan_eligible','mixed_eligible'):
        return {'status':selection['mode'],'regions':[],'page_approval':False,'fact_approval':False}
    with connection.transaction():
        observations = _observations(connection,ocr_candidate_id)
    if selection['mode']=='mixed_eligible':
        observations={**observations,'excluded_word_orders':selection['excluded_word_orders']}
    plan = regions(observations,after_word=after_word,limit=max_regions)
    worker_profile = profile(provider.profile())
    results = []
    for region in plan['regions']:
        if region['state']!='planned':
            results.append({'status':region['state'],'start_word':region['start_word'],'end_word':region['end_word']})
            continue
        results.append(_verify_region(connection,storage,provider,run_id,page,selection,observations,region,worker_profile))
    return {'status':'region_window_finished','regions':results,'next_word':plan['next_word'],'word_count':plan['word_count'],
            'after_word':after_word,'limit':max_regions,'native_candidate_id':selection['native_id'],
            'native_policy_revision':selection['context']['policy_revision'],'verification_policy_revision':selection['policy'],
            'page_approval':False,'fact_approval':False}


def retry_region(connection,run_id,page,ocr_candidate_id,*,provider,after_word,expected_lifetime,reason,region_decision_id=None):
    """Grant one explicit finite retry budget for the derived current region using a lifetime CAS."""
    boundary(connection)
    _identity(run_id)
    _identity(ocr_candidate_id)
    if (type(page) is not int or not 1<=page<=2000 or type(expected_lifetime) is not int or expected_lifetime<3
            or not isinstance(reason,str) or not 1<=len(reason)<=500 or not callable(getattr(provider,'profile',None))):
        raise ValueError('Current region, expected lifetime and explicit operator retry reason required')
    with connection.transaction():
        selected = _selection(connection,run_id,page,ocr_candidate_id,region_decision_id)
        if selected['mode'] not in ('scan_eligible','mixed_eligible'):
            raise ValueError('Current unresolved scan context required')
    with connection.transaction():
        observations = _observations(connection,ocr_candidate_id)
    if selected['mode']=='mixed_eligible':
        observations={**observations,'excluded_word_orders':selected['excluded_word_orders']}
    plan = regions(observations,after_word=after_word,limit=1)
    if not plan['regions'] or plan['regions'][0]['state']!='planned':
        raise ValueError('Retry requires a bounded planned region')
    region,identity = plan['regions'][0],profile(provider.profile())
    key = digest(canonical([selected['context']['content_digest'],page,region['target'],region['context'],identity['profile_digest']]))
    with connection.transaction():
        if _selection(connection,run_id,page,ocr_candidate_id,region_decision_id)!=selected:
            raise StaleWork('Source/native/verification policy changed during retry grant')
        granted = connection.execute('''UPDATE public.dentro_iaia_native_execution_lease SET state='available',attempts=0,
            operator_retries=operator_retries+1,last_retry_reason=%s
            WHERE cache_key=%s AND state='exhausted' AND lifetime_attempts=%s
            RETURNING lifetime_attempts,operator_retries''',(reason,key,expected_lifetime)).fetchone()
        if granted is None:
            raise StaleWork('Retry grant is stale or this exact region is not exhausted')
    return {'status':'retry_granted','cache_key':key,'lifetime_attempts':granted[0],
            'operator_retries':granted[1],'new_attempt_budget':3,'reason':reason}
