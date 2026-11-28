"""Persist a current issuer identity binding for one source-only handoff proof."""
from dataclasses import asdict, dataclass

from psycopg.types.json import Jsonb

from rebuild.extraction.queue import StaleWork, _identity
from rebuild.core.encoding import canonical, digest
from rebuild.institutions.sync import boundary
from rebuild.publishers.publisher import current_anchor
from rebuild.catalog.handoff_issuer_policy import IssuerPolicy, verify
from rebuild.catalog.handoff_opening_authority import _only, _read_current


@dataclass(frozen=True)
class _IssuerSnapshot:
    directory: str
    institution: str
    homepage: dict
    notice: dict
    transport: dict
    legal_text: str
    bodies: dict
    qualification: dict


@dataclass(frozen=True)
class _CurrentBinding:
    identity: str
    policy: IssuerPolicy
    snapshot: _IssuerSnapshot
    result: dict


def _profile_ref(connection, policy):
    row = connection.execute('''SELECT i.last_snapshot,i.provider,i.native_id,i.evidence,s.source_documents
        FROM public.dentro_iaia_institution i JOIN public.dentro_iaia_institution_snapshot s
        ON s.snapshot_digest=i.last_snapshot WHERE i.institution_id=%s''',(policy.institution_id,)).fetchone()
    snapshot,provider,native,seed,documents = row
    if (provider,native)!=(policy.directory_provider,policy.profile_url):
        raise ValueError('Current institution provider and profile differ')
    locator = seed['locator']
    site_proofs = [proof for proof in locator['proofs'] if proof.get('match')=='equals'
                  and proof.get('expected')==policy.site_href and proof['selector']['tag']=='a'
                  and proof['selector']['attrs'].get('href')==policy.site_href and proof['selector']['value']=='href']
    if locator.get('canonical_link') is not True or len(site_proofs)!=1:
        raise ValueError('Approved C1 canonical profile Site proof is unavailable')
    profile = _only([doc for doc in documents if (doc['source_key'],doc['url'],doc['sha256'])
                    ==(seed['source_key'],policy.profile_url,policy.profile_sha256)],
                    'Exact current C1 profile source is required')
    proof = _only([item for item in seed['classification_evidence']
                  if digest(item['exact_fragment'].encode())==policy.name_proof_sha256],
                  'Exact C1 legal issuer name proof is required')
    legal = _only([doc for doc in documents if (doc['source_key'],doc['sha256'])
                  ==(proof['source_key'],policy.name_source_sha256) and doc['url']!=profile['url']],
                  'Exact independent C1 issuer-name source is required')
    bodies = dict(connection.execute('''SELECT document_digest,raw_body FROM public.dentro_iaia_institution_document
        WHERE document_digest=ANY(%s)''',([profile['sha256'],legal['sha256']],)).fetchall())
    if set(bodies)!={profile['sha256'],legal['sha256']}:
        raise ValueError('Current C1 proof source body is unavailable')
    return snapshot, proof['exact_fragment'], bodies


def _inputs(connection, qualification_id, policy):
    # C1 updates take these same locks exclusively. C85 then takes the day and C route locks.
    connection.execute('SELECT pg_advisory_xact_lock_shared(1313012)')
    connection.execute('SELECT pg_advisory_xact_lock_shared(1313013,hashtext(%s))',(policy.directory_scope_key,))
    directory = current_anchor(connection,policy.anchor())
    snapshot,legal_text,bodies = _profile_ref(connection,policy)
    qualification,notice = _read_current(connection,qualification_id)
    handoff = qualification['evidence']['handoff']
    homepage = handoff['issuer_path'][0]
    row = connection.execute('''SELECT discovery_evidence->'receipt' FROM public.dentro_iaia_listing_page
        WHERE scan_id=%s AND page_number=%s AND source_url=%s AND body_digest=%s''',
                             (handoff['current_receipt']['scan_id'],homepage['page'],homepage['url'],
                              homepage['body_sha256'])).fetchone()
    if not row or not isinstance(row[0],dict) or row[0].get('sha256')!=homepage['body_sha256']:
        raise ValueError('Current exact issuer HTTPS receipt is unavailable')
    return _IssuerSnapshot(directory,snapshot,homepage,notice,row[0],legal_text,bodies,qualification)


def _binding(connection, qualification_id, policy):
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        inputs = _inputs(connection,qualification_id,policy)
    authority_body = bytes(inputs.bodies[policy.name_source_sha256])
    if digest(authority_body)!=policy.name_source_sha256 or inputs.legal_text.encode() not in authority_body:
        raise ValueError('Stored exact issuer-name authority bytes differ')
    evidence = verify(policy,bytes(inputs.bodies[policy.profile_sha256]),inputs.legal_text,
                      inputs.notice['text'],inputs.homepage['url'],inputs.transport)
    return inputs, {'directory_revision':inputs.directory,'institution_snapshot':inputs.institution,'issuer_evidence':{
        **evidence,'profile_sha256':policy.profile_sha256,'name_source_sha256':policy.name_source_sha256,
        'name_proof_sha256':policy.name_proof_sha256,'homepage_body_sha256':inputs.homepage['body_sha256']}}


def _material(qualification_id, policy, result):
    return (qualification_id,policy.institution_id,result['institution_snapshot'],result['directory_revision'],
            asdict(policy),result['issuer_evidence'])


def _prepare_current(connection, binding_id):
    _identity(binding_id)
    with connection.transaction():
        saved = connection.execute('''SELECT qualification_id,policy FROM public.dentro_iaia_handoff_canonical_issuer
            WHERE binding_id=%s''',(binding_id,)).fetchone()
    if not saved:
        raise ValueError('Unknown handoff issuer binding')
    qualification_id, raw_policy = saved
    policy = IssuerPolicy(**raw_policy)
    inputs,result = _binding(connection,qualification_id,policy)
    if digest(canonical(_material(qualification_id,policy,result)))!=binding_id:
        raise StaleWork('Prior issuer binding differs from current source or institution authority')
    return _CurrentBinding(binding_id,policy,inputs,result)


def _recheck_current(connection, binding):
    qualification_id = binding.snapshot.qualification['qualification_id']
    if _inputs(connection,qualification_id,binding.policy)!=binding.snapshot:
        raise StaleWork('Issuer profile or handoff changed during verification')
    material = _material(qualification_id,binding.policy,binding.result)
    _require_saved(connection,binding.identity,material)


def _require_saved(connection, binding_id, material):
    saved = connection.execute('''SELECT qualification_id,institution_id,institution_snapshot,directory_revision,
        policy,evidence FROM public.dentro_iaia_handoff_canonical_issuer WHERE binding_id=%s''',
                               (binding_id,)).fetchone()
    if saved!=material:
        raise ValueError('Saved immutable issuer binding differs')


def record(connection, qualification_id, policy):
    """Verify and retain the issuer identity without approving an opening fact."""
    boundary(connection)
    _identity(qualification_id)
    if type(policy) is not IssuerPolicy:
        raise ValueError('Reviewed issuer policy required')
    inputs,result = _binding(connection,qualification_id,policy)
    material = _material(qualification_id,policy,result)
    binding_id = digest(canonical(material))
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        if _inputs(connection,qualification_id,policy)!=inputs:
            raise StaleWork('Issuer profile or handoff changed during verification')
        connection.execute('''INSERT INTO public.dentro_iaia_handoff_canonical_issuer
            (binding_id,qualification_id,institution_id,institution_snapshot,directory_revision,policy,evidence)
            VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                           (binding_id,*material[:4],*(Jsonb(item) for item in material[4:])))
        _require_saved(connection,binding_id,material)
    return {'binding_id':binding_id,'qualification_id':qualification_id,'institution_id':policy.institution_id,
            **result,'fact_approval':False}


def read(connection, binding_id):
    """Recheck both source authority and current institution proof before returning a binding."""
    boundary(connection)
    binding = _prepare_current(connection,binding_id)
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        _recheck_current(connection,binding)
    return {'binding_id':binding.identity,'qualification_id':binding.snapshot.qualification['qualification_id'],
            'institution_id':binding.policy.institution_id,**binding.result,'fact_approval':False}
