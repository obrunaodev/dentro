"""Commit an official reference revision and its immutable envelope on the iaia event lane."""

from datetime import datetime
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.catalog.act_scope import DAILY_REFERENCE_ACTOR
from rebuild.catalog.official_catalog_wire import validate_envelope
from rebuild.catalog.official_projection import with_official_reference
from rebuild.catalog.official_wire import reference_version
from rebuild.catalog.reviewed_reference_scope import lock_reference_scope
from rebuild.delivery.contract import digest


def _lane(connection):
    connection.execute('''INSERT INTO public.dentro_iaia_transfer_lane (stream,allocated)
        VALUES ('iaia-events',0) ON CONFLICT DO NOTHING''')
    allocated, = connection.execute('''SELECT allocated FROM public.dentro_iaia_transfer_lane
        WHERE stream='iaia-events' FOR UPDATE''').fetchone()
    return allocated


def _replay(connection, payload, evidence_digest, dependencies):
    row = connection.execute('''SELECT sequence,message_id,revision,envelope,envelope_digest,
            offering_association_id,source_key,listing_key,route_generation,scan_id,run_id,native_policy_revision
        FROM public.dentro_iaia_official_outbox WHERE contest_id=%s AND evidence_digest=%s''',
        (payload['contest_id'],evidence_digest)).fetchone()
    if row is None:
        return None
    sequence,message_id,revision,envelope,checksum = row[:5]
    validate_envelope(envelope)
    if (digest(envelope) != checksum or (envelope['sequence'],envelope['message_id']) != (sequence,str(message_id))
            or envelope['schema_version'] != reference_version(payload)
            or envelope['payload'] != {**payload,'revision':revision} or row[5:] != dependencies):
        raise ValueError('Stored official revision does not match its immutable envelope')
    return envelope


def _dependencies(connection, payload):
    scope, source = payload['effective_scope'],payload['source']
    opening = payload['opening']['proof']['review_proof_id']
    role = payload['offering']['proof']['review_proof_id']
    row = connection.execute('''SELECT o.association_id,n.source_key,n.listing_key,n.route_generation,
            n.scan_id,n.run_id,n.policy_revision
        FROM public.dentro_iaia_offering o
        JOIN public.dentro_iaia_act_scope s ON s.proof_id=o.role_proof_id
        JOIN public.dentro_iaia_native_run n ON n.run_id=s.run_id
        WHERE o.contest_id=%s AND o.offering_id=%s AND o.opening_proof_id=%s AND o.role_proof_id=%s
          AND o.regime_proof_id IS NULL AND s.document_digest=%s AND s.origin_id=%s''',
        (payload['contest_id'],scope['offering_id'],opening,role,source['document_digest'],source['origin_id'])).fetchone()
    if row is None:
        raise ValueError('Official reference requires an exact source and offering dependency')
    return row


def _store(connection, payload, sequence, evidence_digest, dependencies):
    source,scope = payload['source'],payload['effective_scope']
    envelope = {'schema_version':reference_version(payload),'message_id':str(uuid4()),'kind':'catalog_revision','subject':'iaia-transfer',
                'audience':'vps-transfer','stream':'iaia-events','sequence':sequence,'payload_digest':digest(payload),
                'payload':payload}
    validate_envelope(envelope)
    connection.execute('''INSERT INTO public.dentro_iaia_official_outbox (
        sequence,message_id,contest_id,revision,act_id,offering_id,opening_proof_id,role_proof_id,
        offering_association_id,source_key,listing_key,route_generation,scan_id,run_id,native_policy_revision,
        origin_id,qualification_id,receipt_binding,received_at,evidence_digest,envelope,envelope_digest)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
        (sequence,envelope['message_id'],payload['contest_id'],payload['revision'],scope['act_id'],scope['offering_id'],
         payload['opening']['proof']['review_proof_id'],payload['offering']['proof']['review_proof_id'],
         *dependencies,source['origin_id'],source['qualification_id'],source['receipt_binding'],
         source['received_at'],evidence_digest,Jsonb(envelope),digest(envelope)))
    connection.execute('''UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events' ''',
                       (sequence,))
    return envelope


def _initial_review_reason(connection, contest, association):
    published,ambiguous = connection.execute('''SELECT
        EXISTS (SELECT 1 FROM public.dentro_iaia_official_outbox WHERE contest_id=%s),
        EXISTS (SELECT 1 FROM public.dentro_iaia_offering o
                JOIN public.dentro_iaia_opening_act a USING (opening_proof_id)
                JOIN public.dentro_iaia_act_scope opening ON opening.proof_id=o.opening_proof_id
                JOIN public.dentro_iaia_act_scope role ON role.proof_id=o.role_proof_id
                WHERE o.contest_id=%s AND o.association_id<>%s AND o.regime_proof_id IS NULL
                  AND opening.revoked_at IS NULL AND role.revoked_at IS NULL)''',
        (contest,contest,association)).fetchone()
    if published:
        return 'official_reference_already_published'
    if ambiguous:
        return 'multiple_reviewed_references'
    return None


def _current_intake_locked(connection, run_id, origin_id, publication_id):
    rows = connection.execute('''SELECT publication_id FROM public.dentro_iaia_daily_dou_intake
        WHERE native_run_id=%s AND origin_id=%s AND state='qualified' AND conflict_at IS NULL
        ORDER BY publication_id LIMIT 2 FOR SHARE''',(run_id,origin_id)).fetchall()
    return len(rows)==1 and (publication_id is None or rows[0][0]==publication_id)


def _intake_required(connection, payload):
    proofs = (payload['opening']['proof']['review_proof_id'],payload['offering']['proof']['review_proof_id'])
    return connection.execute('''SELECT 1 FROM public.dentro_iaia_act_scope
        WHERE proof_id IN (%s,%s) AND reviewer=%s LIMIT 1''',(*proofs,DAILY_REFERENCE_ACTOR)).fetchone() is not None


def _enqueue(connection, payload, *, initial=False, intake_id=None):
    lock_reference_scope(connection,payload['contest_id'])
    edition_table, = connection.execute(
        "SELECT to_regclass('public.dentro_iaia_daily_edition_outbox') IS NOT NULL").fetchone()
    if edition_table and connection.execute('''SELECT 1 FROM public.dentro_iaia_daily_edition_outbox
        WHERE contest_id=%s LIMIT 1''',(payload['contest_id'],)).fetchone():
        return {'status':'pending','contest_id':payload['contest_id'],'reason':'full_edital_authority_already_published'}
    dependencies = _dependencies(connection,payload)
    if intake_id is not None or _intake_required(connection,payload):
        if not _current_intake_locked(connection,dependencies[-2],payload['source']['origin_id'],intake_id):
            return {'status':'pending','contest_id':payload['contest_id'],'reason':'daily_intake_unavailable'}
    allocated = _lane(connection)
    replacement_table, = connection.execute("SELECT to_regclass('public.dentro_iaia_replacement_outbox') IS NOT NULL").fetchone()
    if replacement_table and connection.execute('''SELECT 1 FROM public.dentro_iaia_replacement_outbox
            WHERE contest_id=%s LIMIT 1''',(payload['contest_id'],)).fetchone():
        return {'status':'pending','contest_id':payload['contest_id'],'reason':'official_authority_family_conflict'}
    evidence_digest = digest({key:value for key,value in payload.items() if key!='revision'})
    if not initial or intake_id is not None:
        prior = _replay(connection,payload,evidence_digest,dependencies)
        if prior is not None:
            return prior
    if initial:
        reason = _initial_review_reason(connection,payload['contest_id'],dependencies[0])
        if reason is not None:
            return {'status':'pending','contest_id':payload['contest_id'],'reason':reason}
        return _store(connection,payload,allocated+1,evidence_digest,dependencies)
    contest = payload['contest_id']
    latest = connection.execute('''SELECT o.revision,o.act_id,o.offering_id,o.received_at,w.sequence
        FROM public.dentro_iaia_official_outbox o
        LEFT JOIN public.dentro_iaia_official_withdrawal w ON w.reference_sequence=o.sequence
        WHERE o.contest_id=%s ORDER BY o.revision DESC LIMIT 1''',(contest,)).fetchone()
    revision = 1
    if latest is not None:
        previous,act_id,offering_id,received_at,withdrawal = latest
        if withdrawal is not None:
            return {'status':'pending','contest_id':contest,'reason':'official_withdrawal_requires_restoration_review'}
        scope = payload['effective_scope']
        if (str(act_id),str(offering_id)) != (scope['act_id'],scope['offering_id']):
            return {'status':'pending','contest_id':contest,'reason':'official_anchor_conflict'}
        if datetime.fromisoformat(payload['source']['received_at']) <= received_at:
            return {'status':'pending','contest_id':contest,'reason':'official_receipt_order_unresolved'}
        revision = previous+1
    return _store(connection,{**payload,'revision':revision},allocated+1,evidence_digest,dependencies)


def enqueue_official_reference(connection, contest_id, opening_proof_id, role_proof_id):
    """Store or replay one official reference envelope while its source and review locks are held."""
    # A valid template enters the callback, where the shared lane serializes revision and sequence allocation.
    return with_official_reference(connection,contest_id,opening_proof_id,role_proof_id,_enqueue,revision=1)


def enqueue_initial_official_reference(connection, contest_id, opening_proof_id, role_proof_id, *, intake_id=None):
    """Queue a unique initial reference or replay exactly the same bound daily intake."""
    if intake_id is not None and (type(intake_id) is not str or not 1<=len(intake_id)<=20
                                  or not intake_id.isascii() or not intake_id.isdecimal()):
        raise ValueError('Exact daily DOU publication ID required')

    def apply(connection,payload):
        return _enqueue(connection,payload,initial=True,intake_id=intake_id)

    return with_official_reference(connection,contest_id,opening_proof_id,role_proof_id,apply,revision=1)
