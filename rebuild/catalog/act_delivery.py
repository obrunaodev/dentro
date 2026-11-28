"""Commit a validated lifecycle revision to the existing ordered public catalog stream."""
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.events.act_snapshots import record_act
from rebuild.listings.dossier_queue import enroll_act
from rebuild.catalog import lifecycle_wire, wire
from rebuild.catalog.official_publisher import _lane


def publish_act(connection, evidence, *, contest_id=None):
    """Record the source decision and queue one public revision under the same transaction."""
    with connection.transaction():
        outcome = record_act(connection, evidence, contest_id=contest_id)
        if outcome['status'] == 'pending':
            return outcome
        snapshot = outcome['snapshot']
        identity = (snapshot['contest_id'], snapshot['revision'])
        payload = lifecycle_wire.public_snapshot(snapshot)
        saved = connection.execute('''SELECT sequence,envelope->>'payload_digest'
            FROM public.dentro_iaia_official_act_outbox WHERE contest_id=%s AND revision=%s''', identity).fetchone()
        checksum = wire.digest(payload)
        if saved is not None:
            if saved[1] != checksum:
                raise ValueError('Committed contest revision differs from its public snapshot')
            enroll_act(connection, *identity)
            return dict(status='replayed', contest_id=identity[0], revision=identity[1], sequence=saved[0])
        sequence = _lane(connection) + 1
        envelope = lifecycle_wire.validate_envelope(dict(schema_version=lifecycle_wire.VERSION,
            message_id=str(uuid4()), kind='catalog_revision', subject='iaia-transfer', audience='vps-transfer',
            stream='iaia-events', sequence=sequence, payload_digest=checksum, payload=payload))
        connection.execute('''INSERT INTO public.dentro_iaia_official_act_outbox
            (sequence,message_id,contest_id,revision,envelope,envelope_digest) VALUES (%s,%s,%s,%s,%s,%s)''',
            (sequence,envelope['message_id'],*identity,Jsonb(envelope),wire.digest(envelope)))
        connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'", (sequence,))
        enroll_act(connection, *identity)
        return dict(status='queued', contest_id=identity[0], revision=identity[1], sequence=sequence)
