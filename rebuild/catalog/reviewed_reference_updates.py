"""Publish bounded batches of completed DOU reference reviews on iaia."""

from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled

from rebuild.extraction.queue import StaleWork
from rebuild.listings.store import StalePage
from rebuild.institutions.sync import boundary
from rebuild.catalog.official_publisher import enqueue_initial_official_reference


_LOCK = 1313017
_CANDIDATES = '''SELECT o.created_at,o.association_id,o.contest_id,o.opening_proof_id,o.role_proof_id
    FROM public.dentro_iaia_offering o
    WHERE (o.created_at,o.association_id)>(%s,%s) AND o.created_at<=%s AND o.regime_proof_id IS NULL
    ORDER BY o.created_at,o.association_id LIMIT %s'''
_READY = '''SELECT NOT EXISTS (SELECT 1 FROM public.dentro_iaia_official_outbox WHERE contest_id=%s)
    AND NOT EXISTS (SELECT 1 FROM public.dentro_iaia_replacement_outbox WHERE contest_id=%s)
    AND EXISTS (SELECT 1 FROM public.dentro_iaia_opening_act WHERE opening_proof_id=%s)'''


def _batch(connection, limit):
    with connection.transaction():
        connection.execute('''INSERT INTO public.dentro_iaia_reviewed_reference_cursor (singleton)
            VALUES (true) ON CONFLICT DO NOTHING''')
        created,association,ceiling,due = connection.execute('''SELECT after_created_at::text,after_association,
            until_created_at,next_cycle_at<=clock_timestamp()
            FROM public.dentro_iaia_reviewed_reference_cursor WHERE singleton''').fetchone()
        if not due:
            return None
        if ceiling is None:
            # Even if reviews keep arriving, revisit old associations whose opening act was assigned later.
            ceiling, = connection.execute('''UPDATE public.dentro_iaia_reviewed_reference_cursor
                SET until_created_at=clock_timestamp() WHERE singleton RETURNING until_created_at''').fetchone()
        rows = connection.execute(_CANDIDATES,(created,association,ceiling,limit)).fetchall()
        if not rows:
            connection.execute('''UPDATE public.dentro_iaia_reviewed_reference_cursor SET
                after_created_at='-infinity',after_association=repeat('0',64),until_created_at=NULL,
                next_cycle_at=clock_timestamp()+interval '5 minutes' WHERE singleton''')
        return rows


def _publish_one(connection, contest, opening, role):
    ready, = connection.execute(_READY,(contest,contest,opening)).fetchone()
    if not ready:
        return {'status':'skipped'}
    try:
        outcome = enqueue_initial_official_reference(connection,contest,opening,role)
    except (StaleWork,StalePage):
        return {'status':'awaiting_current_review'}
    except (ValueError,DeadlockDetected,LockNotAvailable,QueryCanceled) as error:
        return {'status':'validation_error','error_type':type(error).__name__}
    if 'sequence' in outcome:
        return {'status':'revision_queued','sequence':outcome['sequence']}
    return {'status':'pending','reason':outcome['reason']}


def publish_once(connection, *, limit=8):
    """Resume one bounded sweep of reviewed native associations under a session lock."""
    boundary(connection)
    if type(limit) is not int or not 1<=limit<=32 or not connection.autocommit:
        raise ValueError('A bounded reviewed-reference slice with autocommit is required')
    locked, = connection.execute('SELECT pg_try_advisory_lock(%s)',(_LOCK,)).fetchone()
    if not locked:
        return {'status':'busy'}
    try:
        rows = _batch(connection,limit)
        if rows is None:
            return {'status':'waiting'}
        if not rows:
            return {'status':'cycle_complete'}
        outcomes = []
        for created,association,contest,opening,role in rows:
            outcome = _publish_one(connection,contest,opening,role)
            outcomes.append({'association_id':association,**outcome})
            connection.execute('''UPDATE public.dentro_iaia_reviewed_reference_cursor SET
                after_created_at=%s,after_association=%s WHERE singleton''',(created,association))
        return {'status':'checked','references':outcomes}
    finally:
        if not connection.closed:
            connection.execute('SELECT pg_advisory_unlock(%s)',(_LOCK,))
