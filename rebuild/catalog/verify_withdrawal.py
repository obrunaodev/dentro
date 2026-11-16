"""Verify sanitized committed B2.3 withdrawal and historical-arrival checkpoints."""
import argparse
import json
from pathlib import Path


def verify(directory):
    """Prove fresh stale transport receipts preserve the complete withdrawal projection and history."""
    if not isinstance(directory, Path) or not directory.is_dir():
        raise ValueError('Expected withdrawal evidence directory')
    def read(name):
        return json.loads((directory / (name+'.json')).read_text())
    stages = ('before','withdrawn','pending','stale','rejected')
    sender = {stage:read(stage+'-iaia') for stage in stages}
    receiver = {stage:read(stage+'-vps') for stage in stages}
    api = {stage:read(stage+'-api') for stage in stages}
    for state in (*sender.values(), *receiver.values()):
        assert state['durability'] == {'fsync':'on','synchronous_commit':'on'}
    before_i, before_v = sender['before'], receiver['before']
    withdrawn_i, withdrawn_v = sender['withdrawn'], receiver['withdrawn']
    pending_i, stale_i = sender['pending'], sender['stale']
    stale_v = receiver['stale']
    withdrawal, historical = read('withdrawal'), read('historical')
    contest = withdrawal['contest_id']
    assert historical['contest_id'] == contest
    assert withdrawal['historical_revision'] == historical['revision'] == withdrawal['revision']-1
    assert len(before_v['projection']) == len(withdrawn_v['projection']) == 1
    assert before_v['projection'][0][:3] == [contest,historical['revision'],'current']
    assert withdrawn_v['projection'][0][:3] == [contest,withdrawal['revision'],'withdrawn']
    assert len(api['before']['items']) == 1 and api['before']['items'][0]['id'] == contest
    for stage in stages[1:]:
        assert api[stage] == {'items':[], 'next_cursor':None, 'limit':30, 'fixture_only':True}
    assert all(row[3] is not None and row[4] is not None for row in before_i['outbox'])
    for state in sender.values():
        assert state['source_payloads_validated'] == len(state['results'])
        assert len(state['outbox_created_at']) == len(state['outbox'])
    assert withdrawn_i['outbox_created_at'][:-1] == before_i['outbox_created_at']
    assert pending_i['outbox_created_at'][:-1] == withdrawn_i['outbox_created_at']
    assert pending_i['outbox_created_at'] == stale_i['outbox_created_at']
    assert withdrawn_i['outbox'][:-1] == before_i['outbox']
    assert pending_i['outbox'][:-1] == withdrawn_i['outbox'] == stale_i['outbox'][:-1]
    assert pending_i['outbox'][-1][3:] == [None,None]
    assert pending_i['outbox'][-1][:3] == stale_i['outbox'][-1][:3]
    assert withdrawn_i['results'] == pending_i['results'] == stale_i['results']
    original_results = {(row[0],row[1]):row for row in before_i['results']}
    new_results = {(row[0],row[1]):row for row in stale_i['results']}
    assert all(new_results[key] == row for key,row in original_results.items())
    assert set(new_results)-set(original_results) == {(contest,withdrawal['revision'])}
    assert historical['payload_digest'] == original_results[(contest,historical['revision'])][2]
    assert withdrawn_v == receiver['pending']
    assert withdrawn_v['projection'] == stale_v['projection']
    assert withdrawn_v['revisions'] == stale_v['revisions']
    assert withdrawn_v['inbox'][:-1] == before_v['inbox']
    assert stale_v['inbox'][:-1] == withdrawn_v['inbox']
    assert withdrawn_v['revisions'][:-1] == before_v['revisions']
    for metadata,row,receipt,disposition in (
            (withdrawal, withdrawn_i['outbox'][-1], withdrawn_v['inbox'][-1], 'applied'),
            (historical, stale_i['outbox'][-1], stale_v['inbox'][-1], 'stale')):
        assert row[:3] == [metadata[key] for key in ('sequence','message_id','envelope_digest')]
        assert row[1:3] == receipt[1:3]
        assert row[3] == receipt[3] and row[4] is not None
        assert receipt[3]['disposition'] == disposition
    assert len({row[1] for row in stale_i['outbox']}) == len(stale_i['outbox'])
    base = before_i['lane'][0][1]
    assert withdrawal['sequence'] == base+1 and historical['sequence'] == base+2
    assert before_v['lane'][0][1:] == [base,0]
    assert withdrawn_i['lane'][0][1] == withdrawn_v['lane'][0][1] == base+1
    assert pending_i['lane'][0][1] == stale_i['lane'][0][1] == base+2
    assert stale_v['lane'][0][1:] == [base+2,0]
    assert sender['rejected'] == stale_i and receiver['rejected'] == stale_v
    assert read('unauthorized') == {'expired':409,'wrong_signature':409}
    assert read('conflict')['status'] == 409 and read('conflict')['sequence'] == base+3
    assert read('conflict')['changed_payload_digest'] != historical['payload_digest']
    assert read('withdrawal-sent') == read('historical-sent') == {'authenticated_ack_committed':True,'attempts':1}
    return {'contest_id':contest,'withdrawal_revision':withdrawal['revision'],
            'historical_revision':historical['revision'],'withdrawal_message_id':withdrawal['message_id'],
            'historical_message_id':historical['message_id'], 'historical_sequence':historical['sequence'],
            'stale_receipt_id':stale_i['outbox'][-1][3]['receipt_id'],
            'stale_commit_id':stale_i['outbox'][-1][3]['durable_commit_id'],
            'current_cards':0,'delivery_attempts':2,'rejected_probes':3}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    args = parser.parse_args()
    print('PASS: '+json.dumps(verify(args.directory),sort_keys=True))
