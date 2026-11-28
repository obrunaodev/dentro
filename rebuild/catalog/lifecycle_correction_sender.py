"""Qualify a detached correction only from adjacent approved iaia lifecycle rows."""

from rebuild.events.act_snapshots_evidence import act_key
from rebuild.events.gazette_correction import supersedes

from rebuild.catalog.lifecycle_wire import VERSION, public_snapshot, validate_envelope
from rebuild.delivery.contract import ContractError, digest


def correction_witness(connection, message):
    """Return no witness for ordinary delivery or one exact approved replacement witness."""
    if message['schema_version'] != VERSION or message['payload']['revision'] <= 1:
        return None
    contest, revision = (message['payload'][key] for key in ('contest_id', 'revision'))
    with connection.transaction():
        rows = connection.execute('''SELECT s.snapshot,o.envelope,o.envelope_digest
            FROM public.dentro_iaia_official_act_snapshot s
            JOIN public.dentro_iaia_official_act_outbox o USING (contest_id,revision)
            WHERE contest_id=%s AND revision IN (%s,%s) ORDER BY revision''',
            (contest, revision - 1, revision)).fetchall()
    if len(rows) != 2:
        raise ContractError('A lifecycle delivery requires adjacent approved outbox revisions')
    for snapshot, envelope, fingerprint in rows:
        validate_envelope(envelope)
        if digest(envelope) != fingerprint or public_snapshot(snapshot) != envelope['payload']:
            raise ContractError('Stored lifecycle correction predecessor differs from its signed envelope')
    (before, previous, _), (after, transmitted, _) = rows
    if transmitted != message:
        raise ContractError('Correction review must bind the exact stored outgoing envelope')
    ordinary = {act_key(act['identity']): act for act in before['acts']}
    changes = [(act, ordinary[act_key(act['identity'])]) for act in after['acts']
               if act_key(act['identity']) in ordinary and _publication_changed(ordinary[act_key(act['identity'])], act)]
    if not changes:
        return None
    if len(changes) != 1 or not supersedes(*changes[0]):
        raise ContractError('Lifecycle changes lack one independently verified correction')
    replacement, prior = changes[0]
    return {'previous_payload_digest': previous['payload_digest'], 'act_key': act_key(prior['identity']),
            'before_document': prior['source']['document_digest'], 'after_document': replacement['source']['document_digest'],
            'before_publication': prior['published_on'], 'after_publication': replacement['published_on']}


def _publication_changed(prior, after):
    return ((prior['published_on'], prior['source']['document_digest'])
            != (after['published_on'], after['source']['document_digest']))
