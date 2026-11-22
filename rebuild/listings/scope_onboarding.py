"""Resolve public scope demand against reviewed source metadata and share daily work."""
from datetime import date
import re

from psycopg.types.json import Jsonb

from rebuild.institutions.source import canonical, digest
from rebuild.listings.date_range import _bounded_json, roots_and_profiles
from rebuild.listings.store import boundary
from rebuild.listings import source_url_registry

ACTIVE_READERS = {'institution-active-index', 'annual-official-authorizations', 'dated-registration-roster'}
SCOPE_PATTERN = r'(?:federal|state|municipal):(?:executive|legislative|judiciary|independent):(?:-|[0-9]{2}):(?:-|[0-9]{7})'


def resolve(scope, registry, profiles):
    """Return only routes whose reviewed geography and authority cover the demand."""
    if not isinstance(scope, str) or not re.fullmatch(SCOPE_PATTERN, scope):
        raise ValueError('Invalid discovery scope')
    level, power, uf, city = scope.split(':')
    if (level == 'federal' and (uf, city) != ('-', '-') or level == 'state' and (uf == '-' or city != '-')
            or level == 'municipal' and (uf == '-' or city[:2] != uf or power not in ('executive', 'legislative'))):
        raise ValueError('Inapplicable discovery scope')
    policy = _bounded_json(registry)
    location = {'level': level}
    if uf != '-':
        location['uf'] = uf
    if city != '-':
        location['city'] = city
    return [entry for entry in roots_and_profiles(registry, profiles, [])
            if location in policy['scope_bindings'].get(entry[0]['scope'], ())
            and power in policy['branch_bindings'].get(entry[0]['branch'], ())]


def _schedule(connection, entry, today):
    root, url, profile = entry
    key = digest(canonical(['range', root['id']]))
    row = connection.execute('''SELECT target,enabled,due_day,lease_token IS NOT NULL
        AND leased_until>clock_timestamp()
        FROM public.dentro_iaia_source_recheck_schedule WHERE schedule_key=%s FOR UPDATE''', (key,)).fetchone()
    days = 366 if profile.get('protocol') in ACTIVE_READERS else 31
    initial = {'day': today.isoformat(), 'days': days}
    if row is None:
        target = dict(root=root,url=url,profile=profile,lookback=2,scope_bootstrap=initial)
        inserted = connection.execute('''INSERT INTO public.dentro_iaia_source_recheck_schedule
            (schedule_key,kind,target,first_day,due_day,available_at)
            VALUES (%s,'range',%s,%s,%s,clock_timestamp()) ON CONFLICT DO NOTHING''', (key,Jsonb(target),today,today))
        return 'scheduled' if inserted.rowcount else 'busy'
    target, enabled, due, leased = row
    if not enabled:
        return 'paused'
    if 'scope_bootstrap' in target:
        return 'already_scheduled'
    if (target['root'],target['url'],target['profile']) != entry:
        return 'reviewed_route_changed'
    if leased or connection.execute('''SELECT 1 FROM public.dentro_iaia_source_recheck_observation
            WHERE schedule_key=%s AND observation_day=%s AND state='pending' ''', (key,due)).fetchone():
        return 'busy'
    initial['day'] = due.isoformat()
    connection.execute('''UPDATE public.dentro_iaia_source_recheck_schedule SET target=%s WHERE schedule_key=%s''',
                       (Jsonb(target | {'scope_bootstrap': initial}),key))
    return 'scheduled'


def cursor(connection):
    """Read the last committed public demand sequence."""
    return connection.execute('SELECT coalesce(max(sequence),0) FROM public.dentro_iaia_scope_activation').fetchone()[0]


def activate(connection, rows, registry, profiles, today):
    """Atomically enroll new roots and checkpoint a strictly ordered public feed."""
    boundary(connection)
    if type(today) is not date or not isinstance(rows, list) or len(rows) > 32:
        raise ValueError('Invalid onboarding batch')
    results = []
    with connection.transaction():
        connection.execute('SELECT pg_advisory_xact_lock(1313092)')
        last = cursor(connection)
        for item in rows:
            sequence, scope = item['sequence'], item['scope']
            if type(sequence) is not int or sequence < 1:
                raise ValueError('Invalid scope demand sequence')
            if sequence <= last:
                prior = connection.execute('SELECT scope FROM public.dentro_iaia_scope_activation WHERE sequence=%s',
                                           (sequence,)).fetchone()
                if prior != (scope,):
                    raise ValueError('Scope demand replay conflicts with prior receipt')
                continue
            routes = resolve(scope, registry, profiles)
            scheduled = {entry[0]['id']: _schedule(connection, entry, today) for entry in routes}
            if 'busy' in scheduled.values():
                break
            known, missing = source_url_registry.reuse_and_queue(connection,scope,today)
            result = {'scope': scope, 'roots': scheduled,
                      'status': 'configured_scope' if scheduled or known else 'official_roots_unqualified',
                      'known_routes': [{'kind':kind,'url':url} for kind,url,_ in known],
                      'discovery_pending': missing}
            connection.execute('INSERT INTO public.dentro_iaia_scope_activation VALUES (%s,%s,%s)',
                               (sequence,scope,Jsonb(result)))
            results.append(result)
            last = sequence
    return results
