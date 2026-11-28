"""Publish the recognized synthetic result through an iaia-owned durable outbox."""
import argparse
import json
from pathlib import Path
import time
import urllib.request
import uuid

from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from rebuild.catalog.wire import VERSION, validate_ack, validate_envelope
from rebuild.delivery.contract import ID, MAX_WIRE_BYTES, REV, ContractError, canonical, check, digest, load_wire
from rebuild.catalog.auth import OFFICIAL_PATH, PATH, headers, verify, verify_official_ack
from rebuild.catalog.database import connect
from rebuild.catalog.delivery_outbox import DeliveryHeld, adopt_legacy_ack_prefix, commit_verified_ack, read_delivery_head
from rebuild.catalog.official_catalog_wire import VERSIONS as OFFICIAL_VERSIONS, validate_envelope as validate_official_envelope



def publish(connection, payload, provenance, fail_before_commit=False):
    """Allocate a gap-free sequence together with the immutable local result/outbox."""
    if provenance != 'SYNTHETIC':
        raise ValueError('Only classified SYNTHETIC input is supported by B2.1')
    with connection.transaction():
        connection.execute("INSERT INTO dentro_iaia_transfer_lane VALUES ('iaia-events',0) ON CONFLICT DO NOTHING")
        sequence = connection.execute("SELECT allocated FROM dentro_iaia_transfer_lane WHERE stream='iaia-events' FOR UPDATE").fetchone()[0] + 1
        prior = connection.execute('SELECT payload FROM dentro_iaia_catalog_result WHERE contest_id=%s AND revision=%s', (payload['contest_id'], payload['revision'])).fetchone()
        if prior:
            if prior[0] != payload:
                raise ValueError('Conflicting synthetic result revision')
            return None
        latest = connection.execute('SELECT max(revision) FROM dentro_iaia_catalog_result WHERE contest_id=%s', (payload['contest_id'],)).fetchone()[0]
        expected = latest + 1 if latest is not None else 1
        if payload['revision'] != expected:
            raise ValueError('Source catalog revision gap')
        message = {'schema_version': '1.0.0', 'message_id': str(uuid.uuid4()),
                   'kind': 'catalog_revision', 'subject': 'iaia-transfer', 'audience': 'vps-transfer',
                   'stream': 'iaia-events', 'sequence': sequence, 'payload_digest': digest(payload), 'payload': payload}
        validate_envelope(message)
        connection.execute('INSERT INTO dentro_iaia_catalog_result VALUES (%s,%s,%s,%s,%s)',
                           (payload['contest_id'], payload['revision'], Jsonb(payload), digest(payload), 'SYNTHETIC'))
        connection.execute('INSERT INTO dentro_iaia_transfer_outbox (sequence,message_id,envelope,envelope_digest) VALUES (%s,%s,%s,%s)',
                           (sequence, message['message_id'], Jsonb(message), digest(message)))
        connection.execute("UPDATE dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'", (sequence,))
        if fail_before_commit:
            raise RuntimeError('Injected publisher precommit failure')
    return message


def enqueue_revision(connection, contest_id, revision, *, fail_before_commit=False):
    """Append a new transport event for an immutable, previously published source revision."""
    check(contest_id, ID)
    check(revision, REV)
    if type(fail_before_commit) is not bool:
        raise ValueError('Invalid precommit injection flag')
    with connection.transaction():
        connection.execute("INSERT INTO dentro_iaia_transfer_lane VALUES ('iaia-events',0) ON CONFLICT DO NOTHING")
        sequence = connection.execute("SELECT allocated FROM dentro_iaia_transfer_lane WHERE stream='iaia-events' FOR UPDATE").fetchone()[0] + 1
        row = connection.execute('SELECT payload,payload_digest,provenance FROM dentro_iaia_catalog_result WHERE contest_id=%s AND revision=%s',
                                 (contest_id, revision)).fetchone()
        if row is None:
            raise ValueError('Unknown source catalog revision')
        payload, fingerprint, provenance = row
        if (provenance != 'SYNTHETIC' or digest(payload) != fingerprint
                or payload['contest_id'] != contest_id or payload['revision'] != revision):
            raise ValueError('Invalid stored synthetic result')
        # A deliberate historical arrival gets a new identity; retry still uses send's stored envelope.
        message = {'schema_version': '1.0.0', 'message_id': str(uuid.uuid4()),
                   'kind': 'catalog_revision', 'subject': 'iaia-transfer', 'audience': 'vps-transfer',
                   'stream': 'iaia-events', 'sequence': sequence, 'payload_digest': fingerprint, 'payload': payload}
        validate_envelope(message)
        connection.execute('INSERT INTO dentro_iaia_transfer_outbox (sequence,message_id,envelope,envelope_digest) VALUES (%s,%s,%s,%s)',
                           (sequence, message['message_id'], Jsonb(message), digest(message)))
        connection.execute("UPDATE dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'", (sequence,))
        if fail_before_commit:
            raise RuntimeError('Injected historical enqueue precommit failure')
    return message


def _check_delivery_options(endpoint, lose_response):
    if type(lose_response) is not bool:
        raise ValueError('Invalid response-loss injection flag')
    if type(endpoint) is not str or endpoint not in ('http://api:8000', 'https://api:8000'):
        raise ValueError('Unrecognized transfer endpoint')


def attempt_catalog_delivery(message, endpoint, *, lose_response=False, correction=None):
    """Attempt one authorized catalog envelope and return its authenticated receipt."""
    _check_delivery_options(endpoint, lose_response)
    if type(message) is not dict or message.get('kind') != 'catalog_revision':
        raise ContractError('Catalog delivery requires a catalog revision')
    version = message.get('schema_version')
    if version == VERSION:
        path, validate = PATH, validate_envelope
    elif version in OFFICIAL_VERSIONS:
        path, validate = OFFICIAL_PATH, validate_official_envelope
    else:
        raise ContractError('Unsupported catalog delivery version')

    validate(message)
    raw = canonical(message)
    signed = headers(raw, 'deliver', path=path, original=message)
    if correction is not None:
        from rebuild.catalog.lifecycle_correction import correction_headers

        signed.update(correction_headers(message, correction))
    request = urllib.request.Request(endpoint + path, data=raw, method='POST',
                                     headers={**signed, 'Content-Type': 'application/json'})
    # No redirects or ambient proxy can leak the transfer credential to another destination.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=5) as response:
        if lose_response:
            # HTTP status is emitted only after receiver commit; discard ACK before reading it.
            response.close()
            raise ConnectionError('Injected lost response after receiver HTTP status')
        ack_raw = response.read(MAX_WIRE_BYTES + 1)
        declared = response.headers.get('Content-Length')
        supplied = {key.lower(): value for key, value in response.headers.items()}
    if len(ack_raw) > MAX_WIRE_BYTES:
        raise ContractError('Transfer ACK is too large')
    # A bounded HTTP read can return a short body without raising when the peer closes early.
    if declared is not None and declared.strip(' \t').lstrip('0') != str(len(ack_raw)).lstrip('0'):
        raise ConnectionError('Incomplete transfer response body')
    if path == OFFICIAL_PATH:
        return verify_official_ack(ack_raw, supplied, message)
    ack = load_wire(ack_raw)
    context = verify(ack_raw, supplied, 'ack', message)
    return validate_ack(ack, message, context, now=int(time.time()))


def _select_sender_layout(connection, *, require_mixed):
    if connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Idle PostgreSQL connection required')
    with connection.transaction():
        connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
        # Producers allocate under this lock, so a newly installed official outbox cannot create an earlier event.
        lane = connection.execute('''SELECT allocated FROM public.dentro_iaia_transfer_lane
            WHERE stream='iaia-events' FOR UPDATE''').fetchone()
        *official, migration = connection.execute('''WITH layout AS (SELECT
                to_regclass('public.dentro_iaia_transfer_lane') AS lane,
                to_regclass('public.dentro_iaia_official_outbox') AS reference,
                to_regclass('public.dentro_iaia_official_withdrawal') AS withdrawal)
            SELECT reference IS NOT NULL, withdrawal IS NOT NULL,
                EXISTS (SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid=lane
                    AND attname='acknowledged_through' AND NOT attisdropped),
                (SELECT count(*) FROM pg_catalog.pg_attribute WHERE attrelid=reference
                    AND attname IN ('ack','acknowledged_at') AND NOT attisdropped)=2,
                (SELECT count(*) FROM pg_catalog.pg_attribute WHERE attrelid=withdrawal
                    AND attname IN ('ack','acknowledged_at') AND NOT attisdropped)=2,
                (SELECT max(version) FROM public.dentro_iaia_schema_migrations)
            FROM layout''').fetchone()
        if migration is None or migration < 4:
            raise DeliveryHeld('missing_legacy_delivery_schema')
        # Migration 0076 introduces official events. Migration 0081 completes the acknowledgment schema.
        if migration >= 81 and all(official):
            return 'mixed', None
        if migration >= 76 or any(official) or require_mixed:
            raise DeliveryHeld('incomplete_mixed_delivery_schema')
        row = connection.execute('''SELECT sequence,message_id,envelope,envelope_digest,acknowledged_at
            FROM public.dentro_iaia_transfer_outbox WHERE ack IS NULL ORDER BY sequence LIMIT 1''').fetchone()
        if row is not None and (lane is None or not 1 <= row[0] <= lane[0]):
            raise DeliveryHeld('legacy_sequence_not_allocated')
        return 'legacy', row


def _send_legacy(connection, row, endpoint, lose_response):
    sequence, message_id, message, checksum, acknowledged_at = row
    if acknowledged_at is not None:
        raise DeliveryHeld('legacy_ack_timestamp_without_receipt')
    if type(message) is not dict or message.get('schema_version') != VERSION:
        raise ContractError('Synthetic sender requires a v1 catalog envelope')
    validate_envelope(message)
    if (message['sequence'], message['message_id'], digest(message)) != (sequence, str(message_id), checksum):
        raise DeliveryHeld('legacy_stored_envelope_mismatch')
    ack = attempt_catalog_delivery(message, endpoint, lose_response=lose_response)
    with connection.transaction():
        identity = (sequence, message_id, checksum)
        changed = connection.execute('''UPDATE public.dentro_iaia_transfer_outbox
            SET ack=%s,acknowledged_at=clock_timestamp() WHERE sequence=%s AND message_id=%s AND envelope_digest=%s
            AND ack IS NULL AND acknowledged_at IS NULL''', (Jsonb(ack), *identity)).rowcount
        if changed != 1:
            saved = connection.execute('''SELECT ack FROM public.dentro_iaia_transfer_outbox
                WHERE sequence=%s AND message_id=%s AND envelope_digest=%s AND acknowledged_at IS NOT NULL''',
                identity).fetchone()
            if saved != (ack,):
                raise DeliveryHeld('legacy_ack_compare_and_set_failed')


def _send_ordered_once(connection, endpoint, lose_response, *, allow_official):
    head = read_delivery_head(connection)
    if head['status'] == 'held' and head['reason'] == 'legacy_ack_pending_adoption':
        adopt_legacy_ack_prefix(connection)
        head = read_delivery_head(connection)
    if head['status'] != 'ready':
        return head
    message = head['message']
    if message['kind'] != 'catalog_revision':
        return {'status': 'held', 'sequence': head['sequence'], 'reason': 'private_head_requires_private_delivery'}
    if not allow_official and message['schema_version'] != VERSION:
        return {'status': 'held', 'sequence': head['sequence'], 'reason': 'official_head_requires_explicit_delivery'}
    from rebuild.catalog.lifecycle_correction_sender import correction_witness

    correction = correction_witness(connection, message)
    receipt = attempt_catalog_delivery(message, endpoint, lose_response=lose_response, correction=correction)
    return commit_verified_ack(connection, receipt)


def send(connection, endpoint, *, lose_response=False):
    """Deliver one v1 event without advancing past a blocked or official lane head."""
    _check_delivery_options(endpoint, lose_response)
    layout, row = _select_sender_layout(connection, require_mixed=False)
    if layout == 'legacy':
        if row is None:
            return False
        _send_legacy(connection, row, endpoint, lose_response)
        return True
    result = _send_ordered_once(connection, endpoint, lose_response, allow_official=False)
    if result['status'] == 'held':
        raise DeliveryHeld(result['reason'])
    return result['status'] != 'empty'


def send_mixed_once(connection, endpoint, *, lose_response=False):
    """Explicitly attempt one ordered catalog event on an isolated mixed-lane candidate."""
    _check_delivery_options(endpoint, lose_response)
    _select_sender_layout(connection, require_mixed=True)
    return _send_ordered_once(connection, endpoint, lose_response, allow_official=True)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Reject all transfer redirects before forwarding authenticated request bytes."""
    def redirect_request(self, req, fp, code, msg, response_headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('publish', 'enqueue-revision', 'send'))
    parser.add_argument('--contest-id')
    parser.add_argument('--revision', type=int)
    args = parser.parse_args()
    if args.action == 'enqueue-revision':
        if args.contest_id is None or args.revision is None:
            parser.error('enqueue-revision requires --contest-id and --revision')
    elif args.contest_id is not None or args.revision is not None:
        parser.error('--contest-id and --revision require enqueue-revision')
    with connect('iaia') as connection:
        if args.action == 'publish':
            fixture = json.loads(Path(__file__).with_name('synthetic.json').read_text())
            if type(fixture) is not dict or set(fixture) != {'provenance', 'payload'}:
                raise ValueError('Invalid synthetic fixture')
            message = publish(connection, fixture['payload'], fixture['provenance'])
            print('SYNTHETIC result already committed' if message is None else 'SYNTHETIC result and outbox committed')
        elif args.action == 'enqueue-revision':
            enqueue_revision(connection, args.contest_id, args.revision)
            print('Historical source revision appended as a new transport event')
        else:
            print('Authenticated ACK committed' if send(connection, 'http://api:8000') else 'No pending transfer')


if __name__ == '__main__':
    main()
