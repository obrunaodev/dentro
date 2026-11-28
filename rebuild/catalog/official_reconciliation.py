"""Enqueue an immutable authority withdrawal of the latest locally committed official reference."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.institutions.sync import boundary
from rebuild.catalog import official_hold_wire
from rebuild.catalog.act_scope import _load
from rebuild.catalog.official_holds import _read
from rebuild.catalog.official_catalog_wire import validate_envelope
from rebuild.catalog.official_projection import _locator
from rebuild.catalog.official_publisher import _lane
from rebuild.delivery.contract import UUID, check, digest


def _reference(connection, contest, sequence, revision):
    row = connection.execute('''SELECT message_id,envelope,envelope_digest,opening_proof_id,role_proof_id,
        run_id,scan_id,origin_id,qualification_id,receipt_binding
        FROM public.dentro_iaia_official_outbox WHERE contest_id=%s AND sequence=%s AND revision=%s''',
        (contest,sequence,revision)).fetchone()
    if row is None:
        raise ValueError('Missing authoritative reference at the locked contest head')
    message_id,envelope,checksum,opening,role,run_id,scan_id,origin,qualification,receipt = row
    validate_envelope(envelope)
    reference = envelope['payload']
    if (digest(envelope) != checksum or envelope['sequence'] != sequence or envelope['message_id'] != str(message_id)
            or reference['variant'] != 'reference' or (reference['contest_id'],reference['revision']) != (contest,revision)
            or (reference['opening']['proof']['review_proof_id'],reference['offering']['proof']['review_proof_id']) != (opening,role)
            or tuple(reference['source'][key] for key in ('origin_id','qualification_id','receipt_binding'))
            != (origin,qualification,receipt)):
        raise ValueError('Stored authoritative reference differs from its immutable dependencies')
    return reference,run_id,scan_id,envelope['schema_version']


def _review_citation(connection, reference, run_id, proof_id):
    for old in (reference['opening']['proof'],reference['offering']['proof']):
        if old['review_proof_id']==proof_id:
            _,proof,_,_,_,revoked = _load(connection,proof_id)
            source = proof['source']
            if (revoked is not None and source['run_id']==run_id
                    and all(source[field]==reference['source'][field] for field in ('origin_id','receipt_binding','document_digest'))
                    and _locator(proof_id,proof['fragments'])==old):
                return old
    raise ValueError('Captured review cause lacks its exact withdrawn authority')


def _route_citation(connection, reference, scan_id, kind, dependency):
    source,listing,generation = (dependency[key] for key in ('source_key','listing_key','route_generation'))
    row = connection.execute('''SELECT r.generation,r.history->(%s::integer-1),r.history->%s::integer,s.inputs
        FROM public.dentro_iaia_listing_route r JOIN public.dentro_iaia_listing_scan s USING (source_key,listing_key)
        WHERE (r.source_key,r.listing_key)=(%s,%s) AND s.scan_id=%s AND s.route_generation=%s''',
        (generation,generation,source,listing,scan_id,generation)).fetchone()
    if row is None:
        raise ValueError('Captured route cause lacks its exact old scan and route')
    current,old,change,scan = row
    expected_actions = ('revoke',) if kind=='route_revoked' else ('activate','activate_direct')
    if (current <= generation or type(old) is not dict or type(change) is not dict
            or old.get('generation') != generation or old.get('action') not in ('register','activate','activate_direct')
            or change.get('generation') != generation+1 or change.get('action') not in expected_actions
            or type(old.get('inputs')) is not dict
            or (kind=='route_replaced' and type(change.get('inputs')) is not dict)):
        raise ValueError('Captured route cause lacks its exact old active generation transition')
    ignored = {'revision','observation'}
    if ({key:value for key,value in old['inputs'].items() if key not in ignored}
            != {key:value for key,value in scan.items() if key not in ignored}
            or scan.get('direct',{}).get('qualification_id') != reference['source']['qualification_id']):
        raise ValueError('Captured route history differs from the exact reference acquisition')
    return reference['opening']['proof']


def _citation(connection, context, kind, dependency):
    reference,run_id,scan_id,_ = context
    if kind=='review_withdrawn':
        return _review_citation(connection,reference,run_id,dependency['review_proof_id'])
    return _route_citation(connection,reference,scan_id,kind,dependency)


def _saved(connection, context, state):
    row = connection.execute('''SELECT w.message_id,w.envelope,w.envelope_digest,c.kind,
            c.review_proof_id,c.source_key,c.listing_key,c.route_generation
        FROM public.dentro_iaia_official_withdrawal w JOIN public.dentro_iaia_official_hold c USING (cause_id)
        WHERE w.sequence=%s AND w.reference_sequence=%s''',(state['sequence'],state['reference_sequence'])).fetchone()
    if row is None:
        raise ValueError('Missing immutable authority withdrawal')
    message_id,envelope,checksum,kind,proof,source,listing,generation = row
    official_hold_wire.validate_envelope(envelope)
    payload = official_hold_wire.validate_reference_binding(envelope['payload'],context[0],reference_schema=context[3])
    dependency = {'review_proof_id':proof} if proof is not None else {
        'source_key':source,'listing_key':listing,'route_generation':generation}
    if (digest(envelope) != checksum or envelope['sequence'] != state['sequence'] or envelope['message_id'] != str(message_id)
            or payload['cause']['kind'] != kind or payload['proof'] != _citation(connection,context,kind,dependency)):
        raise ValueError('Stored authority withdrawal differs from its immutable cause')
    return envelope


def _enqueue(connection, state, sequence, context):
    reference = context[0]
    cause = state['causes'][0]
    proof = _citation(connection,context,cause['kind'],cause['dependency'])
    payload = {key:reference[key] for key in ('contest_id','effective_scope','source','source_checked_at')}
    payload.update(variant='withdrawal',revision=reference['revision']+1,reason='authority_hold',proof=proof,
                   cause={'kind':cause['kind'],'reference_revision':reference['revision'],
                          'reference_payload_digest':digest(reference)})
    envelope = {'schema_version':official_hold_wire.VERSION,'message_id':str(uuid4()),'kind':'catalog_revision',
                'subject':'iaia-transfer','audience':'vps-transfer','stream':'iaia-events','sequence':sequence,
                'payload_digest':digest(payload),'payload':payload}
    official_hold_wire.validate_envelope(envelope)
    official_hold_wire.validate_reference_binding(payload,reference,reference_schema=context[3])
    connection.execute('''INSERT INTO public.dentro_iaia_official_withdrawal
        (sequence,message_id,reference_sequence,cause_id,envelope,envelope_digest)
        VALUES (%s,%s,%s,%s,%s,%s)''',
        (sequence,envelope['message_id'],state['sequence'],cause['cause_id'],Jsonb(envelope),digest(envelope)))
    connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'",(sequence,))
    return envelope


def reconcile_authority_hold(connection, contest_id):
    """Enqueue or replay the one withdrawal of the current held official reference."""
    boundary(connection)
    check(contest_id,UUID)
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        allocated = _lane(connection)
        # The lane is acquired first. Authority validation below uses snapshot reads and immutable foreign keys only.
        state = _read(connection,contest_id)
        if state['status']=='withdrawal_enqueued':
            context = _reference(connection,contest_id,state['reference_sequence'],state['reference_revision'])
            return _saved(connection,context,state)
        if state['status']!='captured_hold':
            return state
        context = _reference(connection,contest_id,state['sequence'],state['revision'])
        return _enqueue(connection,state,allocated+1,context)
