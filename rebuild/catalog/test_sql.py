"""Exercise real PG transactions on rolled-back unique fixtures; retain all existing rows."""
import argparse
import copy
import json
from pathlib import Path
import uuid

from rebuild.catalog.database import connect
from rebuild.catalog.publisher import enqueue_revision, publish
from rebuild.catalog.receiver import _apply_catalog
from rebuild.delivery.ordered_inbox import SequenceGap, _commit_attempt
from rebuild.catalog.wire import validate_envelope
from rebuild.delivery.contract import ContractError, digest




def envelope(payload, sequence=1):
    return {'schema_version':'1.0.0','message_id':str(uuid.uuid4()),'kind':'catalog_revision',
            'subject':'iaia-transfer','audience':'vps-transfer','stream':'iaia-events',
            'sequence':sequence,'payload_digest':digest(payload),'payload':payload}


def rejected(operation, error):
    try:
        operation()
    except error:
        return
    raise AssertionError('Expected rejection did not occur')


def receiver_checks(connection, payload):
    def receive(connection, message, fail_before_commit=False):
        # This drill deliberately rolls back persistent fixtures. Production delivery owns its transaction.
        validate_envelope(message)
        return _commit_attempt(connection, message, _apply_catalog, fail_before_commit)

    base = connection.execute("SELECT cursor FROM dentro_app_transfer_lane WHERE stream='iaia-events'").fetchone()
    sequence = base[0] if base else 0
    before = connection.execute('SELECT count(*) FROM dentro_app_catalog_projection').fetchone()[0]
    inbox_before = connection.execute('SELECT count(*) FROM dentro_app_transfer_inbox').fetchone()[0]
    message = envelope(payload,sequence+1)
    rejected(lambda: receive(connection, message, fail_before_commit=True), RuntimeError)
    assert connection.execute('SELECT count(*) FROM dentro_app_catalog_projection').fetchone()[0] == before

    ack = receive(connection, message)

    assert receive(connection, message) == ack

    assert connection.execute('SELECT count(*) FROM dentro_app_transfer_inbox').fetchone()[0] == inbox_before+1

    conflict = copy.deepcopy(message); conflict['payload']['source_checked_at'] += 1
    conflict['payload_digest'] = digest(conflict['payload'])
    rejected(lambda: receive(connection, conflict), ContractError)
    gap = envelope({**payload,'revision':2}, sequence+3)
    rejected(lambda: receive(connection, gap), SequenceGap)
    assert connection.execute('SELECT cursor FROM dentro_app_transfer_lane').fetchone()[0] == sequence+1

    withdrawn = {**payload, 'revision':2, 'state':'withdrawn', 'reason':'retired', 'facts':[]}
    receive(connection, envelope(withdrawn,sequence+2));
    projection = connection.execute('SELECT * FROM dentro_app_catalog_projection WHERE contest_id=%s', (payload['contest_id'],)).fetchone()
    stale_message = envelope(payload,sequence+3)
    stale_ack = receive(connection,stale_message)
    assert stale_ack['disposition']=='stale'
    assert receive(connection,stale_message) == stale_ack
    assert connection.execute('SELECT * FROM dentro_app_catalog_projection WHERE contest_id=%s', (payload['contest_id'],)).fetchone() == projection
    assert connection.execute('SELECT count(*) FROM dentro_app_catalog_revision WHERE contest_id=%s', (payload['contest_id'],)).fetchone()[0] == 2
    changed = {**payload, 'source_checked_at':payload['source_checked_at']+1}
    rejected(lambda:receive(connection,envelope(changed,sequence+4)),ContractError)
    assert connection.execute('SELECT cursor FROM dentro_app_transfer_lane').fetchone()[0] == sequence+3
    assert connection.execute('SELECT count(*) FROM dentro_app_transfer_inbox').fetchone()[0] == inbox_before+3

    assert connection.execute('SELECT state,revision FROM dentro_app_catalog_projection WHERE contest_id=%s', (payload['contest_id'],)).fetchone()==('withdrawn',2)

    print('PASS: actual PostgreSQL receiver savepoint rollback, saved ACK replay, conflict/gap rejection and stale withdrawal floor')


def sender_checks(connection, payload):
    lane = connection.execute("SELECT allocated FROM dentro_iaia_transfer_lane WHERE stream='iaia-events'").fetchone()
    allocated = lane[0] if lane else 0
    before = connection.execute('SELECT count(*) FROM dentro_iaia_catalog_result').fetchone()[0]
    outbox_before = connection.execute('SELECT count(*) FROM dentro_iaia_transfer_outbox').fetchone()[0]
    rejected(lambda: publish(connection,payload,'SYNTHETIC',fail_before_commit=True),RuntimeError)
    assert connection.execute('SELECT count(*) FROM dentro_iaia_catalog_result').fetchone()[0]==before

    message=publish(connection,payload,'SYNTHETIC');
    assert message['sequence']==allocated+1
    assert publish(connection,payload,'SYNTHETIC') is None

    assert connection.execute('SELECT allocated FROM dentro_iaia_transfer_lane').fetchone()[0]==allocated+1
    assert connection.execute('SELECT count(*) FROM dentro_iaia_transfer_outbox').fetchone()[0]==outbox_before+1

    rejected(lambda:publish(connection,payload,'official'),ValueError)
    rejected(lambda:publish(connection,{**payload,'revision':3},'SYNTHETIC'),ValueError)
    rejected(lambda:enqueue_revision(connection,payload['contest_id'],2),ValueError)
    rejected(lambda:enqueue_revision(connection,payload['contest_id'],1,fail_before_commit=True),RuntimeError)
    with connection.transaction(force_rollback=True):
        connection.execute('UPDATE dentro_iaia_catalog_result SET payload_digest=%s WHERE contest_id=%s AND revision=1', ('0'*64,payload['contest_id']))
        rejected(lambda:enqueue_revision(connection,payload['contest_id'],1),ValueError)
    assert connection.execute('SELECT allocated FROM dentro_iaia_transfer_lane').fetchone()[0]==allocated+1
    assert connection.execute('SELECT count(*) FROM dentro_iaia_transfer_outbox').fetchone()[0]==outbox_before+1
    withdrawn = {**payload, 'revision':2, 'state':'withdrawn', 'reason':'retired', 'facts':[]}
    withdrawal = publish(connection,withdrawn,'SYNTHETIC')
    old = enqueue_revision(connection,payload['contest_id'],1)
    assert old['message_id'] not in (message['message_id'],withdrawal['message_id'])
    assert old['sequence']==allocated+3 and old['payload']==payload
    assert old['payload_digest']==message['payload_digest']
    assert connection.execute('SELECT count(*) FROM dentro_iaia_catalog_result').fetchone()[0]==before+2
    assert publish(connection,payload,'SYNTHETIC') is None
    rejected(lambda:publish(connection,{**payload,'source_checked_at':payload['source_checked_at']+1},'SYNTHETIC'),ValueError)
    assert connection.execute('SELECT allocated FROM dentro_iaia_transfer_lane').fetchone()[0]==allocated+3
    assert connection.execute('SELECT envelope FROM dentro_iaia_transfer_outbox WHERE message_id=%s',(message['message_id'],)).fetchone()[0]==message
    print('PASS: actual PostgreSQL result/outbox/sequence rollback, transaction effects and idempotent publication; non-synthetic input denied')
    print('PASS: historical source revision gets a fresh contiguous event without changing source history or normal publication rules')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--side',choices=('vps','iaia'),required=True)
    args=parser.parse_args()
    payload=json.loads(Path(__file__).with_name('synthetic.json').read_text())['payload']
    with connect(args.side) as connection:
        payload['contest_id'] = 'syn-test-' + uuid.uuid4().hex
        with connection.transaction(force_rollback=True):
            if args.side=='iaia': sender_checks(connection,payload)
            else: receiver_checks(connection,payload)
    print('PASS: unique test fixtures rolled back; persistent candidate fixtures unchanged')


if __name__=='__main__': main()
