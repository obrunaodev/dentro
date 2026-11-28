"""Commit an ordered receipt, domain effect and cursor in one transaction."""
from psycopg.types.json import Jsonb
from rebuild.catalog.wire import validate_envelope
from rebuild.delivery.contract import ContractError, digest
from rebuild.delivery.ordered_inbox import SequenceGap, commit_in_order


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


