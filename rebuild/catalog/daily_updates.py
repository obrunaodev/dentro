"""Reconcile published authority and deliver a bounded batch of ordered catalog updates."""

import argparse
from functools import partial
import json
import time

from psycopg import OperationalError
from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled

from rebuild.extraction.queue import StaleWork
from rebuild.institutions.sync import connect
from rebuild.listings.store import StalePage
from rebuild.institutions.sync import boundary
from rebuild.catalog.official_reconciliation import reconcile_authority_hold
from rebuild.catalog.replacement_publisher import enqueue_replacement, reconcile_replacement


_LOCK = 1313015
_CANDIDATES = '''SELECT sequence,kind,identity FROM (
    (SELECT sequence,'official' AS kind,contest_id::text AS identity
     FROM public.dentro_iaia_official_outbox o WHERE sequence>%s AND sequence<=%s
       AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_official_outbox n
                       WHERE n.contest_id=o.contest_id AND n.revision>o.revision)
       AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_official_withdrawal w WHERE w.reference_sequence=o.sequence)
       AND EXISTS (SELECT 1 FROM public.dentro_iaia_official_hold h WHERE h.review_proof_id=o.opening_proof_id
                   OR h.review_proof_id=o.role_proof_id
                   OR (h.source_key,h.listing_key,h.route_generation)=(o.source_key,o.listing_key,o.route_generation))
     ORDER BY sequence LIMIT %s)
    UNION ALL
    (SELECT sequence,'replacement' AS kind,proof_id::text AS identity
     FROM public.dentro_iaia_replacement_outbox o WHERE sequence>%s AND sequence<=%s
       AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_replacement_outbox n
                       WHERE n.contest_id=o.contest_id AND n.revision>o.revision)
     ORDER BY sequence LIMIT %s)
) candidates ORDER BY sequence LIMIT %s'''
_REVIEWED = '''SELECT p.created_at,p.proof_id FROM public.dentro_iaia_handoff_replacement_row p
    CROSS JOIN public.dentro_iaia_catalog_recheck_cursor c
    WHERE c.singleton AND (p.created_at,p.proof_id)>(c.after_reviewed_at,c.after_proof)
      AND p.created_at<=c.until_reviewed_at AND p.created_at>clock_timestamp()-interval '1 day'
      AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_replacement_outbox q
                      WHERE q.proof_id=p.proof_id AND q.variant='reviewed_replacement')
    ORDER BY p.created_at,p.proof_id LIMIT %s'''


def _batch(connection, limit):
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_catalog_recheck_cursor (singleton)
            VALUES (true) ON CONFLICT DO NOTHING''')
        cursor, ceiling, due = connection.execute('''SELECT after_sequence,until_sequence,next_cycle_at<=clock_timestamp()
            FROM public.dentro_iaia_catalog_recheck_cursor WHERE singleton''').fetchone()
        if not due:
            return None
        if ceiling is None:
            # A finite sweep revisits older references even while both streams keep receiving new work.
            ceiling, = connection.execute('''UPDATE public.dentro_iaia_catalog_recheck_cursor SET
                until_sequence=COALESCE((SELECT allocated FROM public.dentro_iaia_transfer_lane
                    WHERE stream='iaia-events'),0),until_reviewed_at=clock_timestamp()
                WHERE singleton RETURNING until_sequence''').fetchone()
        rows = connection.execute(_CANDIDATES, (cursor,ceiling,limit,cursor,ceiling,limit,limit)).fetchall()
        reviewed = connection.execute(_REVIEWED, (limit,)).fetchall()
        if not rows and not reviewed:
            connection.execute('''UPDATE public.dentro_iaia_catalog_recheck_cursor SET after_sequence=0,
                after_reviewed_at='-infinity',after_proof=repeat('0',64),
                until_sequence=NULL,until_reviewed_at=NULL,
                next_cycle_at=clock_timestamp()+interval '5 minutes',updated_at=clock_timestamp() WHERE singleton''')
    return rows,reviewed


def _reconcile_one(connection, sequence, kind, identity):
    operation = reconcile_authority_hold if kind == 'official' else reconcile_replacement
    result = {'reference_sequence':sequence,'kind':kind}
    try:
        outcome = operation(connection, identity)
    except (ValueError, DeadlockDetected, LockNotAvailable, QueryCanceled) as error:
        # Advance past a broken proof, then retry it on the next cycle. Never use
        # an unverified error as the reason to publish a withdrawal.
        return {**result,'status':'validation_error','error_type':type(error).__name__}
    if 'schema_version' in outcome:
        if outcome['sequence']==sequence:
            return {**result,'status':'awaiting_current_review'}
        status = 'revision_queued' if outcome['payload']['variant']=='reviewed_replacement' else 'hold_queued'
        return {**result,'status':status,'sequence':outcome['sequence']}
    return {**result,'status':outcome['status']}


def _publish_reviewed(connection, rows):
    outcomes = []
    for created,proof in rows:
        try:
            outcome = {'status':'revision_queued','sequence':enqueue_replacement(connection,proof)['sequence']}
        except (StaleWork,StalePage):
            outcome = {'status':'awaiting_current_review'}
        except (ValueError,DeadlockDetected,LockNotAvailable,QueryCanceled) as error:
            outcome = {'status':'validation_error','error_type':type(error).__name__}
        outcomes.append({'proof_id':proof,**outcome})
        connection.execute('''UPDATE public.dentro_iaia_catalog_recheck_cursor SET after_reviewed_at=%s,
            after_proof=%s,updated_at=clock_timestamp() WHERE singleton''', (created,proof))
    return outcomes


def reconcile_once(connection, *, limit=8):
    """Resume one short sweep slice under an isolated, crash-released session lock."""
    boundary(connection)
    if type(limit) is not int or not 1 <= limit <= 32 or not connection.autocommit:
        raise ValueError('A bounded reconciliation slice with autocommit is required')
    locked, = connection.execute('SELECT pg_try_advisory_lock(%s)', (_LOCK,)).fetchone()
    if not locked:
        return {'status':'busy'}
    try:
        batch = _batch(connection,limit)
        if batch is None:
            return {'status':'waiting'}
        rows,reviewed = batch
        if not rows and not reviewed:
            return {'status':'cycle_complete'}
        outcomes = []
        for sequence,kind,identity in rows:
            outcomes.append(_reconcile_one(connection,sequence,kind,identity))
            connection.execute('''UPDATE public.dentro_iaia_catalog_recheck_cursor SET after_sequence=%s,
                updated_at=clock_timestamp() WHERE singleton''', (sequence,))
        return {'status':'checked','references':outcomes,'reviewed':_publish_reviewed(connection,reviewed)}
    finally:
        if not connection.closed:
            connection.execute('SELECT pg_advisory_unlock(%s)', (_LOCK,))


def deliver_once(connection, endpoint, *, limit=8):
    """Drain successive catalog heads until a real empty or blocked boundary."""
    from rebuild.catalog.publisher import send_mixed_once

    if type(limit) is not int or not 1 <= limit <= 32:
        raise ValueError('A bounded delivery slice is required')
    results = []
    for _ in range(limit):
        result = send_mixed_once(connection,endpoint)
        results.append(result)
        if result['status'] not in ('acknowledged','duplicate'):
            break
    return {'status':results[-1]['status'],'delivery':results}


def onboard_once(connection, endpoint):
    """Activate one signed scope batch before the daily reader claims its roots."""
    from rebuild.catalog.auth import credential
    from rebuild.accounts.scope_feed import poll
    from rebuild.listings.pilot_schedule import ROOTS, PROFILES
    from rebuild.listings.scope_onboarding import activate, cursor

    position = cursor(connection)
    rows = poll(endpoint, position, credential)
    today = connection.execute("SELECT (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date").fetchone()[0]
    return {'status': 'checked', 'scopes': activate(connection, rows, ROOTS, PROFILES, today)}


def main():
    """Run one isolated worker slice, or poll automatically until stopped."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('reconcile','deliver','references','onboard'))
    parser.add_argument('--interval',type=int,choices=range(15,601),metavar='15–600')
    parser.add_argument('--endpoint',choices=('http://api:8000','https://api:8000'))
    args = parser.parse_args()
    if (args.action in ('deliver','onboard')) != bool(args.endpoint):
        parser.error('Delivery and onboarding require an approved endpoint')
    operation = reconcile_once
    if args.action=='deliver':
        operation = partial(deliver_once,endpoint=args.endpoint)
    if args.action=='onboard':
        operation = partial(onboard_once,endpoint=args.endpoint)
    if args.action=='references':
        from rebuild.catalog.reviewed_reference_updates import publish_once

        operation = publish_once
    while True:
        try:
            with connect() as connection:
                result = operation(connection)
        except (ValueError,OSError,OperationalError,QueryCanceled) as error:
            if args.interval is None:
                raise
            result = {'status':'retry_next_poll','error_type':type(error).__name__}
        print(json.dumps(result,sort_keys=True),flush=True)
        if args.interval is None:
            return
        time.sleep(args.interval)


if __name__=='__main__':
    main()
