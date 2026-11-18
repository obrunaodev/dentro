"""Apply signed lifecycle snapshots under the shared ordered receipt transaction."""

from psycopg.types.json import Jsonb

from rebuild.events.act_snapshots_evidence import act_key
from receiver import SequenceGap
from wire import ContractError


def apply_lifecycle(connection, message):
    """Version the canonical contest; reject an unrelated beneficiary or rewritten act."""
    payload = message['payload']
    contest, revision = payload['contest_id'], payload['revision']
    fingerprint = message['payload_digest']
    latest = connection.execute('''SELECT revision,payload FROM public.dentro_app_official_lifecycle_revision
        WHERE contest_id=%s ORDER BY revision DESC LIMIT 1''', (contest,)).fetchone()
    current = latest[0] if latest else 0
    if revision <= current:
        prior = connection.execute('''SELECT payload_digest FROM public.dentro_app_official_lifecycle_revision
            WHERE contest_id=%s AND revision=%s''', (contest, revision)).fetchone()
        if prior is None or prior[0] != fingerprint:
            raise ContractError('Conflicting lifecycle revision')
        return 'stale'
    if revision != current + 1:
        raise SequenceGap('Official lifecycle revision gap')
    if latest is not None:
        previous = latest[1]
        if (previous['beneficiary']['institution_id'] != payload['beneficiary']['institution_id']
                or not _extends_history(previous['acts'], payload['acts'])):
            raise ContractError('Lifecycle revision would rewrite the documented history')
    connection.execute('''INSERT INTO public.dentro_app_official_lifecycle_revision
        (contest_id,revision,payload_digest,payload,message_id) VALUES (%s,%s,%s,%s,%s)''',
        (contest, revision, fingerprint, Jsonb(payload), message['message_id']))
    return 'applied'



def _extends_history(previous, current):
    by_key = {act_key(act['identity']): act for act in current}
    for act in previous:
        successor = by_key.get(act_key(act['identity']))
        if successor is None:
            return False
        if (successor['source']['document_digest'] != act['source']['document_digest']
                or successor['published_on'] != act['published_on'] or successor['lifecycle'] != act['lifecycle']
                or not {act_key(ref) for ref in act['references']} <= {act_key(ref) for ref in successor['references']}):
            return False
    return True
