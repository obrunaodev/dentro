"""Refresh verified contest events from their retained official notice anchors."""
from datetime import date, timedelta
from time import monotonic

from psycopg.types.json import Jsonb

from rebuild.blind.handoff_transport import scoped_fetcher
from rebuild.catalog.daily_notice_delivery import deliver_handoff
from rebuild.catalog.notice_handoff_links import _read_artifact
from rebuild.institutions.source import decode
from rebuild.core.encoding import canonical, digest
from rebuild.listings import range_handoff
from rebuild.listings.daily_notice_handoff import _acquire


_TABLE = 'public.dentro_iaia_notice_event_recheck'


def register(connection, root, artifact, delivery):
    """Remember only event URLs whose exact opening resolved to a signed contest."""
    report = decode(_read_artifact(artifact/'handoff.json', 8 * 1024 * 1024))
    anchors = {}
    for branch in report['reports']:
        for ref in branch.get('parent_opening_referrals', ()):
            key = ref['url'], ref['listing_url']
            anchors.setdefault(key, branch['notice'])
    with connection.transaction():
        for attempt in delivery['attempts']:
            if not (attempt['status'] == 'published'
                    or attempt['status'] == 'resolved' and attempt.get('opening_identity')):
                continue
            key = attempt['opening_url'], attempt['event_url']
            anchor = anchors[key]
            if anchor['locator'].get('source_id') != root:
                raise ValueError('Event anchor does not belong to its daily root')
            connection.execute(f'''INSERT INTO {_TABLE} (root_id,contest_id,event_url,anchor)
                VALUES (%s,%s,%s,%s) ON CONFLICT DO NOTHING''',
                (root, attempt['contest_id'], key[1], Jsonb(anchor)))


def _claim(connection, root, day):
    with connection.transaction():
        return connection.execute(f'''WITH due AS (
            SELECT e.root_id,e.contest_id,e.event_url FROM {_TABLE} e
            JOIN LATERAL (
                SELECT snapshot FROM public.dentro_iaia_official_act_snapshot s
                WHERE s.contest_id=e.contest_id ORDER BY revision DESC LIMIT 1
            ) head ON head.snapshot->>'lifecycle' NOT IN ('finalized','cancelled')
            WHERE root_id=%s AND (last_attempt IS NULL OR last_attempt<%s)
            ORDER BY last_attempt NULLS FIRST,discovered_at,event_url
            FOR UPDATE OF e SKIP LOCKED LIMIT 1
        ) UPDATE {_TABLE} e SET last_attempt=%s FROM due
        WHERE (e.root_id,e.contest_id,e.event_url)=(due.root_id,due.contest_id,due.event_url)
        RETURNING e.contest_id::text,e.event_url,e.anchor,e.last_verified''',
        (root,day,day)).fetchone()


def _refresh(connection, work, policy, target, window, fetcher):
    contest, event, anchor, _ = target
    identity = {'version':1, 'target':[contest,event], 'window':window,
                'anchor_sha256':digest(canonical(anchor)), 'policy_sha256':digest(canonical(policy))}

    def acquisition(output):
        blobs = output/'blobs'
        blobs.mkdir(parents=True)
        reports, documents = range_handoff._follow([anchor], policy, tuple(window), blobs,
                                                  monotonic()+35, fetcher, True)
        (output/'handoff.json').write_bytes(canonical({'reports':reports}))
        (output/'candidates.jsonl').write_bytes(b''.join(canonical(row)+b'\n' for row in documents.values()))
        return {'candidates':len(documents), 'acquisition':[r['status'] for r in reports]}

    result = _acquire(work, 'event-rechecks', identity, acquisition)
    return {**result, **deliver_handoff(connection, work/result['artifact_dir'], policy, fetcher=fetcher,
                                       expected=(contest,event))}


def advance(connection, root, window, work, policy, *, fetcher=None):
    """Claim one active event per daily slice and recover up to 30 days of unchecked notices."""
    last = window[1]
    target = _claim(connection, root, last)
    if target is None:
        return None
    contest, event, _, verified = target
    first = min(window[0], verified or last-timedelta(days=30))
    span = [max(date.min, last-timedelta(days=30), first).isoformat(), last.isoformat()]
    boundary = scoped_fetcher(policy) if fetcher is None else fetcher
    try:
        result = _refresh(connection, work, policy, target, span, boundary)
    except (KeyError, OSError, ValueError) as error:
        result = {'status':'held', 'reason':str(error)[:240]}
    accepted = (result.get('acquisition') == ['complete_supported_graph']
                and result.get('attempts') and all(a['status'] in ('published','resolved') for a in result['attempts']))
    with connection.transaction():
        connection.execute(f'''UPDATE {_TABLE} SET receipt=%s,
            last_verified=CASE WHEN %s THEN %s ELSE last_verified END
            WHERE root_id=%s AND contest_id=%s AND event_url=%s AND last_attempt=%s''',
            (Jsonb(result), bool(accepted), last, root, contest, event, last))
    return {'contest_id':contest, 'event_url':event, 'verified':bool(accepted), **result}
