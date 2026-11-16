"""Verify sanitized B2.2 checkpoints without credentials or database access."""
import argparse
from datetime import datetime
import json
from pathlib import Path


def verify(directory):
    """Compare committed checkpoints and return the preserved receipt identity."""
    if not isinstance(directory, Path) or not directory.is_dir():
        raise ValueError('Expected replay evidence directory')
    def read(name):
        return json.loads((directory / (name + '.json')).read_text())
    before_i, before_v = read('before-iaia'), read('before-vps')
    lost_i, lost_v = read('lost-iaia'), read('lost-vps')
    after_i, after_v = read('retried-iaia'), read('retried-vps')
    for state in (before_i, before_v, lost_i, lost_v, after_i, after_v):
        assert state['durability'] == {'fsync': 'on', 'synchronous_commit': 'on'}
    assert lost_v == read('unauthorized-vps') == after_v
    assert read('unauthorized') == {'expired': 409, 'wrong_signature': 409}
    assert read('lost')['http_response_discarded_before_body_read'] is True
    assert read('retried')['authenticated_ack_committed'] is True
    assert read('lost')['attempts'] == read('retried')['attempts'] == 1
    assert lost_i['outbox'][:-1] == before_i['outbox'] == after_i['outbox'][:-1]
    pending, complete = lost_i['outbox'][-1], after_i['outbox'][-1]
    prepared = read('prepared')
    assert {key: prepared[key] for key in ('sequence', 'message_id', 'envelope_digest')} == dict(zip(('sequence', 'message_id', 'envelope_digest'), pending[:3]))
    assert lost_i['lane'][0] == [before_i['lane'][0][0], before_i['lane'][0][1] + 1]
    assert prepared['revision'] == lost_i['results'][-1][1]
    assert pending[:3] == complete[:3] and pending[3:] == [None, None]
    assert complete[3] == lost_v['inbox'][-1][3] and complete[4] is not None
    assert lost_i['results'][:-1] == before_i['results']
    assert after_i['results'] == lost_i['results'] and after_i['lane'] == lost_i['lane']
    assert lost_v['inbox'][:-1] == before_v['inbox']
    assert lost_v['revisions'][:-1] == before_v['revisions']
    assert len(lost_v['projection']) == len(before_v['projection']) == 1
    assert lost_v['projection'][0][:3] == [before_v['projection'][0][0], before_v['projection'][0][1] + 1, 'current']
    assert lost_v['lane'][0] == [before_v['lane'][0][0], before_v['lane'][0][1] + 1, 0]
    assert pending[0] == lost_v['lane'][0][1]
    assert pending[1:3] == lost_v['inbox'][-1][1:3]
    assert read('retried')['started_at'] >= int(datetime.fromisoformat(lost_v['inbox'][-1][4]).timestamp())
    return {'message_id': pending[1], 'envelope_digest': pending[2],
            'receipt_id': complete[3]['receipt_id'], 'durable_commit_id': complete[3]['durable_commit_id'],
            'delivery_attempts': 2, 'unauthorized_attempts': 2, 'current_cards': 1}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    print('PASS: ' + json.dumps(verify(args.directory), sort_keys=True))
