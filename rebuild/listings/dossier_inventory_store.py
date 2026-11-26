"""Fence and persist D03 observations without reopening an approved D02 event."""

from typing import NamedTuple
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.catalog.official_publisher import _lane
from rebuild.institutions.source import canonical, digest
from rebuild.listings import dossier_event_authority as authority
from rebuild.listings.dossier_manifest import initial_routes
from rebuild.listings.dossier_queue import Job
from rebuild.listings.range_http import SourceFailure


_SCAN = 'public.dentro_iaia_dossier_inventory_scan'
_MANIFEST = 'public.dentro_iaia_dossier_inventory_manifest'
_ITEMS = 'public.dentro_iaia_dossier_inventory_attachment'
_QUEUE = 'public.dentro_iaia_dossier_queue'
_EVENTS = 'public.dentro_iaia_dossier_event_resolution'
_KEY = 'contest_id=%s AND generation=%s AND observation=%s'


class LostLease(RuntimeError):
    """Roll back inventory writes when the lease expired during persistence."""


class Scan(NamedTuple):
    """Bind one inventory lease to exact accepted authority and a durable standalone cursor."""

    job: Job
    observation: int
    checksum: str
    proof: dict
    frontier: list

    @property
    def key(self):
        return (self.job.contest_id, self.job.generation, self.observation)


def _seed(connection, contest_id, reobserve):
    # The D02 queue row serializes creation of observations with replacement of the authority generation.
    predicate = ' AND q.contest_id=%s' if contest_id is not None else ''
    params = (contest_id,) if contest_id is not None else ()
    condition = "previous.state IN ('complete','partial')" if reobserve else """(
        previous.observation IS NULL OR (previous.finished_at <= clock_timestamp()-interval '1 day'
        AND EXISTS (SELECT FROM public.dentro_iaia_official_act_snapshot s
            WHERE (s.contest_id,s.revision)=(q.contest_id,q.act_revision)
              AND s.snapshot->>'lifecycle' NOT IN ('finalized','cancelled'))))"""
    row = connection.execute(f'''SELECT q.contest_id,q.generation,e.attempt,e.proof,e.proof_digest,
        coalesce(previous.observation,0)+1 FROM {_QUEUE} q JOIN {_EVENTS} e
        ON (q.contest_id,q.generation,q.attempts)=(e.contest_id,e.generation,e.attempt)
        LEFT JOIN LATERAL (SELECT s.observation,s.state,s.finished_at FROM {_SCAN} s
          WHERE (s.contest_id,s.generation)=(q.contest_id,q.generation)
          ORDER BY s.observation DESC LIMIT 1) previous ON true
        WHERE q.state='event_resolved' AND e.proof->>'state'='resolved' AND {condition}{predicate}
        ORDER BY q.contest_id LIMIT 1 FOR UPDATE OF q SKIP LOCKED''', params).fetchone()
    if row:
        contest, generation, attempt, proof, checksum, observation = row
        if digest(canonical(proof)) != checksum:
            raise SourceFailure('inventory_event_proof_digest_mismatch')
        connection.execute(f'''INSERT INTO {_SCAN}
            (contest_id,generation,observation,resolution_attempt,proof_digest,frontier)
            VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
            (contest, generation, observation, attempt, checksum, Jsonb(initial_routes(proof['event']))))


def claim(connection, *, contest_id=None, reobserve=False):
    """Claim a due observation, optionally starting a fresh one for a single verified event."""
    if reobserve and contest_id is None:
        raise ValueError('An exact contest is required for re-observation')
    predicate = ' AND q.contest_id=%s' if contest_id is not None else ''
    params = (contest_id,) if contest_id is not None else ()
    token = uuid4()
    with connection.transaction():
        if reobserve:
            _seed(connection, contest_id, True)
        row = _claim(connection, predicate, params, token)
        if row is None and not reobserve:
            _seed(connection, contest_id, False)
            row = _claim(connection, predicate, params, token)
    if row is None:
        return None
    contest, generation, revision, candidate, edition, attempt, observation, checksum, proof, frontier = row
    if digest(canonical(proof)) != checksum or proof['authority'] != {
            'act_revision': revision, 'candidate_id': candidate, 'edition_digest': edition}:
        raise SourceFailure('inventory_event_proof_authority_mismatch')
    return Scan(Job(contest, generation, revision, candidate, edition, attempt, token),
                observation, checksum, proof, frontier)


def _claim(connection, predicate, params, token):
    return connection.execute(f'''WITH due AS (
        SELECT s.contest_id,s.generation,s.observation,q.act_revision,q.candidate_id,q.edition_digest,
               e.proof
        FROM {_SCAN} s JOIN {_QUEUE} q USING (contest_id,generation) JOIN {_EVENTS} e
          ON (e.contest_id,e.generation,e.attempt,e.proof_digest)=
             (s.contest_id,s.generation,s.resolution_attempt,s.proof_digest)
        WHERE q.state='event_resolved' AND q.attempts=s.resolution_attempt AND s.state='inventorying'
          AND (s.lease IS NULL OR s.leased_until<=clock_timestamp())
          AND s.next_attempt<=clock_timestamp(){predicate}
        ORDER BY s.next_attempt,s.contest_id LIMIT 1 FOR UPDATE OF s SKIP LOCKED)
        UPDATE {_SCAN} s SET lease=%s,leased_until=clock_timestamp()+interval '5 minutes'
        FROM due WHERE (s.contest_id,s.generation,s.observation)=(due.contest_id,due.generation,due.observation)
        RETURNING s.contest_id,s.generation,due.act_revision,due.candidate_id,due.edition_digest,
            s.resolution_attempt,s.observation,s.proof_digest,due.proof,s.frontier''', (*params,token)).fetchone()


def current(connection, scan):
    """Check that the referenced proof is still backed by the actual signed approval."""
    work, snapshot = authority.current(connection, scan.job)
    expected, _ = authority.prepare(connection, work, snapshot)
    if expected._asdict() != scan.proof['opening']:
        raise SourceFailure('inventory_opening_authority_changed')
    return work, snapshot


def fence(connection, scan, before):
    """Lock current approval, then queue and lease in publisher order before any inventory write."""
    work, _ = before
    if work and 'legacy_recovery' in work['approval']:
        _lane(connection)
    try:
        if current(connection, scan) != before:
            return False
    except SourceFailure:
        return False
    q = connection.execute(f'''SELECT 1 FROM {_QUEUE} WHERE contest_id=%s AND generation=%s
        AND attempts=%s AND state='event_resolved' FOR SHARE NOWAIT''',
        (scan.job.contest_id, scan.job.generation, scan.job.attempts)).fetchone()
    return bool(q and connection.execute(f'''SELECT 1 FROM {_SCAN} WHERE {_KEY}
        AND lease=%s AND leased_until>clock_timestamp() FOR UPDATE NOWAIT''',
        (*scan.key, scan.job.token)).fetchone())


def pending(connection, scan, *, limit):
    """Load only due entries from already committed manifest pages."""
    return connection.execute(f'''SELECT a.tab,a.page,a.ordinal,a.listing,a.tries,m.receipt->'parent'
        FROM {_ITEMS} a JOIN {_MANIFEST} m USING (contest_id,generation,observation,tab,page)
        WHERE a.contest_id=%s AND a.generation=%s AND a.observation=%s AND a.state='pending'
          AND a.next_attempt<=clock_timestamp()
        ORDER BY a.tab,a.page,a.ordinal LIMIT %s''', (*scan.key,limit)).fetchall()


def save_manifest(connection, scan, result):
    """Commit coverage for one route and extend the cursor only through its exact continuation."""
    route = result['route']
    manifest_key = (*scan.key, route['tab'], route['page'])
    entries = result.pop('entries')
    receipt = {**result, 'entry_count': len(entries)}
    connection.execute(f'INSERT INTO {_MANIFEST} VALUES (%s,%s,%s,%s,%s,%s)',
                       (*manifest_key,Jsonb(receipt)))
    with connection.cursor() as cursor:
        cursor.executemany(f'''INSERT INTO {_ITEMS}
            (contest_id,generation,observation,tab,page,ordinal,source_url,listing,state)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)''',
            [(*manifest_key,ordinal,item.get('url'),Jsonb(item),'gap' if 'issue' in item else 'pending')
             for ordinal,item in enumerate(entries,1)])
    frontier = scan.frontier[1:]
    if result['next']:
        frontier = [{'tab': route['tab'], 'page': route['page'] + 1, 'url': result['next']}, *frontier]
    connection.execute(f'UPDATE {_SCAN} SET frontier=%s WHERE {_KEY}', (Jsonb(frontier),*scan.key))


def save_download(connection, scan, item, result, state):
    """Record one immutable download outcome and share the verified body key across origins."""
    tab, page, ordinal, _, tries, _ = item
    checksum = result.get('sha256')
    if state == 'acquired':
        connection.execute('INSERT INTO public.dentro_iaia_dossier_body VALUES (%s,%s) ON CONFLICT DO NOTHING',
                           (checksum,result['bytes']))
    connection.execute(f'''UPDATE {_ITEMS} SET result=%s || jsonb_build_object(
        'attempts', coalesce(result->'attempts','[]'::jsonb) || jsonb_build_array(%s::jsonb)),
        state=%s,tries=%s,content_digest=%s,
        next_attempt=clock_timestamp()+interval '1 minute'
        WHERE {_KEY} AND tab=%s AND page=%s AND ordinal=%s''',
        (Jsonb(result),Jsonb(result),state,tries+1,checksum,*scan.key,tab,page,ordinal))


def release(connection, scan):
    """Finish only when every route and attachment is terminal, retaining all coverage gaps."""
    row = connection.execute(f'''WITH remaining AS (
        SELECT min(next_attempt) FILTER (WHERE state='pending') AS due,
            coalesce(bool_or(state='gap'),false) AS item_gap FROM {_ITEMS} WHERE {_KEY}),
        coverage AS (
        SELECT exists(SELECT 1 FROM {_MANIFEST} WHERE {_KEY} AND receipt->'gaps'<>'[]') AS manifest_gap),
        outcome AS (SELECT due, CASE WHEN item_gap OR manifest_gap THEN 'partial' ELSE 'complete' END AS terminal
            FROM remaining,coverage)
        UPDATE {_SCAN} SET lease=NULL,leased_until=NULL,
            next_attempt=CASE WHEN frontier='[]' THEN coalesce(due,clock_timestamp()) ELSE clock_timestamp() END,
            state=CASE WHEN frontier='[]' AND due IS NULL THEN terminal ELSE 'inventorying' END,
            finished_at=CASE WHEN frontier='[]' AND due IS NULL THEN clock_timestamp() END
        FROM outcome WHERE {_KEY} AND lease=%s AND leased_until>clock_timestamp()
        RETURNING state''', (*scan.key,*scan.key,*scan.key,scan.job.token)).fetchone()
    if row is None:
        raise LostLease()
    return row[0]
