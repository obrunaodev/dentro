"""Audit nationwide registry coverage and enqueue missing official routes by UF."""

import argparse
import gzip
import json

from rebuild.listings.national_source_leads import INVENTORY
from rebuild.listings.scope_policy import applicable


def scopes(inventory=INVENTORY, uf=None):
    """Expand inventoried territories using the crawler's scope applicability rules."""
    with gzip.open(inventory, 'rb') as stream:
        data = json.load(stream)
    states = {row['uf']: row['ibge_id'] for row in data['states']}
    if uf is not None and uf not in states:
        raise ValueError('Unknown federative unit')
    powers = ('executive', 'legislative', 'judiciary', 'independent')
    keys = {f'federal:{power}:-:-' for power in powers} if uf is None else set()
    keys.update(f'state:{power}:{code}:-' for label, code in states.items()
                if uf is None or label == uf for power in powers)
    for row in data['municipalities']:
        if uf is None or uf == row['uf']:
            keys.update(f"municipal:{power}:{states[row['uf']]}:{row['ibge_id']}"
                        for power in ('executive', 'legislative'))
    return sorted(filter(applicable, keys))


def batch(connection, selected, limit=0):
    """Count existing history and pending demand, optionally adding a bounded batch."""
    if type(limit) is not int or not 0 <= limit <= 256:
        raise ValueError('Batch limit must be between 0 and 256')
    with connection.transaction():
        if limit:
            connection.execute('SELECT pg_advisory_xact_lock(1313093)')
        rows = connection.execute("""
            WITH expected AS (
                SELECT scope, kind FROM unnest(%s::text[]) AS scope
                CROSS JOIN (VALUES ('diario'), ('orgao')) AS kinds(kind)
            )
            SELECT e.scope, e.kind, CASE
                WHEN EXISTS (SELECT 1 FROM public.dentro_iaia_official_source_history h
                             WHERE (h.scope,h.kind)=(e.scope,e.kind)) THEN 'has_history'
                WHEN q.scope IS NOT NULL THEN q.state
                ELSE 'missing' END
            FROM expected e LEFT JOIN public.dentro_iaia_official_source_discovery q USING (scope,kind)
            ORDER BY e.scope,e.kind""", (selected,)).fetchall()
        missing = [(scope, kind) for scope, kind, state in rows if state == 'missing']
        added = missing[:limit]
        if added:
            connection.execute("""
                INSERT INTO public.dentro_iaia_official_source_discovery (scope,kind,requested_on)
                SELECT scope,kind,(clock_timestamp() AT TIME ZONE 'America/Sao_Paulo')::date
                FROM unnest(%s::text[],%s::text[]) AS route(scope,kind)
                ON CONFLICT DO NOTHING""", tuple(map(list, zip(*added))))
    counts = {}
    for scope, kind, state in rows:
        group = counts.setdefault(scope.split(':')[0], {}).setdefault(kind, {})
        group[state] = group.get(state, 0) + 1
    return {'scopes': len(selected), 'coverage_before_enqueue': counts, 'enqueued': added}


def main():
    """Run a read-only nationwide audit or explicitly enqueue a batch for one UF."""
    from rebuild.institutions.sync import connect

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--uf')
    parser.add_argument('--enqueue', type=int, default=0)
    args = parser.parse_args()
    if args.enqueue and not args.uf:
        parser.error('Specify a UF for each enrollment batch')
    with connect() as connection:
        print(json.dumps(batch(connection, scopes(uf=args.uf), args.enqueue), sort_keys=True))


if __name__ == '__main__':
    main()
