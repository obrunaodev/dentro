"""Commit the VPS receipt, revision replacement and cursor in one transaction."""
import uuid
from psycopg.pq import TransactionStatus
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
    return commit_in_order(connection, message, _apply_catalog, fail_before_commit=fail_before_commit)


def _apply_catalog(connection, message):
    return apply_revision(connection, message['payload'])


def commit_in_order(connection, message, apply_effect, *, fail_before_commit=False):
    """Own the commit of an authenticated iaia event or its durable gap observation."""
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Event delivery requires an idle connection')
    return _commit_attempt(connection, message, apply_effect, fail_before_commit)


def _commit_attempt(connection, message, apply_effect, fail_before_commit):
    fingerprint = digest(message)
    with connection.transaction():
        connection.execute("INSERT INTO dentro_app_transfer_lane (stream,cursor) VALUES ('iaia-events',0) ON CONFLICT DO NOTHING")
        cursor = connection.execute("SELECT cursor FROM dentro_app_transfer_lane WHERE stream='iaia-events' FOR UPDATE").fetchone()[0]
        prior = connection.execute('SELECT envelope_digest,ack FROM dentro_app_transfer_inbox WHERE message_id=%s', (message['message_id'],)).fetchone()
        if prior:
            if prior[0] != fingerprint:
                raise ContractError('Conflicting message identity')
            return prior[1]
        if message['sequence'] > cursor + 1:
            gap = SequenceGap('Transfer sequence gap')
        elif message['sequence'] <= cursor:
            raise ContractError('Transfer sequence conflict')
        else:
            try:
                # A domain gap rolls back its effect while retaining the lane lock.
                with connection.transaction():
                    disposition = apply_effect(connection, message)
            except SequenceGap as error:
                gap = error
            else:
                ack = _record_ack(connection, message, fingerprint, disposition)
                if fail_before_commit:
                    raise RuntimeError('Injected precommit failure')
                return ack
        connection.execute("""UPDATE dentro_app_transfer_lane SET blocked_through=greatest(blocked_through,%s)
            WHERE stream='iaia-events'""", (message['sequence'],))
    # The connection must have committed the hold before the caller receives rejection.
    raise gap


def _record_ack(connection, message, fingerprint, disposition):
    ack = {'schema_version': message['schema_version'], 'receipt_id': str(uuid.uuid4()),
           'message_id': message['message_id'], 'receiver': 'vps-transfer',
           'stream': 'iaia-events', 'sequence': message['sequence'],
           'envelope_digest': fingerprint, 'durable_commit_id': str(uuid.uuid4()),
           'disposition': disposition}
    connection.execute('INSERT INTO dentro_app_transfer_inbox VALUES (%s,%s,%s,%s,clock_timestamp())',
                       (message['sequence'], message['message_id'], fingerprint, Jsonb(ack)))
    connection.execute("UPDATE dentro_app_transfer_lane SET cursor=%s WHERE stream='iaia-events'", (message['sequence'],))
    return ack
