"""Run bounded synthetic withdrawal and authentic historical-arrival drill steps."""
import argparse
import copy
import json
from pathlib import Path
import urllib.error
import urllib.request
import uuid

from rebuild.catalog.auth import PATH, headers
from rebuild.catalog.database import connect
from rebuild.catalog.publisher import NoRedirect, enqueue_revision, publish, send
from rebuild.catalog.replay import snapshot, unauthorized
from rebuild.delivery.contract import canonical, digest


def withdrawal_snapshot(side):
    """Add immutable source validation and original outbox creation times to replay metadata."""
    if side not in ('iaia','vps'):
        raise ValueError('Unknown snapshot authority')
    state = snapshot(side)
    if side == 'iaia':
        with connect(side) as connection:
            rows = connection.execute('SELECT contest_id,revision,payload_digest,payload,provenance FROM dentro_iaia_catalog_result ORDER BY contest_id,revision').fetchall()
            for contest,revision,fingerprint,payload,provenance in rows:
                assert digest(payload) == fingerprint and provenance == 'SYNTHETIC'
                assert payload['contest_id'] == contest and payload['revision'] == revision
            state['source_payloads_validated'] = len(rows)
            state['outbox_created_at'] = connection.execute('SELECT sequence,created_at FROM dentro_iaia_transfer_outbox ORDER BY sequence').fetchall()
    return state


def prepare_withdrawal():
    """Append a withdrawal only for the retained current classified synthetic fixture."""
    fixture = json.loads(Path(__file__).with_name('synthetic.json').read_text())
    with connect('iaia') as connection:
        if connection.execute('SELECT count(*) FROM dentro_iaia_transfer_outbox WHERE ack IS NULL').fetchone()[0]:
            raise RuntimeError('Pending transfer exists; refuse withdrawal preparation')
        row = connection.execute('SELECT payload FROM dentro_iaia_catalog_result WHERE contest_id=%s ORDER BY revision DESC LIMIT 1',
                                 (fixture['payload']['contest_id'],)).fetchone()
        if row is None or row[0]['state'] != 'current':
            raise RuntimeError('Expected retained current synthetic fixture')
        payload = copy.deepcopy(row[0])
        if payload['facts'] != fixture['payload']['facts'] or payload['evidence'] != fixture['payload']['evidence']:
            raise RuntimeError('Synthetic fixture facts/evidence differ')
        payload.update(revision=payload['revision']+1, state='withdrawn', reason='retired', facts=[],
                       source_checked_at=payload['source_checked_at']+1)
        connection.commit()
        message = publish(connection, payload, fixture['provenance'])
    return {'contest_id': payload['contest_id'], 'revision': payload['revision'],
            'historical_revision': payload['revision']-1, 'sequence': message['sequence'],
            'message_id': message['message_id'], 'envelope_digest': digest(message)}


def prepare_historical():
    """Re-envelop the retained revision immediately preceding the committed withdrawal."""
    contest = json.loads(Path(__file__).with_name('synthetic.json').read_text())['payload']['contest_id']
    with connect('iaia') as connection:
        if connection.execute('SELECT count(*) FROM dentro_iaia_transfer_outbox WHERE ack IS NULL').fetchone()[0]:
            raise RuntimeError('Pending transfer exists; refuse historical preparation')
        row = connection.execute('SELECT payload FROM dentro_iaia_catalog_result WHERE contest_id=%s ORDER BY revision DESC LIMIT 1', (contest,)).fetchone()
        if row is None or row[0]['state'] != 'withdrawn' or row[0]['revision'] < 2:
            raise RuntimeError('Expected retained synthetic withdrawal')
        revision = row[0]['revision']-1
        connection.commit()
        message = enqueue_revision(connection, contest, revision)
    return {'contest_id': contest, 'revision': revision, 'sequence': message['sequence'],
            'message_id': message['message_id'], 'envelope_digest': digest(message),
            'payload_digest': message['payload_digest']}


def conflicting_historical():
    """Send one authenticated changed-old-revision probe without storing any forged source result."""
    with connect('iaia') as connection:
        original = connection.execute('SELECT envelope FROM dentro_iaia_transfer_outbox ORDER BY sequence DESC LIMIT 1').fetchone()[0]
    message = copy.deepcopy(original)
    message['message_id'] = str(uuid.uuid4())
    message['sequence'] += 1
    message['payload']['source_checked_at'] += 1
    message['payload_digest'] = digest(message['payload'])
    raw = canonical(message)
    request = urllib.request.Request('http://api:8000'+PATH, data=raw, method='POST', headers=headers(raw, 'deliver'))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=5) as response:
            raise AssertionError(f'Conflicting historical revision accepted: {response.status}')
    except urllib.error.HTTPError as error:
        assert error.code == 409 and error.read(65537) == b'{"error":"transfer_rejected"}'
    return {'status':409, 'message_id':message['message_id'], 'sequence':message['sequence'],
            'envelope_digest':digest(message), 'changed_payload_digest':message['payload_digest']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare-withdrawal','prepare-historical','send','conflict','unauthorized','snapshot'))
    parser.add_argument('--side', choices=('iaia','vps'))
    args = parser.parse_args()
    if args.action == 'prepare-withdrawal':
        result = prepare_withdrawal()
    elif args.action == 'prepare-historical':
        result = prepare_historical()
    elif args.action == 'conflict':
        result = conflicting_historical()
    elif args.action == 'unauthorized':
        result = unauthorized()
    elif args.action == 'snapshot':
        if args.side is None:
            parser.error('--side is required for snapshot')
        result = withdrawal_snapshot(args.side)
    else:
        with connect('iaia') as connection:
            sent = send(connection, 'http://api:8000')
            if not sent:
                raise RuntimeError('Expected one pending drill transfer')
        result = {'authenticated_ack_committed':True, 'attempts':1}
    print(json.dumps(result, default=str, sort_keys=True))


if __name__ == '__main__':
    main()
