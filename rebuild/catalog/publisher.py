"""Publish the recognized synthetic result through an iaia-owned durable outbox."""
import argparse
import json
from pathlib import Path
import time
import urllib.request
import uuid

from psycopg.types.json import Jsonb
from wire import canonical, digest, load_wire, validate_ack, validate_envelope
from auth import PATH, headers, verify
from database import connect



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


def send(connection, endpoint, *, lose_response=False):
    """Send one immutable pending record and retire it only after authenticated ACK validation."""
    if type(lose_response) is not bool:
        raise ValueError('Invalid response-loss injection flag')
    if endpoint != 'http://api:8000' and endpoint != 'https://api:8000':
        raise ValueError('Unrecognized transfer endpoint')
    row = connection.execute('SELECT envelope FROM dentro_iaia_transfer_outbox WHERE ack IS NULL ORDER BY sequence LIMIT 1').fetchone()
    connection.commit()
    if row is None:
        return False
    message = row[0]
    raw = canonical(message)
    request = urllib.request.Request(endpoint + PATH, data=raw, method='POST', headers={**headers(raw, 'deliver'), 'Content-Type': 'application/json'})
    # No redirects or ambient proxy can leak the transfer credential to another destination.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=5) as response:
        if lose_response:
            # HTTP status is emitted only after receiver commit; discard ACK before reading it.
            response.close()
            raise ConnectionError('Injected lost response after receiver HTTP status')
        ack_raw = response.read(65537)
        ack = load_wire(ack_raw)
        context = verify(ack_raw, {key.lower(): value for key, value in response.headers.items()}, 'ack', message)
        validate_ack(ack, message, context, now=int(time.time()))
    with connection.transaction():
        connection.execute('UPDATE dentro_iaia_transfer_outbox SET ack=%s,acknowledged_at=clock_timestamp() WHERE message_id=%s AND envelope_digest=%s AND ack IS NULL',
                           (Jsonb(ack), message['message_id'], digest(message)))
    return True


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Reject all transfer redirects before forwarding authenticated request bytes."""
    def redirect_request(self, req, fp, code, msg, response_headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('publish', 'send'))
    args = parser.parse_args()
    with connect('iaia') as connection:
        if args.action == 'publish':
            fixture = json.loads(Path(__file__).with_name('synthetic.json').read_text())
            if type(fixture) is not dict or set(fixture) != {'provenance', 'payload'}:
                raise ValueError('Invalid synthetic fixture')
            message = publish(connection, fixture['payload'], fixture['provenance'])
            print('SYNTHETIC result already committed' if message is None else 'SYNTHETIC result and outbox committed')
        else:
            print('Authenticated ACK committed' if send(connection, 'http://api:8000') else 'No pending transfer')


if __name__ == '__main__':
    main()
