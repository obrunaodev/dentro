"""Publish independently replayed availability evidence on the official contest lane."""

from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.events.act_snapshots import _authority
from rebuild.events.act_snapshots_evidence import act_key
from . import availability_wire as contract, wire
from .official_publisher import _lane


def _bound_contest(connection, evidence):
    row = connection.execute('''SELECT binding.contest_id,binding.identity,head.snapshot
        FROM public.dentro_iaia_official_act_contest binding
        CROSS JOIN LATERAL (
            SELECT s.snapshot FROM public.dentro_iaia_official_act_snapshot s
            JOIN public.dentro_iaia_official_act_outbox o USING (contest_id,revision)
            WHERE s.contest_id=binding.contest_id ORDER BY s.revision DESC LIMIT 1
        ) head WHERE binding.act_key=%s''', (act_key(evidence['identity']),)).fetchone()
    if row is None or row[1] != evidence['identity']:
        return None
    gazette = evidence['source_identity']['official_gazette_url']
    if any(contract.matches_opening(act, evidence) and act['facts'].get('official_gazette_url') == gazette
           for act in row[2]['acts']):
        return str(row[0])
    return None


def publish_availability(connection, evidence):
    """Queue one independently verified observation only for its published exact opening."""
    _authority(connection)
    contract.validate_evidence(evidence)
    with connection.transaction():
        contest = _bound_contest(connection, evidence)
        if contest is None:
            return {'status': 'pending', 'reason': 'unresolved_opening_anchor'}
        payload = {'contest_id': contest, 'observation': evidence}
        checksum = wire.digest(payload)
        allocated = _lane(connection)
        saved = connection.execute('''SELECT sequence,envelope,envelope_digest
            FROM public.dentro_iaia_official_availability_outbox WHERE contest_id=%s AND evidence_digest=%s''',
            (contest, checksum)).fetchone()
        if saved is not None:
            sequence, envelope, envelope_digest = saved
            if (contract.validate_envelope(envelope)['payload'] != payload or envelope['sequence'] != sequence
                    or wire.digest(envelope) != envelope_digest):
                raise wire.ContractError('Committed availability envelope differs from its observation')
            return {'status': 'replayed', 'contest_id': contest, 'sequence': sequence}

        sequence = allocated + 1
        envelope = contract.validate_envelope({
            'schema_version': contract.VERSION, 'message_id': str(uuid4()), 'kind': 'catalog_revision',
            'subject': 'iaia-transfer', 'audience': 'vps-transfer', 'stream': 'iaia-events', 'sequence': sequence,
            'payload_digest': checksum, 'payload': payload,
        })
        connection.execute('''INSERT INTO public.dentro_iaia_official_availability_outbox
            (sequence,message_id,contest_id,evidence_digest,envelope,envelope_digest) VALUES (%s,%s,%s,%s,%s,%s)''',
            (sequence, envelope['message_id'], contest, checksum, Jsonb(envelope), wire.digest(envelope)))
        connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'", (sequence,))
        return {'status': 'queued', 'contest_id': contest, 'sequence': sequence}
