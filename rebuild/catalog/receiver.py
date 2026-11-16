"""Commit the VPS receipt, revision replacement and cursor in one transaction."""
import uuid
from psycopg.types.json import Jsonb
from wire import ContractError, digest, validate_envelope


class SequenceGap(ContractError):
    """Carry a nondestructive observed missing-range watermark to the boundary."""


def apply_revision(connection, payload):
    """Retain immutable entity revision fingerprints, including withdrawal floors."""
    contest, revision = payload['contest_id'], payload['revision']
    prior = connection.execute('SELECT payload_digest FROM dentro_app_catalog_revision WHERE contest_id=%s AND revision=%s', (contest, revision)).fetchone()
    if prior and prior[0] != digest(payload):
        raise ContractError('Conflicting catalog revision')
    row = connection.execute('SELECT revision FROM dentro_app_catalog_projection WHERE contest_id=%s', (contest,)).fetchone()
    current = row[0] if row else 0
    if revision <= current:
        return 'stale'
    if revision != current + 1:
        raise SequenceGap('Catalog revision gap')
    connection.execute('INSERT INTO dentro_app_catalog_revision VALUES (%s,%s,%s)', (contest, revision, digest(payload)))
    connection.execute('''INSERT INTO dentro_app_catalog_projection (contest_id, revision, state, payload)
        VALUES (%s,%s,%s,%s) ON CONFLICT (contest_id) DO UPDATE SET revision=EXCLUDED.revision,
        state=EXCLUDED.state, payload=EXCLUDED.payload, synchronized_at=clock_timestamp()''',
        (contest, revision, payload['state'], Jsonb(payload)))
    return 'applied'


def receive(connection, message, fail_before_commit=False):
    """Return a saved ACK only after its transaction has durably committed."""
    validate_envelope(message)
    if message['kind'] != 'catalog_revision' or message['audience'] != 'vps-transfer':
        raise ContractError('Unsupported transfer operation')
    fingerprint = digest(message)
    with connection.transaction():
        connection.execute("INSERT INTO dentro_app_transfer_lane (stream,cursor) VALUES ('iaia-events',0) ON CONFLICT DO NOTHING")
        cursor, blocked = connection.execute("SELECT cursor,blocked_through FROM dentro_app_transfer_lane WHERE stream='iaia-events' FOR UPDATE").fetchone()
        prior = connection.execute('SELECT envelope_digest,ack FROM dentro_app_transfer_inbox WHERE message_id=%s', (message['message_id'],)).fetchone()
        if prior:
            if prior[0] != fingerprint:
                raise ContractError('Conflicting message identity')
            return prior[1]
        if message['sequence'] > cursor + 1:
            raise SequenceGap('Transfer sequence gap')
        if message['sequence'] <= cursor:
            raise ContractError('Transfer sequence conflict')
        disposition = apply_revision(connection, message['payload'])
        ack = {'schema_version': '1.0.0', 'receipt_id': str(uuid.uuid4()),
               'message_id': message['message_id'], 'receiver': 'vps-transfer',
               'stream': 'iaia-events', 'sequence': message['sequence'],
               'envelope_digest': fingerprint, 'durable_commit_id': str(uuid.uuid4()),
               'disposition': disposition}
        connection.execute('INSERT INTO dentro_app_transfer_inbox VALUES (%s,%s,%s,%s,clock_timestamp())',
                           (message['sequence'], message['message_id'], fingerprint, Jsonb(ack)))
        connection.execute("UPDATE dentro_app_transfer_lane SET cursor=%s WHERE stream='iaia-events'", (message['sequence'],))
        if fail_before_commit:
            raise RuntimeError('Injected precommit failure')
    return ack
