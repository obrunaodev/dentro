"""Recover bounded scan observations without promoting OCR-only words to verified text."""
import math
import re
import uuid

from psycopg.types.json import Jsonb

from rebuild.evidence.store import read_body
from rebuild.evidence.storage import StorageError
from rebuild.extraction import execution
from rebuild.extraction.queue import _authorize,_context,_identity,LeaseLost,StaleWork
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.native.ocr import ocr_page,CONFIGURATION
from rebuild.repair.scan_policy import decide,RULE_VERSION


def _page(connection,run_id,page):
    context = _context(connection,run_id)
    _authorize(connection,context)
    row = connection.execute('''SELECT c.candidate_id,d.decision->>'state',jsonb_array_length(c.candidate->'words'),
        c.candidate->'issues',c.candidate->'width',c.candidate->'height'
        FROM public.dentro_iaia_native_page_work w JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
        JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id
        WHERE w.run_id=%s AND w.page=%s AND w.state='done' AND d.policy_revision=%s''',(run_id,page,context['policy_revision'])).fetchone()
    if row is None:
        return context,None,'native_checkpoint_required',None
    if row[1]=='native_evidence':
        return context,row[0],'native_bypass',row[4:]
    empty = row[2]==0 and any(type(issue) is dict and issue.get('code')=='native_text_empty' for issue in row[3])
    return context,row[0],'scan_eligible' if empty else 'held_native_review',row[4:]


def _crop(value,dimensions):
    if value is None:
        return 'full-page'
    if (type(value) is not tuple or len(value)!=4
            or any(type(n) not in (int,float) or not math.isfinite(n) for n in value)
            or not 0<=value[0]<value[2]<=dimensions[0] or not 0<=value[1]<value[3]<=dimensions[1]):
        raise ValueError('Bounded page-local PDF-point crop required')
    if value==(0,0,*dimensions):
        return 'full-page'
    return [float(n) for n in value]


def _reference(connection,key):
    return connection.execute('''SELECT candidate_id,runtime_digest FROM public.dentro_iaia_ocr_candidate
        WHERE candidate_id=coalesce((SELECT candidate_id FROM public.dentro_iaia_ocr_request_alias WHERE cache_key=%s),
            (SELECT candidate_id FROM public.dentro_iaia_ocr_candidate WHERE cache_key=%s))''',(key,key)).fetchone()


def _cached(connection,key):
    reference = _reference(connection,key)
    if reference is None:
        return None
    return connection.execute('''SELECT candidate_id,cache_key,runtime_digest,runtime_identity,candidate
        FROM public.dentro_iaia_ocr_candidate WHERE candidate_id=%s''',(reference[0],)).fetchone()


def _matching_payload(connection,context,page,runtime_digest,runtime,encoded,identity):
    return connection.execute('''SELECT candidate_id,cache_key,runtime_digest,runtime_identity,candidate
        FROM public.dentro_iaia_ocr_candidate WHERE content_digest=%s AND page=%s AND runtime_digest=%s
          AND runtime_identity=%s AND candidate=%s::jsonb
        ORDER BY (candidate_id=%s) DESC,candidate_id LIMIT 1''',
        (context['content_digest'],page,runtime_digest,Jsonb(runtime),encoded,identity)).fetchone()


def _verified_payload(row,runtime,runtime_digest):
    identity,stored_key,stored_runtime,profile,candidate = row
    canonical_id = digest(canonical({'runtime':profile,'candidate':candidate}))
    historical_id = digest(canonical({'cache_key':stored_key,'runtime':profile,'candidate':candidate}))
    if stored_runtime!=runtime_digest or profile!=runtime or identity not in (canonical_id,historical_id):
        raise ValueError('Stored OCR runtime/candidate digest differs')
    return identity,candidate


def _alias(connection,key,identity,region,runtime_digest):
    inserted = connection.execute('''INSERT INTO public.dentro_iaia_ocr_request_alias
        (cache_key,candidate_id,requested_crop,runtime_digest) VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
        (key,identity,Jsonb(region),runtime_digest)).rowcount
    row = connection.execute('''SELECT candidate_id,requested_crop,runtime_digest
        FROM public.dentro_iaia_ocr_request_alias WHERE cache_key=%s''',(key,)).fetchone()
    if row!=(identity,region,runtime_digest):
        raise ValueError('Immutable OCR request alias conflicts')
    return inserted


def _runtime(inspector):
    identity = inspector()
    keys = {'tool_versions','configuration','selected_languages','available_languages','traineddata','traineddata_manifest_sha256'}
    if type(identity) is not dict or set(identity)!=keys or len(canonical(identity))>32768:
        raise ValueError('Inspected OCR tools, language set and traineddata identity required')
    selected,available,data = identity['selected_languages'],identity['available_languages'],identity['traineddata']
    if (identity['configuration']!=CONFIGURATION or selected!=CONFIGURATION['languages'].split('+')
            or type(available) is not list or any(not isinstance(value,str) for value in available)
            or available!=sorted(set(available)) or any(value not in available for value in selected)
            or type(data) is not list or len(data)!=len(selected)):
        raise ValueError('OCR language/configuration identity differs')
    for language,record in zip(selected,data):
        if (type(record) is not dict or set(record)!={'language','bytes','sha256'} or record['language']!=language
                or type(record['bytes']) is not int or not 0<record['bytes']<=128*1024*1024
                or not isinstance(record['sha256'],str) or not re.fullmatch(r'[a-f0-9]{64}',record['sha256'])):
            raise ValueError('Verified selected OCR traineddata identity required')
    versions = identity['tool_versions']
    if (type(versions) is not dict or set(versions)!={'pdfinfo','pdftoppm','tesseract','pillow'}
            or any(not isinstance(value,str) or not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+',value) for value in versions.values())
            or digest(canonical(data))!=identity['traineddata_manifest_sha256']):
        raise ValueError('OCR tool/traineddata fingerprint differs')
    return identity


def _commit(connection,run_id,page,expected,native_id,dimensions,key,region,runtime,runtime_digest,candidate,identity,encoded,decision,token):
    decision_id = digest(canonical([native_id,identity,expected['policy_revision'],RULE_VERSION]))
    decision_bytes = canonical(decision)
    if len(decision_bytes)>8*1024*1024:
        raise ValueError('OCR observation decision exceeds bound')
    with connection.transaction():
        current,current_native,mode,current_dimensions = _page(connection,run_id,page)
        if current!=expected or current_native!=native_id or current_dimensions!=dimensions or mode!='scan_eligible':
            raise StaleWork('Native/source policy changed during scan recovery')
        existing = _reference(connection,key)
        if existing is not None and existing!=(identity,runtime_digest):
            raise ValueError('Immutable OCR runtime/candidate identity conflicts')
        if existing is None and not execution.valid(connection,key,token):
            raise LeaseLost('OCR execution lease expired or rotated')
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_ocr_candidate
            (cache_key,candidate_id,content_digest,page,requested_crop,runtime_digest,runtime_identity,candidate)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
            (key,identity,expected['content_digest'],page,Jsonb(region),runtime_digest,Jsonb(runtime),encoded)).rowcount
        body = connection.execute('''SELECT content_digest,page,runtime_digest FROM public.dentro_iaia_ocr_candidate
            WHERE candidate_id=%s''',(identity,)).fetchone()
        if body!=(expected['content_digest'],page,runtime_digest):
            raise ValueError('Immutable OCR content identity conflicts')
        aliased = _alias(connection,key,identity,region,runtime_digest)
        decided = connection.execute('''INSERT INTO public.dentro_iaia_ocr_observation_decision
            (decision_id,native_candidate_id,ocr_candidate_id,native_policy_revision,rule_version,decision)
            VALUES (%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
            (decision_id,native_id,identity,expected['policy_revision'],RULE_VERSION,decision_bytes.decode('utf-8'))).rowcount
        row = connection.execute('SELECT decision FROM public.dentro_iaia_ocr_observation_decision WHERE decision_id=%s',(decision_id,)).fetchone()
        if row!=(decision,):
            raise ValueError('Immutable OCR observation decision conflicts')
        if existing is None and not execution.complete(connection,key,token):
            raise LeaseLost('OCR execution expired before observation commit')
    return {'status':'observations_pending','candidate_id':identity,'decision_id':decision_id,
            'native_candidate_id':native_id,'new_candidate':inserted,'new_decision':decided,
            'cache_key':key,'requested_region':region,'new_alias':aliased,
            'word_count':len(candidate['words']),'literal_verified':False,'fact_approval':False,
            'native_policy_revision':expected['policy_revision'],'rule_version':RULE_VERSION,'decision':decision}


def recover(connection,storage,run_id,page,*,crop=None,ocr=ocr_page,inspector=None):
    """Cache OCR observations only for empty-native pages/crops; accepted native bypasses all OCR."""
    boundary(connection)
    _identity(run_id)
    if type(page) is not int or not 1<=page<=2000 or not callable(ocr) or inspector is not None and not callable(inspector):
        raise ValueError('Bounded native page and OCR I/O boundary required')
    with connection.transaction():
        context,native_id,mode,dimensions = _page(connection,run_id,page)
    if mode!='scan_eligible':
        return {'status':mode,'native_candidate_id':native_id,'run_id':run_id,'page':page,'new_candidate':0,'new_decision':0}
    region = _crop(crop,dimensions)
    # An explicit full-page rectangle is the same execution, not a second cache
    # alias for an identical candidate. The adapter uses canonical page bounds.
    crop = None if region=='full-page' else crop
    if inspector is None:
        from rebuild.native.ocr import inspect_ocr
        inspector = inspect_ocr
    runtime = _runtime(inspector)
    runtime_bytes = canonical(runtime)
    runtime_digest = digest(runtime_bytes)
    key = digest(canonical([context['content_digest'],page,region,'tesseract-tsv',runtime_digest]))
    token = uuid.uuid4()
    with connection.transaction():
        current,current_native,current_mode,_ = _page(connection,run_id,page)
        if current!=context or current_native!=native_id or current_mode!='scan_eligible':
            raise StaleWork('Native/source policy changed before OCR claim')
        exists = _reference(connection,key)
        if exists is None:
            state,_ = execution.acquire(connection,key,token,90)
            if state in ('busy','exhausted'):
                return {'status':state,'run_id':run_id,'page':page}
    try:
        with connection.transaction():
            cached = _cached(connection,key)
        if cached is not None:
            identity,candidate = _verified_payload(cached,runtime,runtime_digest)
        else:
            candidate = ocr(read_body(connection,storage,context['content_digest']),page,crop)
            # Request aliases retain exact regions separately from deduplicated payloads.
            identity = digest(canonical({'runtime':runtime,'candidate':candidate}))
        decision = decide(candidate,context,page,crop,runtime,native_dimensions=dimensions)
        encoded = canonical(candidate)
        if cached is None:
            with connection.transaction():
                matching = _matching_payload(connection,context,page,runtime_digest,runtime,encoded.decode('utf-8'),identity)
            if matching is not None:
                identity,candidate = _verified_payload(matching,runtime,runtime_digest)
                decision = decide(candidate,context,page,crop,runtime,native_dimensions=dimensions)
                encoded = canonical(candidate)
        return _commit(connection,run_id,page,context,native_id,dimensions,key,region,runtime,runtime_digest,candidate,identity,
                       encoded.decode('utf-8'),decision,token)
    except (OSError,ValueError,StorageError) as error:
        with connection.transaction():
            execution.fail(connection,key,token,{'code':type(error).__name__,'reason':str(error)[:500],
                                                'next_step':'ocr_observation_review','run_id':run_id,'page':page})
        raise
