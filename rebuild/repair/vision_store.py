"""Store deterministic gap assessments and non-dispatching pixel intents without a second queue."""
from psycopg.types.json import Jsonb

from rebuild.extraction.queue import _identity,_context,_authorize,StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.native.pixel_vision import CONFIGURATION
from rebuild.repair.verification_store import _policy
from rebuild.repair.verification_binding import profile
from rebuild.repair.vision_assessment import prepare,resolve
from rebuild.repair.vision_policy import RULE_VERSION


def assess_gap(connection,run_id,page,gap):
    """Persist one immutable exact-gap readiness snapshot; this cannot authorize a model dispatch."""
    expected,candidate=prepare(connection,run_id,page,gap)
    with connection.transaction():
        value=resolve(connection,run_id,page,gap,expected,candidate)
    identity=digest(canonical(value))
    with connection.transaction():
        if resolve(connection,run_id,page,gap,expected,candidate)!=value:
            raise StaleWork('Deterministic gap evidence changed before assessment publication')
        inserted=connection.execute('''INSERT INTO public.dentro_iaia_vision_gap_assessment
            (assessment_id,run_id,native_candidate_id,native_policy_revision,verification_policy_revision,page,rule_version,state,gap,assessment)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (identity,run_id,value['native_candidate_id'],value['native_policy_revision'],value['verification_policy_revision'],page,
             RULE_VERSION,value['state'],Jsonb(gap),Jsonb(value))).rowcount
        row=connection.execute('SELECT assessment FROM public.dentro_iaia_vision_gap_assessment WHERE assessment_id=%s',(identity,)).fetchone()
        if row!=(value,):
            raise ValueError('Immutable deterministic assessment conflicts')
    return {'assessment_id':identity,'new_assessment':inserted,**value}


def _assessment(connection,identity):
    _identity(identity)
    row=connection.execute('SELECT assessment FROM public.dentro_iaia_vision_gap_assessment WHERE assessment_id=%s',(identity,)).fetchone()
    if row is None or digest(canonical(row[0]))!=identity or row[0]['rule_version']!=RULE_VERSION:
        raise ValueError('Unknown or conflicting immutable gap assessment')
    value=row[0]
    expected,candidate=prepare(connection,value['run_id'],value['page'],value['gap'])
    return value,expected,candidate


def _fresh(connection,value,expected,candidate):
    current=resolve(connection,value['run_id'],value['page'],value['gap'],expected,candidate)
    if canonical(current)!=canonical(value):
        raise StaleWork('Stored assessment has newer or withdrawn deterministic evidence')


def read_assessment(connection,assessment_id):
    """Read current cited readiness with no PDF rendering, model call or dispatch permission."""
    boundary(connection)
    value,expected,candidate=_assessment(connection,assessment_id)
    with connection.transaction():
        _fresh(connection,value,expected,candidate)
    return {'assessment_id':assessment_id,**value,'read_time_evidence':True,'write_capability':False}


def _input(assessment_id,value,worker_profile):
    geometry=value['geometry']
    return {'assessment_id':assessment_id,'document_sha256':value['source_context']['content_digest'],'page':value['page'],
            'native_candidate_id':value['native_candidate_id'],'ocr_candidate_id':value.get('ocr_candidate_id'),
            'word_orders':value['word_orders'],'target':geometry['target'],'context':geometry['context'],
            'profile_digest':worker_profile['profile_digest'],'dispatch_authorized':False,
            'profile_qualification':'configured_identity_only','fact_approval':False}


def request_pixel(connection,assessment_id,*,provider):
    """Persist exact pixel-only input metadata; configured profile identity is not runtime admission."""
    boundary(connection)
    if not callable(getattr(provider,'profile',None)):
        raise ValueError('Trusted configured profile boundary required')
    value,expected,candidate=_assessment(connection,assessment_id)
    with connection.transaction():
        _fresh(connection,value,expected,candidate)
    if value['state']!='literal_unresolved':
        return {'status':value['state'],'assessment_id':assessment_id,'intent_id':None,'dispatch_authorized':False}
    worker_profile=profile(provider.profile())
    if worker_profile['renderer']['configuration']!=CONFIGURATION:
        raise ValueError('Existing bounded pixel renderer configuration required')
    source=_input(assessment_id,value,worker_profile)
    physical=digest(canonical([source['document_sha256'],source['page'],source['target'],source['context'],worker_profile['profile_digest']]))
    identity=digest(canonical({'profile':worker_profile,'input':source}))
    with connection.transaction():
        _fresh(connection,value,expected,candidate)
        inserted=connection.execute('''INSERT INTO public.dentro_iaia_vision_pixel_intent
            (intent_id,assessment_id,physical_key,profile_digest,profile,input) VALUES (%s,%s,%s,%s,%s,%s)
            ON CONFLICT DO NOTHING''',(identity,assessment_id,physical,worker_profile['profile_digest'],Jsonb(worker_profile),Jsonb(source))).rowcount
        row=connection.execute('SELECT profile,input,physical_key FROM public.dentro_iaia_vision_pixel_intent WHERE intent_id=%s',(identity,)).fetchone()
        if row!=(worker_profile,source,physical):
            raise ValueError('Immutable pixel intent conflicts')
    return {'status':'awaiting_admission','intent_id':identity,'assessment_id':assessment_id,'physical_key':physical,
            'new_intent':inserted,'input':source,'dispatch_authorized':False,'profile_qualification':'configured_identity_only'}


def _prepared_pixel(connection,intent_id):
    boundary(connection)
    _identity(intent_id)
    row=connection.execute('SELECT assessment_id,physical_key,profile_digest,profile,input FROM public.dentro_iaia_vision_pixel_intent WHERE intent_id=%s',(intent_id,)).fetchone()
    if row is None or digest(canonical({'profile':row[3],'input':row[4]}))!=intent_id:
        raise ValueError('Unknown or conflicting immutable pixel input')
    worker_profile=profile(row[3])
    value,expected,candidate=_assessment(connection,row[0])
    physical=digest(canonical([row[4]['document_sha256'],row[4]['page'],row[4]['target'],row[4]['context'],row[2]]))
    if (value['state']!='literal_unresolved' or canonical(_input(row[0],value,worker_profile))!=canonical(row[4])
            or row[2]!=worker_profile['profile_digest'] or row[1]!=physical):
        raise ValueError('Pixel intent differs from its exact assessment/profile/crop identity')
    intent={'status':'awaiting_admission','intent_id':intent_id,'assessment_id':row[0],'physical_key':physical,
            'profile':worker_profile,'input':row[4],'dispatch_authorized':False,'profile_qualification':'configured_identity_only',
            'read_time_evidence':True,'write_capability':False}
    return intent,(value,expected,candidate)


def read_pixel(connection,intent_id):
    """Resume/read a stored request by identity without reconstructing a crop or contacting a provider."""
    intent,assessment=_prepared_pixel(connection,intent_id)
    with connection.transaction():
        _fresh(connection,*assessment)
    return intent


def pending_pixels(connection,run_id,profile_digest,*,after='0'*64,limit=20):
    """Discover bounded current source/policy metadata; resume must refresh deterministic readiness."""
    boundary(connection)
    for identity in (run_id,profile_digest,after):
        _identity(identity)
    if type(limit) is not int or not 1<=limit<=64:
        raise ValueError('Bounded assessment cursor required')
    with connection.transaction():
        context=_context(connection,run_id)
        _authorize(connection,context)
        revision=_policy(connection)
        rows=connection.execute('''SELECT a.assessment_id,a.page,a.gap,i.intent_id FROM public.dentro_iaia_vision_gap_assessment a
            LEFT JOIN public.dentro_iaia_vision_pixel_intent i ON i.assessment_id=a.assessment_id AND i.profile_digest=%s
            WHERE a.run_id=%s AND a.native_policy_revision=%s AND a.verification_policy_revision=%s
              AND a.state='literal_unresolved' AND a.assessment_id>%s ORDER BY a.assessment_id LIMIT %s''',
            (profile_digest,run_id,context['policy_revision'],revision,after,limit+1)).fetchall()
    return {'requests':[{'assessment_id':r[0],'page':r[1],'gap':r[2],'intent_id':r[3]} for r in rows[:limit]],
            'next_cursor':rows[limit-1][0] if len(rows)>limit else None,'limit':limit,
            'scope':'discovery_metadata_only','readiness_requires_refresh':True,'dispatch_authorized':False,'write_capability':False}
