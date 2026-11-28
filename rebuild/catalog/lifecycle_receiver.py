"""Apply signed lifecycle snapshots under the shared ordered receipt transaction."""

from urllib.parse import urlsplit

from psycopg.types.json import Jsonb

from rebuild.events.act_snapshots_evidence import act_key, preserves_homologation
from rebuild.delivery.ordered_inbox import SequenceGap
from rebuild.delivery.contract import ContractError


def apply_lifecycle(connection, message, *, correction=None):
    """Version the canonical contest; reject an unrelated beneficiary or rewritten act."""
    payload = message['payload']
    contest, revision = payload['contest_id'], payload['revision']
    fingerprint = message['payload_digest']
    latest = connection.execute('''SELECT revision,payload,payload_digest FROM public.dentro_app_official_lifecycle_revision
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
                or not _extends_history(previous['acts'], payload['acts'], latest[2], correction)):
            raise ContractError('Lifecycle revision would rewrite the documented history')
    connection.execute('''INSERT INTO public.dentro_app_official_lifecycle_revision
        (contest_id,revision,payload_digest,payload,message_id) VALUES (%s,%s,%s,%s,%s)''',
        (contest, revision, fingerprint, Jsonb(payload), message['message_id']))
    for act in payload['acts']:
        for member in act['facts'].get('collective_authorizations', ()):
            row = connection.execute('''INSERT INTO public.dentro_app_collective_authorization AS previous
                (act_key,identity,parent_id) VALUES (%s,%s,%s)
                ON CONFLICT (act_key) DO UPDATE SET parent_id=previous.parent_id
                  WHERE previous.parent_id=excluded.parent_id AND previous.identity=excluded.identity
                RETURNING parent_id''', (act_key(member),Jsonb(member),contest)).fetchone()
            if row is None:
                raise ContractError('Collective authorization has a conflicting opening')
    return 'applied'



def _extends_history(previous, current, previous_digest, correction):
    by_key = {act_key(act['identity']): act for act in current}
    corrected = False
    for act in previous:
        key = act_key(act['identity'])
        successor = by_key.get(key)
        if successor is not None:
            findings = successor['facts'].get('collective_authorization_evidence', ())
            if any(item not in findings for item in act['facts'].get('collective_authorization_evidence', ())):
                return False
        if (successor is None or successor['lifecycle'] != act['lifecycle'] or not preserves_homologation(act, successor)
                or not {act_key(ref) for ref in act['references']} <= {act_key(ref) for ref in successor['references']}
                or not set(map(act_key, act['facts'].get('collective_authorizations', ())))
                       <= set(map(act_key, successor['facts'].get('collective_authorizations', ())))):
            return False
        if (successor['source']['document_digest'] != act['source']['document_digest']
                or successor['published_on'] != act['published_on']):
            if corrected or not _qualified_correction(act, successor, key, previous_digest, correction):
                return False
            corrected = True
    return corrected == (correction is not None)


def _qualified_correction(before, after, key, previous_digest, proof):
    return (before['lifecycle'] in ('authorized', 'preparatory')
            and before['beneficiary'] == after['beneficiary']
            and before['source']['url'] != after['source']['url']
            and all(urlsplit(act['source']['url']).netloc == 'www.in.gov.br' for act in (before, after))
            and after['published_on'] >= before['published_on']
            and proof == {'previous_payload_digest': previous_digest, 'act_key': key,
                          'before_document': before['source']['document_digest'],
                          'after_document': after['source']['document_digest'],
                          'before_publication': before['published_on'],
                          'after_publication': after['published_on']})
