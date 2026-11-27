"""Verify additional municipal journals independently of the first publisher registered for a scope."""
from time import monotonic
from uuid import uuid4

from psycopg.types.json import Jsonb

from rebuild.blind.handoff_trust import canonical_url
from rebuild.institutions.source import digest
from rebuild.listings.municipal_archive_referrals import SEEDS, qualify, same_archive, seeds
from rebuild.listings.source_url_registry import _record, current


def enqueue(connection, pairs, inventory=SEEDS):
    """Admit each scoped inventory lead once, including scopes whose primary Diário is already verified."""
    leads = {(scope, canonical_url(url)) for scope, kind in pairs if kind == 'diario'
             for url in seeds(scope, inventory)}
    if not leads:
        return 0
    return connection.execute('''INSERT INTO public.dentro_iaia_supplemental_archive (scope,lead_url)
        SELECT * FROM unnest(%s::text[],%s::text[]) ON CONFLICT DO NOTHING''',
        tuple(map(list, zip(*sorted(leads))))).rowcount


def _claim(connection, token):
    with connection.transaction():
        connection.execute("""UPDATE public.dentro_iaia_supplemental_archive
            SET state='exhausted',lease=NULL,receipt='{"issues":["last_lease_expired"]}'::jsonb
            WHERE state='pending' AND attempts=3 AND next_attempt<=clock_timestamp()""")
        return connection.execute("""WITH due AS (
            SELECT s.scope,s.lead_url FROM public.dentro_iaia_supplemental_archive s
            WHERE s.state='pending' AND s.attempts<3 AND s.next_attempt<=clock_timestamp()
              AND EXISTS (SELECT 1 FROM public.dentro_iaia_official_source_history h
                          WHERE h.scope=s.scope AND h.kind='diario')
            ORDER BY s.next_attempt,s.scope,s.lead_url LIMIT 1 FOR UPDATE OF s SKIP LOCKED
        ) UPDATE public.dentro_iaia_supplemental_archive s SET lease=%s,attempts=s.attempts+1,
            next_attempt=clock_timestamp()+interval '2 minutes' FROM due
            WHERE (s.scope,s.lead_url)=(due.scope,due.lead_url)
            RETURNING s.scope,s.lead_url,s.attempts,
                      (clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date""", (token,)).fetchone()


def _ready(scope, target, routes):
    from rebuild.listings.range_municipal_referral import QUALIFICATION
    return next((url for kind, url, scopes, proof in routes if kind == 'diario' and scope in scopes
                 and proof.get('verification') == QUALIFICATION and proof.get('root') == url
                 and same_archive(url, target) and proof.get('daily_reader', {}).get('scope') == scope
                 and proof['daily_reader'].get('state') == 'ready'), None)


def _verify(connection, scope, target, day, bodies, deadline, fetch, inventory):
    from rebuild.listings import dioe_archive
    from rebuild.listings.source_discovery_worker import _cached_portal, _inventory_routes

    known = [(kind, url, [scope], proof) for kind, url, proof in current(connection, scope)]
    if verified := _ready(scope, target, known):
        return verified, [], []
    portal = _cached_portal(connection, scope, bodies)
    issues = []
    if portal is None:
        portals, issues = _inventory_routes(scope, bodies, deadline, fetch, inventory)
        portal = next((proof for kind, _, keys, proof in portals if kind == 'orgao' and scope in keys), None)
    if portal:
        routes, gaps = qualify(scope, portal, day, bodies, deadline, fetch, [target], only_target=target)
        issues.extend(gaps)
        if verified := _ready(scope, target, routes):
            return verified, routes, issues
    if dioe_archive.TENANT.fullmatch(target) and monotonic() < deadline:
        from rebuild.listings.dioe_sibling import qualify as qualify_sibling
        routes, gaps = qualify_sibling(scope, day, bodies, deadline, fetch, inventory, only_target=target)
        issues.extend(gaps)
        if verified := _ready(scope, target, routes):
            return verified, routes, issues
    return None, [], issues or ['inventory_archive_not_verified_for_scope']


def run_one(connection, work, fetch, inventory):
    """Claim one supplemental lead and atomically settle its proof or bounded retry."""
    token = uuid4()
    job = _claim(connection, token)
    if job is None:
        return None
    scope, target, attempt, day = job
    bodies = work / 'source-discovery-bodies'
    bodies.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        verified, routes, issues = _verify(connection, scope, target, day, bodies, monotonic()+45, fetch, inventory)
    except (OSError, ValueError) as error:
        verified, routes, issues = None, [], [str(error)[:240]]
    state = 'verified' if verified else ('exhausted' if attempt == 3 else 'pending')
    receipt = {'url': verified, 'issues': [s[:240] for s in issues[:12]]}
    with connection.transaction():
        # Enrollment locks the registry before touching a lead, so route settlement uses the same order.
        connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        settled = connection.execute("""UPDATE public.dentro_iaia_supplemental_archive SET state=%s,lease=NULL,
            receipt=%s,next_attempt=clock_timestamp()+interval '1 day' * attempts
            WHERE scope=%s AND lead_url=%s AND lease=%s AND next_attempt>clock_timestamp()""",
            (state, Jsonb(receipt), scope, target, token))
        if not settled.rowcount:
            return {'state':'lease_lost', 'scope':scope}
        for kind, url, keys, proof in routes:
            _record(connection, keys, kind, 'discovery:'+digest(proof['root'].encode()), day, url, proof)
    return {'state':'checked', 'scope':scope, 'supplemental_archive':target, 'outcome':state,
            'attempt':attempt, 'routes':len(routes), 'issues':receipt['issues']}
