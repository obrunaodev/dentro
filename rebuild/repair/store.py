"""Cache one layout candidate and qualify its cells against exact current native evidence."""
import importlib.metadata
from pathlib import Path
import re
import uuid

from psycopg.types.json import Jsonb

from rebuild.evidence.store import read_body
from rebuild.extraction import execution
from rebuild.extraction.queue import _authorize,_context,_identity,LeaseLost,StaleWork
from rebuild.institutions.source import canonical,digest
from rebuild.listings.store import boundary
from rebuild.native.layout import layout_page,CONFIGURATION

RULE_VERSION = 2


def _context_page(connection,run_id,page):
    context = _context(connection,run_id)
    _authorize(connection,context)
    row = connection.execute('''SELECT c.candidate_id FROM public.dentro_iaia_native_page_work w
        JOIN public.dentro_iaia_native_decision d ON d.decision_id=w.decision_id
        JOIN public.dentro_iaia_native_candidate c ON c.candidate_id=d.candidate_id
        WHERE w.run_id=%s AND w.page=%s AND w.state='done' AND d.policy_revision=%s
          AND d.decision->>'state'='native_evidence' ''',(run_id,page,context['policy_revision'])).fetchone()
    if row is None:
        raise ValueError('Current native word evidence required for this page')
    return context,row[0]


def _configuration(context,page,manifest):
    if type(manifest) is not list or not 1<=len(manifest)<=16:
        raise ValueError('Bounded operator model manifest required')
    for record in manifest:
        if (type(record) is not dict or set(record)!={'path','sha256','bytes'} or not isinstance(record['path'],str)
                or not isinstance(record['sha256'],str) or not re.fullmatch(r'[a-f0-9]{64}',record['sha256'])
                or type(record['bytes']) is not int or record['bytes']<1):
            raise ValueError('Invalid model manifest identity')
    models = digest(canonical(sorted(manifest,key=lambda item:item['path'])))
    version = importlib.metadata.version('docling')
    configuration = digest(canonical(CONFIGURATION))
    key = digest(canonical([context['content_digest'],page,'full-page','docling-layout',version,models,configuration]))
    return key,version,models,configuration


def _cached(connection,key):
    row = connection.execute('SELECT candidate_id,candidate FROM public.dentro_iaia_layout_candidate WHERE cache_key=%s',(key,)).fetchone()
    return row


def _commit(connection,run_id,page,expected,native_id,key,identity,encoded,version,models,configuration,proof,token):
    decision_id = digest(canonical([native_id,identity,expected['policy_revision'],RULE_VERSION]))
    proof_bytes = canonical(proof)
    if len(proof_bytes)>8*1024*1024:
        raise ValueError('Cell qualification proof exceeds bound')
    with connection.transaction():
        current,current_native = _context_page(connection,run_id,page)
        if current!=expected or current_native!=native_id:
            raise StaleWork('Current native/source policy changed during layout qualification')
        existing = connection.execute('SELECT candidate_id FROM public.dentro_iaia_layout_candidate WHERE cache_key=%s',(key,)).fetchone()
        if existing is not None and existing!=(identity,):
            raise ValueError('Layout cache identity conflicts')
        if existing is None and not execution.valid(connection,key,token):
            raise LeaseLost('Layout execution lease expired or rotated')
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_layout_candidate
            (cache_key,candidate_id,content_digest,page,method_version,models_digest,configuration_digest,candidate)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
            (key,identity,expected['content_digest'],page,version,models,configuration,encoded)).rowcount
        decided = connection.execute('''INSERT INTO public.dentro_iaia_layout_qualification
            (decision_id,native_candidate_id,layout_candidate_id,native_policy_revision,rule_version,proof)
            VALUES (%s,%s,%s,%s,%s,%s::jsonb) ON CONFLICT DO NOTHING''',
            (decision_id,native_id,identity,expected['policy_revision'],RULE_VERSION,proof_bytes.decode('utf-8'))).rowcount
        row = connection.execute('SELECT proof FROM public.dentro_iaia_layout_qualification WHERE decision_id=%s',(decision_id,)).fetchone()
        if row!=(proof,):
            raise ValueError('Immutable layout qualification conflicts')
        if existing is None and not execution.complete(connection,key,token):
            raise LeaseLost('Layout execution expired before commit')
    return {'status':'qualified','decision_id':decision_id,'layout_candidate_id':identity,
            'native_candidate_id':native_id,'new_candidate':inserted,'new_decision':decided,'proof':proof,
            'run_id':run_id,'page':page,'native_policy_revision':expected['policy_revision'],'rule_version':RULE_VERSION,
            'scan_id':expected['scan_id'],'route_generation':expected['route_generation']}


def qualify(connection,storage,run_id,page,*,models_root,models_manifest,converter=layout_page):
    """Qualify one explicit digital page, retaining native evidence and every pending cell."""
    from rebuild.native.cells import prove_cells
    boundary(connection)
    _identity(run_id)
    if type(page) is not int or not 1<=page<=2000 or not isinstance(models_root,Path) or not callable(converter):
        raise ValueError('Bounded page, offline model directory and layout I/O required')
    token = uuid.uuid4()
    with connection.transaction():
        context,native_id = _context_page(connection,run_id,page)
        key,version,models,configuration = _configuration(context,page,models_manifest)
        exists = connection.execute('SELECT candidate_id FROM public.dentro_iaia_layout_candidate WHERE cache_key=%s',(key,)).fetchone()
        if exists is None:
            state,_ = execution.acquire(connection,key,token,240)
            if state in ('busy','exhausted'):
                return {'status':state,'run_id':run_id,'page':page}
    try:
        with connection.transaction():
            native = connection.execute('SELECT candidate FROM public.dentro_iaia_native_candidate WHERE candidate_id=%s',(native_id,)).fetchone()[0]
            cached = _cached(connection,key)
        if digest(canonical(native))!=native_id:
            raise ValueError('Immutable native candidate digest differs')
        if cached is not None and digest(canonical(cached[1]))!=cached[0]:
            raise ValueError('Immutable layout candidate digest differs')
        candidate = cached[1] if cached is not None else converter(read_body(connection,storage,context['content_digest']),page,
            models_root=models_root,models_manifest=models_manifest)
        if (candidate['method']!={'name':'docling-layout','version':version}
                or candidate['models_manifest_sha256']!=models or candidate['configuration']!=CONFIGURATION):
            raise ValueError('Layout candidate differs from operator model/configuration identity')
        proof = prove_cells(native,candidate)
        encoded = canonical(candidate)
        if proof['native_candidate_sha256']!=native_id or proof['layout_candidate_sha256']!=digest(encoded):
            raise ValueError('Cell proof differs from exact native/layout candidates')
        if len(encoded)>16*1024*1024:
            raise ValueError('Layout candidate exceeds bound')
        return _commit(connection,run_id,page,context,native_id,key,digest(encoded),encoded.decode('utf-8'),
                       version,models,configuration,proof,token)
    except (OSError,ValueError) as error:
        with connection.transaction():
            execution.fail(connection,key,token,{'code':type(error).__name__,'reason':str(error)[:500],
                                                'next_step':'layout_review','run_id':run_id,'page':page})
        raise
