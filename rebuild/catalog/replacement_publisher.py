"""Enqueue a verified state replacement with the existing catalog lane."""

import argparse
import json
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.extraction.queue import StaleWork
from rebuild.institutions.sync import connect
from rebuild.listings.store import StalePage
from rebuild.institutions.sync import boundary
from rebuild.catalog.official_publisher import _lane
from rebuild.catalog.replacement_wire import AMENDMENT_PAGES, VERSION, validate_envelope, validate_payload, validate_restoration
from rebuild.catalog.reviewed_reference_scope import lock_reference_scope
from rebuild.delivery.contract import DIGEST, check, digest


def _scope(proof):
    return {'kind':'offering','act_id':proof['opening_act_id'],'offering_id':proof['offering_id']}


def _store(connection, proof_id, payload, sequence):
    envelope = {'schema_version':VERSION,'message_id':str(uuid4()),'kind':'catalog_revision',
                'subject':'iaia-transfer','audience':'vps-transfer','stream':'iaia-events',
                'sequence':sequence,'payload_digest':digest(payload),'payload':payload}
    validate_envelope(envelope)
    connection.execute('''INSERT INTO public.dentro_iaia_replacement_outbox
        (sequence,message_id,contest_id,revision,proof_id,variant,envelope,envelope_digest)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
        (sequence,envelope['message_id'],payload['contest_id'],payload['revision'],proof_id,
         payload['variant'],Jsonb(envelope),digest(envelope)))
    connection.execute("UPDATE public.dentro_iaia_transfer_lane SET allocated=%s WHERE stream='iaia-events'",(sequence,))
    return envelope


def _checked(row):
    sequence, identity, envelope, checksum = row
    validate_envelope(envelope)
    if (digest(envelope),envelope['sequence'],envelope['message_id'])!=(checksum,sequence,str(identity)):
        raise ValueError('Replacement outbox disagrees with immutable signed envelope')
    return envelope


def _last(connection, contest):
    return connection.execute('''SELECT sequence,message_id,envelope,envelope_digest
        FROM public.dentro_iaia_replacement_outbox WHERE contest_id=%s
        ORDER BY revision DESC LIMIT 1''',(contest,)).fetchone()


def _next_revision(connection, payload, previous):
    revised = {**payload, 'revision':previous['revision']+1}
    if previous['variant'] == 'replacement_hold':
        row = connection.execute('''SELECT sequence,message_id,envelope,envelope_digest
            FROM public.dentro_iaia_replacement_outbox WHERE contest_id=%s AND revision=%s''',
            (payload['contest_id'],previous['reference_revision'])).fetchone()
        if row is None:
            raise ValueError('Replacement hold is missing its saved reference')
        validate_restoration(revised,previous,_checked(row)['payload'])
    elif (previous['effective_scope'] != payload['effective_scope']
            or previous['replacement']['amendment']['published_on'] > payload['replacement']['amendment']['published_on']):
        raise ValueError('Replacement revision would regress or rebind its source scope')
    return revised


def _reviewed_packet(proof):
    # The full page geometry stays in the iaia ledger. The wire keeps the
    # origin bindings and page references needed to read the replacement.
    citations = dict(proof['citations'])
    for source in ('employer','organizer'):
        citation = citations[source]
        citations[source] = {**citation,'pages':{name:citation['pages'][name] for name in AMENDMENT_PAGES}}
    return {**proof,'citations':citations}


def _enqueue(connection, proof):
    contest, proof_id = proof['contest_id'],proof['proof_id']
    lock_reference_scope(connection,contest)
    edition_table, = connection.execute(
        "SELECT to_regclass('public.dentro_iaia_daily_edition_outbox') IS NOT NULL").fetchone()
    if edition_table and connection.execute('''SELECT 1 FROM public.dentro_iaia_daily_edition_outbox
        WHERE contest_id=%s LIMIT 1''',(contest,)).fetchone():
        return {'status':'pending','contest_id':contest,'reason':'full_edital_authority_already_published'}
    scope = _scope(proof)
    payload = {'variant':'reviewed_replacement','contest_id':contest,'effective_scope':scope,
               'replacement':_reviewed_packet(proof),'revision':1}
    validate_payload(payload)
    sequence = _lane(connection)+1
    prior = connection.execute('''SELECT sequence,message_id,envelope,envelope_digest
        FROM public.dentro_iaia_replacement_outbox WHERE proof_id=%s AND variant='reviewed_replacement' ''',
        (proof_id,)).fetchone()
    if prior is not None:
        saved = _checked(prior)
        if saved['payload'] != {**payload,'revision':saved['payload']['revision']}:
            raise ValueError('Reviewed replacement differs from its earlier revision')
        return saved
    old = _last(connection,contest)
    if old is not None:
        payload = _next_revision(connection,payload,_checked(old)['payload'])
    elif connection.execute('SELECT 1 FROM public.dentro_iaia_official_outbox WHERE contest_id=%s LIMIT 1',
                            (contest,)).fetchone():
        raise ValueError('An existing official reference uses a distinct authority family')
    return _store(connection,proof_id,payload,sequence)


def enqueue_replacement(connection, proof_id):
    """Recheck and enqueue the exact current reviewed replacement atomically."""
    from rebuild.catalog.replacement_row_store import with_replacement_row

    return with_replacement_row(connection,proof_id,_enqueue)


def _enqueue_successor(connection, successor, prior_id):
    lock_reference_scope(connection,successor['contest_id'])
    _lane(connection)
    row = _last(connection,successor['contest_id'])
    if row is None:
        raise StaleWork('The exact preceding reference was never published')
    head = _checked(row)['payload']
    if head['variant']=='replacement_hold':
        current = head['proof_id']
    else:
        current = head['replacement']['proof_id']
    if current!=prior_id:
        raise StaleWork('The preceding reference no longer heads the replacement lane')
    return _enqueue(connection,successor)


def reconcile_replacement(connection, proof_id):
    """Refresh the exact current head from a verified successor, or hold its stale authority."""
    from rebuild.catalog.replacement_row_store import renew_replacement_row, with_replacement_row

    boundary(connection)
    check(proof_id,DIGEST)
    try:
        return renew_replacement_row(connection,proof_id,
                                     lambda db,proof:_enqueue_successor(db,proof,proof_id))
    except (StaleWork, StalePage):
        pass
    try:
        return with_replacement_row(connection,proof_id,lambda _connection, _proof: {'status':'current'})
    except (StaleWork, StalePage):
        pass
    with connection.transaction():
        sequence = _lane(connection)+1
        prior = connection.execute('''SELECT sequence,message_id,envelope,envelope_digest
            FROM public.dentro_iaia_replacement_outbox WHERE proof_id=%s AND variant='reviewed_replacement' ''',
            (proof_id,)).fetchone()
        if prior is None:
            return {'status':'unpublished'}
        reference = _checked(prior)['payload']
        last = _checked(_last(connection,reference['contest_id']))
        previous = last['payload']
        if previous['variant']=='replacement_hold' and previous['proof_id']==proof_id:
            return last
        if previous!=reference:
            return {'status':'superseded'}
        hold = {'variant':'replacement_hold','contest_id':reference['contest_id'],
                'effective_scope':reference['effective_scope'],'revision':reference['revision']+1,
                'proof_id':proof_id,'reference_revision':reference['revision'],'reference_payload_digest':digest(reference)}
        return _store(connection,proof_id,hold,sequence)


def main():
    """Enqueue or recheck the signed projection for a reviewed replacement proof."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('enqueue','reconcile'))
    parser.add_argument('--proof',required=True)
    args = parser.parse_args()
    operation = enqueue_replacement if args.action=='enqueue' else reconcile_replacement
    with connect() as connection:
        result = operation(connection,args.proof)
    print(json.dumps(result,ensure_ascii=False,allow_nan=False,sort_keys=True))


if __name__=='__main__':
    main()
