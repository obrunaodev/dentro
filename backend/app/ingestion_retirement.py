"""Retire bounded legacy work with an exact, durable cancellation manifest."""
import json
import time

from .ingestion_routes import RouteChanged, _lock_routes, job_route_ids
from .ingestion_storage import encode, identifier, transaction
from .repository import LocalRepository


DOMAINS = ('catalog-publication', 'shared-resources')


def _legacy_job_filter(db, kinds=None):
    """Select legacy shared-processing kinds without consuming payload bodies."""
    if kinds is None:
        kinds = [row['kind'] for row in db.execute('SELECT DISTINCT kind FROM worker_jobs ORDER BY kind').fetchall()
                 if not row['kind'].startswith('ingestion_') and set(job_route_ids(row['kind'], {})) & set(DOMAINS)]
    if not kinds:
        return '1=0', ()
    protocol = LocalRepository._json_field(db, 'payload', '_ingestion_fence', 'protocol')
    return ("kind IN (" + ','.join('?' for _ in kinds) + ") AND COALESCE(" + protocol + ",'legacy')='legacy'",
            tuple(kinds))


def retire_jobs(repo, migration_id, reason, batch_size=100):
    """Journal and cancel one cursor batch after both ownership domains are paused."""
    identifier(migration_id)
    if (not isinstance(reason, str) or not reason.strip() or len(reason) > 1000
            or type(batch_size) is not int or not 1 <= batch_size <= 1000):
        raise ValueError('Invalid retirement reason or batch size')
    key, now = 'jobs:' + migration_id, int(time.time())
    identifier(key)
    with transaction(repo) as db:
        _lock_routes(db, DOMAINS)
        routes = {}
        for domain in DOMAINS:
            row = db.execute('SELECT mode,epoch FROM ingestion_routes WHERE id=?', (domain,)).fetchone()
            if row is None or row['mode'] != 'paused':
                raise RouteChanged('Pause both shared-resources and catalog-publication before retiring jobs')
            routes[domain] = row['epoch']
        # Queue claiming commits independently of route checks. This short maintenance lock
        # prevents a new lease between the drain check and this batch's journal/cancellation.
        if hasattr(db, 'raw'):
            db.execute('LOCK TABLE worker_jobs IN SHARE ROW EXCLUSIVE MODE')
        predicate, args = _retirement_plan(db, key, routes, reason, now)
        active = db.execute("SELECT 1 FROM worker_jobs WHERE (" + predicate +
            ") AND state='running' AND lease_until>? LIMIT 1", (*args, now)).fetchone()
        if active is not None:
            raise ValueError('Legacy processing and publication leases must drain before retirement')
        return _retire_batch(db, key, predicate, args, reason, batch_size, now)


def _retirement_plan(db, key, routes, reason, now):
    db.execute('INSERT INTO ingestion_migrations VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING',
               (key, '', '{}', now, now))
    plan = db.execute('SELECT * FROM ingestion_retirement_plans WHERE migration_id=?', (key,)).fetchone()
    if plan is not None:
        if json.loads(plan['routes']) != routes or plan['reason'] != reason:
            raise RouteChanged('Retirement plan ownership or reason changed; use a new migration ID')
        return _legacy_job_filter(db, json.loads(plan['kinds']))
    predicate, kinds = _legacy_job_filter(db)
    db.execute('INSERT INTO ingestion_retirement_plans VALUES (?,?,?,?)',
               (key, json.dumps(kinds), encode(routes), reason))
    return predicate, kinds


def _retire_batch(db, key, predicate, args, reason, limit, now):
    suffix = ' FOR UPDATE' if hasattr(db, 'raw') else ''
    migration = db.execute('SELECT cursor,counts FROM ingestion_migrations WHERE id=?' + suffix, (key,)).fetchone()
    rows = db.execute('SELECT * FROM worker_jobs WHERE (' + predicate +
        ") AND state IN ('queued','running','dead') AND id>? ORDER BY id LIMIT ?" + suffix,
        (*args, migration['cursor'], limit)).fetchall()
    counts = json.loads(migration['counts'])
    manifest = [(key, row['id'], encode(dict(row)), reason, now) for row in rows]
    # Keep the same bounded transaction and locks, while pipelining database writes
    # instead of waiting for two individual round trips for every legacy queue row.
    db.executemany('INSERT INTO ingestion_retired_jobs VALUES (?,?,?,?,?)', manifest)
    db.executemany("""UPDATE worker_jobs SET state='cancelled',lease_token=NULL,lease_until=NULL,
        last_error=?,updated_at=? WHERE id=?""", [(reason, now, row['id']) for row in rows])
    for row in rows:
        counts[row['kind']] = counts.get(row['kind'], 0) + 1
    cursor = rows[-1]['id'] if rows else migration['cursor']
    db.execute('UPDATE ingestion_migrations SET cursor=?,counts=?,updated_at=? WHERE id=?',
               (cursor, encode(counts), now, key))
    return {'migration_id': key, 'cursor': cursor, 'counts': counts, 'complete': len(rows) < limit}
