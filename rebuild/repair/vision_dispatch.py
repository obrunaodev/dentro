"""Dispatch one current deterministic gap through the owned pixel admission gateway."""
import time
from uuid import uuid4

from rebuild.evidence.storage import StorageError
from rebuild.evidence.store import read_body
from rebuild.extraction.queue import LeaseLost,StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.native.adapter import NativeExtractionError
from rebuild.repair import vision_execution as execution
from rebuild.repair.verification_binding import payload,profile,retained
from rebuild.repair.verification_store import _retain
from rebuild.repair.vision_gateway import AdmissionWait,GuardedPixelVisionProvider,unavailable
from rebuild.repair.vision_store import _fresh,_prepared_pixel


def _result(intent,state):
    return {**state,'intent_id':intent['intent_id'],'physical_key':intent['physical_key'],
            'page_approval':False,'fact_approval':False}


def _cached(connection,intent,assessment,state):
    source=intent['input']
    row=connection.execute('''SELECT profile,candidate FROM public.dentro_iaia_pixel_verification_candidate
        WHERE candidate_id=%s''',(state['candidate_id'],)).fetchone()
    if (row is None or canonical(row[0])!=canonical(intent['profile'])
            or digest(canonical({'profile':row[0],'candidate':row[1]}))!=state['candidate_id']):
        raise ValueError('Stored dispatch candidate identity differs')
    retained(row[1],{'content_digest':source['document_sha256'],'page':source['page']},
             source,intent['profile'],assessment[1]['dimensions'])


def _wait(connection,intent,assessment,token,wait,counters):
    with connection.transaction():
        _fresh(connection,*assessment)
        due=execution.defer(connection,intent,token,wait.outcome,wait.receipt,wait.seconds)
    return _result(intent,{**counters,'status':wait.outcome,'admission':wait.receipt,'retry_at':due})


def _outcome(artifact):
    if artifact['state']=='unavailable':
        return 'unknown'
    if artifact['state']=='transcribed':
        return 'transcribed'
    codes={issue['code'] for issue in artifact['issues']}
    if 'provider_refused' in codes:
        return 'refused'
    return 'unreadable' if 'target_unreadable' in codes else 'invalid_response'


def _publish(connection,intent,assessment,token,reply,counters):
    source=intent['input']
    selected=assessment[1]
    worker_profile=intent['profile']
    artifact=payload(reply,{'content_digest':source['document_sha256'],'page':source['page']},
                     source,worker_profile,selected['dimensions'])
    encoded=canonical(artifact).decode()
    identity=digest(canonical({'profile':worker_profile,'candidate':artifact}))
    outcome=_outcome(artifact)
    with connection.transaction():
        _fresh(connection,*assessment)
        inserted=_retain(connection,selected,source['page'],worker_profile,artifact,identity,encoded)
        execution.record(connection,intent['physical_key'],token,outcome,identity)
    return _result(intent,{**counters,'status':'response_recorded','outcome':outcome,'candidate_id':identity,
                           'new_candidate':inserted,'dispatch_intent_id':intent['intent_id'],'dispatch_token':str(token)})


def _dispatch(connection,storage,provider,intent,assessment,token,counters):
    source=intent['input']
    try:
        raw=read_body(connection,storage,source['document_sha256'])
        pixels=provider.prepare(raw,source['page'],tuple(source['target']),tuple(source['context']))
    except (OSError,StorageError,NativeExtractionError):
        return _wait(connection,intent,assessment,token,unavailable('pixel_source_or_render_unavailable'),counters)
    if any(pixels.binding[field]!=source[field] for field in ('document_sha256','page','profile_digest')):
        raise StaleWork('Rendered request differs from its exact source and profile')
    admission=provider.admit(intent,token,pixels)
    if isinstance(admission,AdmissionWait):
        return _wait(connection,intent,assessment,token,admission,counters)
    with connection.transaction():
        _fresh(connection,*assessment)
        if time.monotonic()>=min(admission.expires_at,pixels.deadline):
            expired=unavailable('admission_permit_expired')
            due=execution.defer(connection,intent,token,expired.outcome,expired.receipt,expired.seconds)
            return _result(intent,{**counters,'status':expired.outcome,'admission':expired.receipt,'retry_at':due})
        counters=execution.charge(connection,intent,token,admission.receipt)
    reply=provider.dispatch(pixels,admission)
    return _publish(connection,intent,assessment,token,reply,counters)


def _worker_intent(connection,intent_id,provider):
    if type(provider) is not GuardedPixelVisionProvider:
        raise ValueError('Trusted permit-consuming pixel worker required')
    intent,assessment=_prepared_pixel(connection,intent_id)
    if canonical(profile(provider.profile()))!=canonical(intent['profile']):
        raise StaleWork('Worker profile differs from the current exact pixel intent')
    return intent,assessment


def work(connection,storage,intent_id,*,provider):
    """Claim at most one persisted current pixel intent through the configured admission gateway."""
    intent,assessment=_worker_intent(connection,intent_id,provider)
    token=uuid4()
    with connection.transaction():
        _fresh(connection,*assessment)
        state=execution.reserve(connection,intent['physical_key'],token)
        if state['status']=='cached':
            _cached(connection,intent,assessment,state)
    if state['status']!='reserved':
        return _result(intent,state)
    try:
        return _dispatch(connection,storage,provider,intent,assessment,token,state)
    except (StaleWork,LeaseLost):
        with connection.transaction():
            execution.abandon(connection,intent['physical_key'],token)
        raise


def retry(connection,intent_id,*,provider,expected_lifetime,reason):
    """Grant a fresh bounded budget for the exact exhausted intent with an audited lifetime guard."""
    if (type(expected_lifetime) is not int or expected_lifetime<3
            or not isinstance(reason,str) or not 1<=len(reason)<=500 or '\0' in reason):
        raise ValueError('Current expected lifetime and explicit operator retry reason required')
    intent,assessment=_worker_intent(connection,intent_id,provider)
    with connection.transaction():
        _fresh(connection,*assessment)
        granted=execution.grant_retry(connection,intent['physical_key'],expected_lifetime,reason)
        if granted is None:
            raise StaleWork('Retry grant is stale or this exact pixel intent is not exhausted')
    return _result(intent,{'status':'retry_granted','lifetime_attempts':granted[0],
                           'operator_retries':granted[1],'new_attempt_budget':3,'reason':reason})
