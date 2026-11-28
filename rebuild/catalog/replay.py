"""Run explicit B2.2 durable replay steps inside restricted candidate containers."""
import argparse
import copy
import json
from pathlib import Path
import time
import urllib.error
import urllib.request

from rebuild.catalog.auth import PATH, headers
from rebuild.catalog.database import connect
from rebuild.catalog.publisher import NoRedirect, publish, send
from rebuild.delivery.contract import canonical, digest


def snapshot(side):
    """Read durable transfer evidence through a newly opened authority connection."""
    with connect(side) as connection:
        durability = dict(connection.execute("SELECT name,setting FROM pg_settings WHERE name IN ('fsync','synchronous_commit')").fetchall())
        if side == 'iaia':
            rows = connection.execute('SELECT sequence,message_id,envelope_digest,envelope,ack,acknowledged_at FROM dentro_iaia_transfer_outbox ORDER BY sequence').fetchall()
            for row in rows:
                assert digest(row[3]) == row[2]
            return {'durability': durability, 'outbox': [row[:3] + row[4:] for row in rows],
                    'results': connection.execute('SELECT contest_id,revision,payload_digest FROM dentro_iaia_catalog_result ORDER BY contest_id,revision').fetchall(),
                    'lane': connection.execute('SELECT * FROM dentro_iaia_transfer_lane ORDER BY stream').fetchall()}
        projection = connection.execute('SELECT contest_id,revision,state,synchronized_at,payload FROM dentro_app_catalog_projection ORDER BY contest_id').fetchall()
        return {'durability': durability,
                'inbox': connection.execute('SELECT * FROM dentro_app_transfer_inbox ORDER BY sequence').fetchall(),
                'revisions': connection.execute('SELECT * FROM dentro_app_catalog_revision ORDER BY contest_id,revision').fetchall(),
                'projection': [row[:4] + (digest(row[4]),) for row in projection],
                'lane': connection.execute('SELECT * FROM dentro_app_transfer_lane ORDER BY stream').fetchall()}


def prepare():
    """Append one synthetic revision without rewriting existing results or ACKs."""
    fixture = json.loads(Path(__file__).with_name('synthetic.json').read_text())
    with connect('iaia') as connection:
        if connection.execute('SELECT count(*) FROM dentro_iaia_transfer_outbox WHERE ack IS NULL').fetchone()[0]:
            raise RuntimeError('Pending transfer exists; refuse to add another drill revision')
        latest = connection.execute('SELECT payload FROM dentro_iaia_catalog_result WHERE contest_id=%s ORDER BY revision DESC LIMIT 1', (fixture['payload']['contest_id'],)).fetchone()
        if latest is None or latest[0]['state'] != 'current':
            raise RuntimeError('Expected retained current synthetic fixture')
        payload = copy.deepcopy(latest[0])
        if payload['facts'] != fixture['payload']['facts'] or payload['evidence'] != fixture['payload']['evidence']:
            raise RuntimeError('Synthetic fixture visible facts differ')
        payload['revision'] += 1
        payload['source_checked_at'] += 1
        connection.commit()
        message = publish(connection, payload, fixture['provenance'])
    return {'message_id': message['message_id'], 'sequence': message['sequence'],
            'revision': payload['revision'], 'envelope_digest': digest(message)}


def unauthorized():
    """Probe duplicate authentication without exposing the credential or signed headers."""
    with connect('iaia') as connection:
        message = connection.execute('SELECT envelope FROM dentro_iaia_transfer_outbox ORDER BY sequence DESC LIMIT 1').fetchone()[0]
    raw = canonical(message)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    results = {}
    for mode in ('wrong_signature', 'expired'):
        supplied = headers(raw, 'deliver')
        if mode == 'wrong_signature':
            supplied['X-Transfer-Signature'] = '0' * 64
        else:
            # Sign authentic but expired bytes through the same credential/assertion primitives.
            import hashlib
            import hmac
            from rebuild.catalog.auth import assertion, credential
            epoch, key = credential()
            now = int(time.time())
            supplied = {'X-Transfer-Issued': str(now - 120), 'X-Transfer-Expires': str(now - 60),
                        'X-Transfer-Epoch': str(epoch),
                        'X-Transfer-Signature': hmac.new(key, assertion(raw, 'deliver', now - 120, now - 60, epoch), hashlib.sha256).hexdigest()}
        request = urllib.request.Request('http://api:8000' + PATH, data=raw, headers=supplied, method='POST')
        try:
            with opener.open(request, timeout=5) as response:
                raise AssertionError(f'Unauthorized request accepted: {response.status}')
        except urllib.error.HTTPError as error:
            assert error.code == 409
            assert error.read(65537) == b'{"error":"transfer_rejected"}'
            results[mode] = error.code
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('prepare', 'lose', 'retry', 'snapshot', 'unauthorized'))
    parser.add_argument('--side', choices=('iaia', 'vps'))
    args = parser.parse_args()
    if args.action == 'prepare':
        result = prepare()
    elif args.action == 'snapshot':
        if args.side is None:
            parser.error('--side is required for snapshot')
        result = snapshot(args.side)
    elif args.action == 'unauthorized':
        result = unauthorized()
    else:
        started_at = int(time.time())
        with connect('iaia') as connection:
            try:
                sent = send(connection, 'http://api:8000', lose_response=args.action == 'lose')
            except ConnectionError as error:
                if args.action != 'lose' or str(error) != 'Injected lost response after receiver HTTP status':
                    raise
                result = {'attempts': 1, 'http_response_discarded_before_body_read': True, 'sender_ack_written': False}
            else:
                assert args.action == 'retry' and sent
                result = {'attempts': 1, 'authenticated_ack_committed': True}
        result['started_at'] = started_at
        result['completed_at'] = int(time.time())
    print(json.dumps(result, default=str, sort_keys=True))


if __name__ == '__main__':
    main()
